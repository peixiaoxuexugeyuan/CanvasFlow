"""Wire-format tests for the two optional depth services. No paid or network calls."""

from contextlib import ExitStack
from io import BytesIO
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import depth_cloud as cloud


class CloudDepthTests(unittest.TestCase):
    api_key = 'fake-key'
    upload_url = 'https://storage.example/upload?sig=fake'
    source_url = 'https://cdn.example/source.mp4'
    result_url = 'https://cdn.example/depth.mp4'

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.path = Path(stack.enter_context(TemporaryDirectory())) / 'source.mov'
        self.path.write_bytes(b'selected video bytes')
        stack.enter_context(patch('network_security.socket.getaddrinfo', return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 443))]))
        self.responses = []
        self.requests = []
        stack.enter_context(patch.object(cloud, 'open_http_url', side_effect=self.respond))

    def respond(self, req, timeout):
        body = req.data
        if hasattr(body, 'read'):
            body = body.read()
        elif body is not None:
            body = json.loads(body)
        self.requests.append((req.get_method(), req.full_url, dict(req.header_items()), body))
        self.assertTrue(req.same_origin_only)
        response = self.responses.pop(0)
        if isinstance(response, HTTPError):
            raise response
        if isinstance(response, bytes):
            return BytesIO(response)
        return BytesIO(json.dumps(response).encode())

    def test_wavespeed_upload_submit_poll_recovery(self):
        self.responses.extend([
            {'code': 200, 'data': {'upload': {'method': 'PUT', 'url': self.upload_url,
                                               'headers': {'If-None-Match': '*', 'Content-Type': 'video/quicktime'}},
                                    'download_url': self.source_url}},
            b'',
            {'code': 200, 'data': {'id': 'task-1', 'urls': {'get': 'https://bad.example'}}},
            {'data': {'status': 'processing'}},
            {'data': {'status': 'completed', 'outputs': [self.result_url]}}])
        uri = cloud.upload('wavespeed', self.api_key, self.path)
        task = cloud.submit('wavespeed', self.api_key, uri)
        self.assertEqual(cloud.poll('wavespeed', self.api_key, task), {'status': 'processing'})
        self.assertEqual(cloud.poll('wavespeed', self.api_key, task)['result']['video_url'], self.result_url)
        self.assertEqual([r[0] for r in self.requests], ['POST', 'PUT', 'POST', 'GET', 'GET'])
        self.assertEqual(self.requests[0][1], 'https://api.wavespeed.ai/api/v3/media/uploads')
        self.assertEqual(self.requests[0][3]['size'], len(self.path.read_bytes()))
        self.assertEqual(self.requests[1][3], self.path.read_bytes())
        put_headers = {k.lower(): v for k, v in self.requests[1][2].items()}
        self.assertNotIn('authorization', put_headers)
        self.assertEqual(put_headers['if-none-match'], '*')
        self.assertEqual(self.requests[2][3], {'video': self.source_url, 'colormap': 'grayscale'})
        self.assertEqual(self.requests[2][2]['Authorization'], 'Bearer fake-key')
        self.assertEqual(self.requests[-1][1], 'https://api.wavespeed.ai/api/v3/predictions/task-1/result')

    def test_fal_upload_and_queue(self):
        self.responses.extend([
            {'file_url': self.source_url, 'upload_url': self.upload_url}, b'',
            {'request_id': 'req-2', 'status_url': 'https://bad.example'},
            {'status': 'IN_QUEUE'}, {'status': 'COMPLETED'}, {'video': {'url': self.result_url}}])
        uri = cloud.upload('fal', self.api_key, self.path)
        task = cloud.submit('fal', self.api_key, uri, 'VDA-Base')
        self.assertEqual(cloud.poll('fal', self.api_key, task), {'status': 'processing'})
        self.assertEqual(cloud.poll('fal', self.api_key, task)['result']['video_url'], self.result_url)
        self.assertEqual(self.requests[0][1], 'https://rest.fal.ai/storage/upload/initiate?storage_type=fal-cdn-v3')
        self.assertEqual(self.requests[0][2]['Authorization'], 'Key fake-key')
        self.assertNotIn('Authorization', self.requests[1][2])
        self.assertEqual(self.requests[2][1], 'https://queue.fal.run/fal-ai/depth-anything-video')
        self.assertEqual(self.requests[2][3], {'model': 'VDA-Base', 'video_url': self.source_url,
                                               'side_by_side': False, 'colormap': 'grayscale'})
        self.assertEqual(self.requests[-2][1], self.requests[2][1] + '/requests/req-2/status')
        self.assertEqual(self.requests[-1][1], self.requests[2][1] + '/requests/req-2')

    def test_providers_only_return_valid_public_media_urls(self):
        for invalid in ('http://cdn.example/file', 'https://127.0.0.1/file', '/local-file'):
            with self.subTest(url=invalid):
                self.responses.append({'data': {'status': 'completed', 'outputs': [invalid]}})
                with self.assertRaises(cloud.CloudDepthError):
                    cloud.poll('wavespeed', self.api_key, 'task')
        self.responses.append({'file_url': self.source_url, 'upload_url': 'https://localhost/file'})
        with self.assertRaises(cloud.CloudDepthError):
            cloud.upload('fal', self.api_key, self.path)
        self.assertFalse(any(row[0] == 'PUT' for row in self.requests))

    def test_invalid_key_origin_id_model_never_send(self):
        with self.assertRaises(cloud.CloudDepthError):
            cloud._json_request('fal', self.api_key, 'https://unrelated.example/status')
        with self.assertRaises(cloud.CloudDepthError):
            cloud.submit('fal', self.api_key, self.source_url, 'other')
        with self.assertRaises(cloud.CloudDepthError):
            cloud.submit('fal', '', self.source_url)
        with self.assertRaises(cloud.CloudDepthError):
            cloud.poll('wavespeed', self.api_key, '../invalid')
        self.assertEqual(self.requests, [])

    def test_failed_tasks_and_transient_errors(self):
        for provider, status in [('fal', {'status': 'COMPLETED', 'error': 'model error'}),
                                 ('wavespeed', {'data': {'status': 'failed'}})]:
            self.responses.append(status)
            self.assertEqual(cloud.poll(provider, self.api_key, 'id')['status'], 'failed')
        self.responses.extend([{'status': 'COMPLETED'}, HTTPError('', 422, 'invalid media', {}, None)])
        self.assertEqual(cloud.poll('fal', self.api_key, 'id')['status'], 'failed')
        self.responses.extend([{'status': 'COMPLETED'}, HTTPError('', 503, 'temporary', {}, None)])
        with self.assertRaises(cloud.CloudDepthError) as problem:
            cloud.poll('fal', self.api_key, 'id')
        self.assertEqual(problem.exception.http_status, 503)

    def test_reject_bad_ticket_and_bound_response(self):
        self.responses.append({'code': 200, 'data': {'upload': {'method': 'PUT', 'url': self.upload_url,
                                                                 'headers': {'Authorization': 'secret'}},
                                                      'download_url': self.source_url}})
        with self.assertRaises(cloud.CloudDepthError):
            cloud.upload('wavespeed', self.api_key, self.path)
        self.assertEqual(len(self.requests), 1)
        self.responses.append(b' ' * (cloud._MAX_JSON + 1))
        with self.assertRaises(cloud.CloudDepthError):
            cloud.submit('fal', self.api_key, self.source_url)
        self.assertEqual(len(self.requests), 2)


if __name__ == '__main__':
    unittest.main()

