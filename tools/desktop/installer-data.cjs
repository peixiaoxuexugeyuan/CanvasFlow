'use strict';
// The uninstaller owns only files shipped in its package, never an installation directory.
const fs = require('node:fs');
const path = require('node:path');

const MANIFEST_NAME = '.canvasflow-install-files.json';
function collectInstalledFiles(root) {
  const files = [];
  function visit(directory) {
    for (const entry of fs.readdirSync(directory, {withFileTypes:true})) {
      const full = path.join(directory, entry.name);
      if (entry.isSymbolicLink()) throw Error('Installer packages cannot contain filesystem links');
      if (entry.isDirectory()) visit(full);
      else if (entry.isFile()) files.push(path.relative(root, full).split(path.sep).join('/'));
      else throw Error('Unsupported installer file: ' + full);
    }
  }
  visit(root);
  // electron-builder adds its elevation helper after this inventory is generated.
  return [...new Set([...files, MANIFEST_NAME, 'Uninstall CanvasFlow.exe', 'resources/elevate.exe'])].sort();
}
function safeRelative(file) {
  return typeof file === 'string' && file && !/[\x00-\x1f:*?"<>|]/.test(file)
    && !file.startsWith('/') && !file.includes('\\')
    && file.split('/').every(part => part && part !== '.' && part !== '..');
}
function nsisQuoted(value) { return String(value).replaceAll('$', '$$').replaceAll('"', '$\\"'); }
function removalInclude(files) {
  if (!Array.isArray(files) || files.some(file => !safeRelative(file))) throw Error('Unsafe installation file list');
  const dirs = new Set();
  for (const file of files) {
    let parent = path.posix.dirname(file);
    while (parent !== '.') { dirs.add(parent); parent = path.posix.dirname(parent); }
  }
  // GetFileAttributes rejects links in every ancestor before touching program files.
  const lines = ['!macro customRemoveFiles', '  !insertmacro CANVASFLOW_PREPARE_REMOVAL', '  SetOutPath "$TEMP"'];
  for (const file of files) {
    lines.push('  Push "' + nsisQuoted(file.replaceAll('/', '\\')) + '"', '  Call un.CanvasFlowRemoveOwnedFile');
  }
  for (const dir of [...dirs].sort((a,b) => b.split('/').length - a.split('/').length || b.localeCompare(a))) {
    lines.push('  Push "' + nsisQuoted(dir.replaceAll('/', '\\')) + '"', '  Call un.CanvasFlowRemoveEmptyDirectory');
  }
  lines.push('  Push "."', '  Call un.CanvasFlowRemoveEmptyDirectory', '!macroend');
  return lines.join('\r\n') + '\r\n';
}
function prepareInstaller(stage, extractor) {
  const files = collectInstalledFiles(stage);
  fs.writeFileSync(path.join(stage, MANIFEST_NAME), JSON.stringify({version:1, files}, null, 2));
  // Build-only include files must stay outside the package being installed.
  const include = path.join(path.dirname(stage), path.basename(stage) + '-remove.nsh');
  const wrapper = path.join(path.dirname(stage), path.basename(stage) + '-installer.nsh');
  fs.writeFileSync(include, removalInclude(files));
  fs.writeFileSync(wrapper, [
    ...(extractor ? ['!define CANVASFLOW_ARCHIVE_EXTRACTOR "' + nsisQuoted(extractor) + '"'] : []),
    '!define CANVASFLOW_UPGRADE_HELPER "' + nsisQuoted(path.join(__dirname, 'preserve-upgrade-data.ps1')) + '"',
    '!define CANVASFLOW_PACKAGE_MANIFEST "' + nsisQuoted(path.join(stage, MANIFEST_NAME)) + '"',
    '!include "' + nsisQuoted(include) + '"',
    '!include "' + nsisQuoted(path.join(__dirname, 'installer.nsh')) + '"', ''
  ].join('\r\n'));
  return wrapper;
}
// Use the same checksummed Windows toolset as electron-builder even when packaging on another OS.
async function prepareWindowsInstaller(stage) {
  const builderRequire = require('node:module').createRequire(require.resolve('electron-builder'));
  const {downloadBuilderToolset} = builderRequire('app-builder-lib/out/util/electronGet');
  const archive = '7zip-win-x64.tar.gz';
  const toolset = await downloadBuilderToolset({
    releaseName: '7zip@1.0.0',
    filenameWithExt: archive,
    checksums: {[archive]: 'be071f15bd6da2f78fe81c6ddef2009b0c4d8a51f36b780cb806c7e6df95e1b3'},
    githubOrgRepo: 'electron-userland/electron-builder-binaries'
  });
  const licenses = path.join(stage, 'resources', 'licenses', '7zip');
  fs.mkdirSync(licenses, {recursive:true});
  for (const file of ['LICENSE.txt', 'COPYING']) fs.copyFileSync(path.join(toolset, file), path.join(licenses, file));
  return prepareInstaller(stage, path.join(toolset, 'bin', '7za.exe'));
}
module.exports = {prepareWindowsInstaller, MANIFEST_NAME, collectInstalledFiles, safeRelative, removalInclude, prepareInstaller};
