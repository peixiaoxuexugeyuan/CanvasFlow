'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const {spawnSync} = require('node:child_process');
const {MANIFEST_NAME, prepareInstaller, removalInclude} = require('../tools/desktop/installer-data.cjs');
const helper = path.resolve(__dirname, '../tools/desktop/preserve-upgrade-data.ps1');
const powershell = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32/WindowsPowerShell/v1.0/powershell.exe');
function write(root, file, value = 'fixture') {
  const target = path.join(root, file);
  fs.mkdirSync(path.dirname(target), {recursive:true}); fs.writeFileSync(target, value); return target;
}
function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'canvasflow-installer-test-'));
  t.after(() => fs.rmSync(root, {recursive:true, force:true}));
  const stage = path.join(root,'package');
  write(stage,'CanvasFlow.exe'); write(stage,'resources/app.asar'); write(stage,'resources/runtime/program.dll');
  prepareInstaller(stage);
  return {root, stage, old:path.join(root,'old'), state:path.join(root,'state.json')};
}
function runHelper(f, mode, extra = []) {
  return spawnSync(powershell, ['-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',helper,
    '-Mode',mode,'-StateFile',f.state,...extra], {encoding:'utf8', timeout:30000});
}
function prepare(f) { return runHelper(f,'Prepare',['-PackageManifest',path.join(f.stage,MANIFEST_NAME),'-PreviousDirectories',f.old]); }
function oldFiles(f) { write(f.old,'CanvasFlow.exe'); write(f.old,'resources/app.asar'); }
function ok(result) { assert.equal(result.status,0,result.stdout+'\n'+result.stderr); }

test('installer inventory includes the helper added later by electron-builder', t => {
  const f = fixture(t);
  const manifest = JSON.parse(fs.readFileSync(path.join(f.stage, MANIFEST_NAME), 'utf8'));
  assert(manifest.files.includes('resources/elevate.exe'));
  const include = removalInclude(manifest.files);
  assert(include.includes('Push "resources\\elevate.exe"'));
});

test('installer removes only immutable package entries, with non-recursive directory cleanup', () => {
  const include=removalInclude(['CanvasFlow.exe','resources/app.asar']);
  assert.doesNotMatch(include,/RMDir\s+\/r|Delete\s+[^\n]*\*/i);
  assert.match(include,/Call un\.CanvasFlowRemoveOwnedFile/);
  assert.match(include,/Call un\.CanvasFlowRemoveEmptyDirectory/);
  assert.doesNotMatch(include,/\bRMDir\b/,'directory cleanup must go through the same guarded path function');
  for (const name of ['../data','/absolute','C:/data','resources/../data','bad*name','bad\\name'])
    assert.throws(()=>removalInclude([name]), /Unsafe/);
});

test('production NSIS cannot enter legacy uninstall through the UAC branch that skips preservation', () => {
  const installerConfig=require('../tools/desktop/windows-installer-config.cjs');
  assert.equal(installerConfig.nsis.allowElevation,false);
  assert.deepEqual(installerConfig.nsis.preCompressedFileExtensions,[], 'OpenFilm media must remain in the main archive');
  const builderRequire=require('node:module').createRequire(require.resolve('electron-builder',{paths:[path.resolve(__dirname,'../tools/desktop')]}));
  const templates=path.join(path.dirname(builderRequire.resolve('app-builder-lib/package.json')),'templates/nsis');
  const installer=fs.readFileSync(path.join(templates,'installer.nsi'),'utf8');
  const section=fs.readFileSync(path.join(templates,'installSection.nsh'),'utf8');
  const hooks=fs.readFileSync(path.resolve(__dirname,'../tools/desktop/installer.nsh'),'utf8');
  assert.match(installer,/!include "installSection\.nsh"/);
  assert.match(hooks,/!define CANVASFLOW_REQUIRE_UPGRADE_PREFLIGHT/);
  const beforeUninstall=section.slice(0,section.indexOf('!insertmacro uninstallOldVersion'));
  assert.match(beforeUninstall,/!else ifdef CANVASFLOW_REQUIRE_UPGRADE_PREFLIGHT\s+!define CANVASFLOW_HAS_UPGRADE_PREFLIGHT\s+!insertmacro CHECK_APP_RUNNING\s+!else/);
  assert.doesNotMatch(hooks,/UAC_IsInnerInstance/);
  assert.match(hooks,/!ifndef CANVASFLOW_HAS_UPGRADE_PREFLIGHT\s+!error/);
  const prepare=hooks.match(/!macro customCheckAppRunning\b([\s\S]*?)!macroend/)[1];
  assert.match(prepare,/canvasflow-7za\.exe" i -bso0[\s\S]*?-Mode Prepare\b/);
  assert.match(prepare,/\$\{If\} \$R0 != 0[\s\S]*?SetErrorLevel 2\s+Quit/);
});

test('legacy upgrade preserves all custom files, internal userdata and metadata-name collisions', {skip:process.platform!=='win32'}, t => {
  const f=fixture(t); oldFiles(f);
  const custom = ['desktop-config.json','userdata/data/projects/a.json','resources/runtime/custom/upload.png','CanvasFlow-recovery.json'];
  for (const file of custom) write(f.old,file,file==='desktop-config.json'?' {"dataDirectory":"userdata/data"}':file);
  ok(prepare(f));
  const state=JSON.parse(fs.readFileSync(f.state));
  assert.equal(state.installations.length,1);
  assert.deepEqual(state.installations[0].files.map(f=>f.path.replaceAll('\\','/')).sort(),custom.sort());
  // A legacy uninstaller deletes its whole app tree. Only the isolated fixture is removed.
  fs.rmSync(f.old,{recursive:true}); fs.cpSync(f.stage,f.old,{recursive:true});
  ok(runHelper(f,'Restore',['-InstallDirectory',f.old]));
  for (const file of custom) assert(fs.existsSync(path.join(f.old,file)),file);
  assert(fs.existsSync(path.join(state.installations[0].backup,'CanvasFlow-recovery.json')));
  assert.equal(JSON.parse(fs.readFileSync(path.join(f.old,'desktop-config.json'))).dataDirectory,'userdata/data');
});

test('changed install location follows internal absolute data paths but preserves external paths', {skip:process.platform!=='win32'}, t => {
  const f=fixture(t); oldFiles(f);
  write(f.old,'desktop-config.json',JSON.stringify({dataDirectory:path.join(f.old,'custom/data'),backendDirectory:path.join(f.root,'external')}));
  write(f.old,'custom/data/database.db','user data'); ok(prepare(f));
  const next=path.join(f.root,'new'); fs.cpSync(f.stage,next,{recursive:true});
  ok(runHelper(f,'Restore',['-InstallDirectory',next]));
  const config=JSON.parse(fs.readFileSync(path.join(next,'desktop-config.json')));
  assert.equal(config.dataDirectory,path.join(next,'custom/data'));
  assert.equal(config.backendDirectory,path.join(f.root,'external'));
  assert.equal(fs.readFileSync(path.join(f.old,'custom/data/database.db'),'utf8'),'user data');
});

test('Windows PowerShell preserves and restores cache paths exceeding MAX_PATH', {skip:process.platform!=='win32'}, t => {
  const f=fixture(t); oldFiles(f);
  const cache='userdata/session/Code Cache/electron-preload/'+ 'A'.repeat(64)+'-'+ 'B'.repeat(64)+'.cache';
  write(f.old,cache,'preserved long cache path');
  ok(prepare(f));
  const state=JSON.parse(fs.readFileSync(f.state));
  const saved=path.join(state.installations[0].backup,'files',cache);
  assert(saved.length>260);
  assert.equal(fs.readFileSync(saved,'utf8'),'preserved long cache path');
  const next=path.join(f.root,'new-'+'x'.repeat(70)); fs.cpSync(f.stage,next,{recursive:true});
  const restored=path.join(next,cache); assert(restored.length>260);
  ok(runHelper(f,'Restore',['-InstallDirectory',next]));
  assert.equal(fs.readFileSync(restored,'utf8'),'preserved long cache path');
  // Existing identical long paths are accepted, but differing content is kept.
  ok(runHelper(f,'Restore',['-InstallDirectory',next]));
  fs.writeFileSync(restored,'newer local data');
  assert.notEqual(runHelper(f,'Restore',['-InstallDirectory',next]).status,0);
  assert.equal(fs.readFileSync(restored,'utf8'),'newer local data');
});

test('long directory paths do not bypass upgrade junction protection', {skip:process.platform!=='win32'}, t => {
  const f=fixture(t); oldFiles(f);
  const outside=path.join(f.root,'external'); write(outside,'data.json','keep');
  const nested=path.join(f.old,'x'.repeat(100),'y'.repeat(100)); fs.mkdirSync(nested,{recursive:true});
  const link=path.join(nested,'linked'); assert(link.length>260);
  fs.symlinkSync(outside,link,'junction');
  assert.notEqual(prepare(f).status,0); assert(!fs.existsSync(f.state));
  assert.equal(fs.readFileSync(path.join(outside,'data.json'),'utf8'),'keep');
});

test('preservation fails closed for junctions and unsafe inventory paths', {skip:process.platform!=='win32'}, t => {
  const f=fixture(t); oldFiles(f); const outside=path.join(f.root,'external'); write(outside,'data.json','keep');
  fs.symlinkSync(outside,path.join(f.old,'linked'),'junction');
  assert.notEqual(prepare(f).status,0); assert(!fs.existsSync(f.state));
  assert.equal(fs.readFileSync(path.join(outside,'data.json'),'utf8'),'keep');
  fs.unlinkSync(path.join(f.old,'linked'));
  write(f.stage,MANIFEST_NAME,JSON.stringify({version:1,files:['../external/data.json']}));
  assert.notEqual(prepare(f).status,0); assert(fs.existsSync(path.join(f.old,'CanvasFlow.exe')));
});

test('restore conflicts fail without overwriting either file and keep recovery data', {skip:process.platform!=='win32'}, t => {
  const f=fixture(t); oldFiles(f); write(f.old,'custom/data.json','old data'); ok(prepare(f));
  const next=path.join(f.root,'new'); fs.cpSync(f.stage,next,{recursive:true}); write(next,'custom/data.json','new data');
  assert.notEqual(runHelper(f,'Restore',['-InstallDirectory',next]).status,0);
  assert.equal(fs.readFileSync(path.join(next,'custom/data.json'),'utf8'),'new data');
  const state=JSON.parse(fs.readFileSync(f.state));
  assert.equal(fs.readFileSync(path.join(state.installations[0].backup,'files/custom/data.json'),'utf8'),'old data');
});
test('configured internal data and desktop config override an old package ownership manifest', {skip:process.platform!=='win32'}, t => {
  const f=fixture(t); oldFiles(f);
  write(f.old,'desktop-config.json',JSON.stringify({dataDirectory:'resources/runtime'}));
  write(f.old,'resources/runtime/program.dll','user-created data with a package filename');
  write(f.old,MANIFEST_NAME,JSON.stringify({version:1,files:['CanvasFlow.exe','resources/app.asar','desktop-config.json','resources/runtime/program.dll',MANIFEST_NAME]}));
  ok(prepare(f));
  const files=JSON.parse(fs.readFileSync(f.state)).installations[0].files.map(file=>file.path.replaceAll('\\','/'));
  assert(files.includes('desktop-config.json'));
  assert(files.includes('resources/runtime/program.dll'));
  const protection=runHelper({...f,state:path.join(f.root,'protected.ini')},'PrepareRemoval',['-InstallDirectory',f.old]);
  ok(protection);
  const ini=fs.readFileSync(path.join(f.root,'protected.ini'),'utf16le');
  assert.match(ini,/count=2\r?\n/);
  assert.match(ini,/path\d=resources\\runtime/);
});

test('two successful updates release only the current backup and preserve recovered user data', {skip:process.platform!=='win32'}, t => {
  const f=fixture(t); oldFiles(f);
  const earlier=f.old+'.CanvasFlow-upgrade-backup-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';
  write(earlier,'files/original.txt','historical');
  const custom='userdata/project.json';
  for (let run=1; run<=2; run++) {
    const current={...f,state:path.join(f.root,'state-'+run+'.json')};
    write(f.old,custom,'project '+run);
    ok(prepare(current));
    const record=JSON.parse(fs.readFileSync(current.state)).installations[0];
    fs.unlinkSync(path.join(f.old,custom));
    ok(runHelper(current,'Restore',['-InstallDirectory',f.old,'-CleanupAfterRestore']));
    assert.equal(fs.readFileSync(path.join(f.old,custom),'utf8'),'project '+run);
    assert.equal(fs.existsSync(record.backup),false);
    assert.deepEqual(fs.readdirSync(f.root).filter(name=>name.includes('.CanvasFlow-upgrade-backup-')), [path.basename(earlier)]);
    assert.equal(fs.readFileSync(path.join(earlier,'files/original.txt'),'utf8'),'historical');
  }
});

test('successful restore keeps a recovery folder that has acquired additional user files', {skip:process.platform!=='win32'}, t => {
  const f=fixture(t); oldFiles(f);
  write(f.old,'saved.txt','saved');
  ok(prepare(f));
  const backup=JSON.parse(fs.readFileSync(f.state)).installations[0].backup;
  write(backup,'files/added.txt','keep this too');
  ok(runHelper(f,'Restore',['-InstallDirectory',f.old,'-CleanupAfterRestore']));
  assert.equal(fs.readFileSync(path.join(backup,'files/added.txt'),'utf8'),'keep this too');
  assert.equal(fs.readFileSync(path.join(backup,'files/saved.txt'),'utf8'),'saved');
});

