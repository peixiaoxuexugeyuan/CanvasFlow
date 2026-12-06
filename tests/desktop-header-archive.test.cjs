const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const http = require('node:http');
const {createHash} = require('node:crypto');
const {createRequire} = require('node:module');
const {execFile} = require('node:child_process');
const {promisify} = require('node:util');

test('desktop rebuild installs streamed headers only after verifying the download', async t => {
  const desktop = createRequire(path.resolve(__dirname, '../tools/desktop/package.json'));
  const builder = createRequire(desktop.resolve('electron-builder'));
  const appBuilder = createRequire(builder.resolve('app-builder-lib'));
  const rebuild = createRequire(appBuilder.resolve('@electron/rebuild'));
  const gyp = path.join(path.dirname(rebuild.resolve('node-gyp/package.json')), 'bin/node-gyp.js');
  const tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'canvasflow-headers-'));
  t.after(() => fs.rm(tmp, {recursive:true, force:true}));
  const version = '24.0.0';
  const base = 'node-v' + version;
  const filename = base + '-headers.tar.gz';
  const contents = '/* fixture header */';
  await fs.mkdir(path.join(tmp, base, 'include/node'), {recursive:true});
  await fs.writeFile(path.join(tmp, base, 'include/node/node.h'), contents);
  await fs.writeFile(path.join(tmp, base, 'ignored.txt'), 'excluded by node-gyp');
  await appBuilder('tar').create({cwd:tmp, file:path.join(tmp, filename), gzip:true}, [base]);
  const files = new Map([
    [filename, await fs.readFile(path.join(tmp, filename))],
    ['win-x64/node.lib', Buffer.from('fixture library')]
  ]);
  const checksums = [...files].map(([name, bytes]) =>
    createHash('sha256').update(bytes).digest('hex') + '  ' + name).join('\n');
  files.set('SHASUMS256.txt', Buffer.from(checksums));
  const prefix = '/v' + version + '/';
  const server = http.createServer((req, res) => {
    const bytes = req.url.startsWith(prefix) && files.get(req.url.slice(prefix.length));
    res.writeHead(bytes ? 200 : 404);
    res.end(bytes || '');
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise(resolve => server.close(resolve)));
  const dist = 'http://127.0.0.1:' + server.address().port;
  const install = name => promisify(execFile)(process.execPath, [
    gyp, 'install', '--target=' + version, '--arch=x64', '--dist-url=' + dist,
    '--devdir=' + path.join(tmp, name)
  ], {windowsHide:true, timeout:20000});

  await install('accepted');
  const headers = path.join(version, 'include/node/node.h');
  assert.equal(await fs.readFile(path.join(tmp, 'accepted', headers), 'utf8'), contents);
  await assert.rejects(fs.access(path.join(tmp, 'accepted', version, 'ignored.txt')), {code:'ENOENT'});
  files.set('SHASUMS256.txt', Buffer.from(checksums.replace(/^[a-f0-9]{64}/, '0'.repeat(64))));
  await assert.rejects(install('rejected'), error => /checksum.*not match/.test(error.stderr));
  await assert.rejects(fs.access(path.join(tmp, 'rejected', headers)), {code:'ENOENT'});
});
