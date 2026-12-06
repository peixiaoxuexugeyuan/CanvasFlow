import io
import socket
import ssl
import unittest
from urllib.request import Request
from urllib.error import URLError
from network_security import SafeRedirect, http_origin, open_http_url
from network_security import validate_provider_access,network_access,check_network_url,NetworkAccessError
from unittest.mock import Mock, patch
from network_security import CheckedHTTPConnection, CheckedHTTPSConnection, TLSHandshakeEOF, LoopbackConnectTimeout
import http.client
import threading
from http.server import HTTPServer,BaseHTTPRequestHandler


class NetworkSecurityTests(unittest.TestCase):
    def test_voice_catalog_redirects_remain_on_the_supplier_origin(self):
        req = Request('https://supplier.example/voices')
        req.same_origin_only = True
        moved = SafeRedirect().redirect_request(req, io.BytesIO(), 302, 'Found', {}, 'https://supplier.example/voices/page')
        self.assertTrue(moved.same_origin_only)
        with self.assertRaises(URLError):
            SafeRedirect().redirect_request(moved, io.BytesIO(), 302, 'Found', {}, 'https://other.example/voices')

    def test_non_http_schemes_and_embedded_credentials_are_rejected_without_io(self):
        for url in ('file:///C:/secret.txt','ftp://example.com/private','https://user:password@example.com','http://[broken','data:text/plain,secret'):
            with self.assertRaises(URLError): open_http_url(url)

    def test_redirect_to_a_different_origin_drops_provider_credentials(self):
        req=Request('https://api.example.com/models',headers={'Authorization':'Bearer fake','X-API-Key':'fake','Cookie':'fake','Accept':'application/json'})
        moved=SafeRedirect().redirect_request(req,io.BytesIO(),302,'Found',{},'https://cdn.example.com/models')
        names={key.lower() for key in moved.headers}
        self.assertFalse(names & {'authorization','x-api-key','cookie'})
        self.assertEqual(moved.get_header('Accept'),'application/json')

    def test_same_origin_redirect_keeps_credentials(self):
        req=Request('https://api.example.com/models',headers={'Authorization':'Bearer fake'})
        moved=SafeRedirect().redirect_request(req,io.BytesIO(),302,'Found',{},'https://api.example.com/v1/models')
        self.assertEqual(moved.get_header('Authorization'),'Bearer fake')

    def test_https_downgrade_and_different_ports_drop_credentials(self):
        for url in ('http://api.example.com/models','https://api.example.com:8443/models'):
            req=Request('https://api.example.com/models',headers={'Authorization':'Bearer fake'})
            moved=SafeRedirect().redirect_request(req,io.BytesIO(),302,'Found',{},url)
            self.assertIsNone(moved.get_header('Authorization'))

    def test_redirect_cannot_switch_to_a_file_url(self):
        with self.assertRaises(URLError):
            SafeRedirect().redirect_request(Request('https://api.example.com'),io.BytesIO(),302,'Found',{},'file:///C:/secret.txt')

    def test_local_and_lan_provider_configuration_is_admin_only(self):
        for url in ('http://localhost:8000/v1','http://127.0.0.1:8000/v1','http://192.168.1.2/v1','http://10.1.2.3/v1','http://[::1]/v1','http://169.254.169.254/latest'):
            for role in ('user','vip'):
                with self.assertRaises(NetworkAccessError):validate_provider_access(role,url)
            validate_provider_access('admin',url)

    def test_hostname_resolving_to_private_network_is_also_restricted(self):
        with patch('network_security.socket.getaddrinfo',return_value=[(2,1,6,'',('10.0.0.8',80))]):
            with self.assertRaises(NetworkAccessError):validate_provider_access('vip','http://model.example/v1')
        with patch('network_security.socket.getaddrinfo',return_value=[(2,1,6,'',('8.8.8.8',80))]):
            validate_provider_access('vip','http://model.example/v1')

    def test_public_provider_redirect_cannot_enter_untrusted_lan(self):
        with network_access('user'):
            with self.assertRaises(URLError):SafeRedirect().redirect_request(Request('https://api.example.com'),io.BytesIO(),302,'Found',{},'http://127.0.0.1:8000/secret')

    def test_only_explicit_admin_configured_origin_is_trusted_for_regular_usage(self):
        with network_access('user',{http_origin('http://127.0.0.1:8000/v1')}):
            check_network_url('http://127.0.0.1:8000/models')
            with self.assertRaises(URLError):check_network_url('http://127.0.0.1:9000/models')

    def test_connected_peer_blocks_dns_rebinding_before_http_headers(self):
        class Socket:
            def getpeername(self):return ('127.0.0.1',8000)
            def close(self):pass
        def connect(connection):connection.sock=Socket()
        with network_access('user'),patch.object(http.client.HTTPConnection,'connect',connect):
            connection=CheckedHTTPConnection('public.example',url='http://public.example/v1')
            with self.assertRaises(URLError):connection.connect()
            self.assertIsNone(connection.sock)

    def test_guarded_opener_really_handles_http_connections(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):self.send_response(200);self.end_headers();self.wfile.write(b'isolated')
            def log_message(self,*args):pass
        server=HTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with network_access('admin'),open_http_url(f'http://127.0.0.1:{server.server_port}/'):pass
        finally:server.shutdown();server.server_close();thread.join()

    def test_loopback_post_recovers_from_one_tcp_connect_timeout(self):
        bodies = []

        class Provider(BaseHTTPRequestHandler):
            def do_POST(self):
                bodies.append(self.rfile.read(int(self.headers['Content-Length'])))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'complete')

            def log_message(self, *_):
                pass

        dial = socket.create_connection
        dial_timeouts = []

        def transient_timeout(address, timeout, source_address):
            dial_timeouts.append(timeout)
            if len(dial_timeouts) == 1:
                raise TimeoutError('TCP handshake timed out')
            return dial(address, timeout, source_address)

        with HTTPServer(('127.0.0.1', 0), Provider) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                req = Request(f'http://127.0.0.1:{server.server_port}/generate', data=b'test prompt')
                with patch('network_security.socket.create_connection', side_effect=transient_timeout):
                    with open_http_url(req, timeout=10) as response:
                        self.assertEqual(response.read(), b'complete')
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(bodies, [b'test prompt'])
        self.assertEqual(len(dial_timeouts), 2)
        self.assertEqual(dial_timeouts[0], 2)
        self.assertLessEqual(dial_timeouts[1], 10)

    def test_tcp_retry_is_limited_to_loopback_connect_timeouts(self):
        targets = [('127.0.0.1', TimeoutError, LoopbackConnectTimeout, 2),
                   ('[::1]', TimeoutError, LoopbackConnectTimeout, 2),
                   ('localhost', ConnectionRefusedError, ConnectionRefusedError, 1),
                   ('example.test', TimeoutError, TimeoutError, 1)]
        for host, failure, expected, attempts in targets:
            with self.subTest(host=host), patch('network_security.socket.create_connection', side_effect=failure) as dial:
                connection = CheckedHTTPConnection(host, url='http://' + host, timeout=10)
                with self.assertRaises(expected):
                    connection.request('POST', '/generate', body=b'test')
                self.assertEqual(dial.call_count, attempts)
                self.assertIsNone(connection.sock)

    def test_loopback_read_timeout_preserves_read_budget_and_never_reposts(self):
        connection = CheckedHTTPConnection('localhost', url='http://localhost', timeout=90)
        sock = Mock()
        sock.makefile.return_value.readline.side_effect = TimeoutError('reading response')
        with patch('network_security.socket.create_connection', return_value=sock) as dial:
            connection.request('POST', '/generate', body=b'test')
            sock.settimeout.assert_called_once_with(90)
            with self.assertRaises(TimeoutError):
                connection.getresponse()
        dial.assert_called_once()
        self.assertEqual(sum(call.args == (b'test',) for call in sock.sendall.call_args_list), 1)
        connection.close()

    def test_handshake_retry_preserves_proxy_tunnel_and_validates_peer_before_post(self):
        connection = CheckedHTTPSConnection('proxy.example', url='https://origin.example/v1', via_proxy=True)
        connection.set_tunnel('origin.example', 443)
        first, second, tls_socket = Mock(), Mock(), Mock()
        connection._create_connection = Mock(side_effect=[first, second])
        connection._tunnel = Mock()
        with (patch.object(connection._context, 'wrap_socket', side_effect=[ssl.SSLEOFError(), tls_socket]) as wrap,
              patch('network_security.check_connected_peer') as check):
            connection.request('POST', '/v1', body=b'one prompt')
            check.assert_called_once_with(connection, 'https://origin.example/v1')
        self.assertEqual(connection._tunnel.call_count, 2)
        self.assertEqual([call.kwargs['server_hostname'] for call in wrap.call_args_list], ['origin.example'] * 2)
        first.close.assert_called_once()
        first.sendall.assert_not_called()
        self.assertEqual([call.args[0] for call in tls_socket.sendall.call_args_list].count(b'one prompt'), 1)
        tls_socket.makefile.return_value = io.BytesIO(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK')
        self.assertEqual(connection.getresponse().read(), b'OK')
        connection.close()

    def test_repeated_handshake_eof_is_bounded_and_does_not_retry_cert_errors(self):
        for failure, raised, attempts in ((ssl.SSLEOFError(), TLSHandshakeEOF, 2),
                                          (ssl.SSLCertVerificationError(), ssl.SSLCertVerificationError, 1)):
            with self.subTest(raised=raised):
                connection = CheckedHTTPSConnection('origin.example', url='https://origin.example/v1')
                sockets = [Mock() for _ in range(attempts)]
                connection._create_connection = Mock(side_effect=sockets)
                with patch.object(connection._context, 'wrap_socket', side_effect=failure):
                    with self.assertRaises(raised):
                        connection.request('POST', '/v1', body=b'one prompt')
                connection.close()
                self.assertEqual(connection._create_connection.call_count, attempts)
                for sock in sockets:
                    sock.sendall.assert_not_called()

    def test_send_eof_never_reconnects(self):
        connection = CheckedHTTPSConnection('origin.example', url='https://origin.example/v1')
        connection._create_connection = Mock(return_value=Mock())
        tls_socket = Mock()
        tls_socket.sendall.side_effect = [None, ssl.SSLEOFError()]
        with patch.object(connection._context, 'wrap_socket', return_value=tls_socket):
            with self.assertRaises(ssl.SSLEOFError):
                connection.request('POST', '/v1', body=b'one prompt')
        self.assertEqual(tls_socket.sendall.call_count, 2)
        connection._create_connection.assert_called_once()
        connection.close()


if __name__=='__main__': unittest.main()
