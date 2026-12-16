const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
const css = fs.readFileSync(path.join(root, 'styles.css'), 'utf8');
const js = fs.readFileSync(path.join(root, 'app.js'), 'utf8');

const tools = html.match(/<div id="canvasAgentMarkTools"[\s\S]*?<\/div>\s*<section id="canvasAgentMarkList"/);
assert.ok(tools, 'mark tools precede the record card');
assert.doesNotMatch(tools[0], /trash|delete|clearMarks|全部清除|canvasAgentClearMarks/i, 'no clear or trash control in the toolbar');
assert.match(html, /<section id="canvasAgentMarkList"[\s\S]*?id="canvasAgentMarkListClear"[^>]*>全部清除<\/button>/, 'clear remains in the records card');
assert.doesNotMatch(html, /canvasAgentClearMarks/, 'the extra toolbar clear button is absent');
assert.match(html, /id="canvasAgentRef"[\s\S]*?M11 21H6a3 3 0 0 1-3-3V6a3 3 0 0 1 3-3h12a3 3 0 0 1 3 3v12a3 3 0 0 1-3 3h-3/, 'mark icon selection marquee is a complete compact frame');
assert.match(css, /width: min\(320px/, 'records card stays compact like the reference');
assert.match(css, /#canvasAgentRef > svg \{ display: block; width: 18px; height: 18px/, 'mark icon stays centered in normal button layout');
assert.match(css, /#canvasAgentRef #canvasAgentMarkCount \{ position: absolute; inset: auto; top: -3px; right: -3px; width: auto/, 'mark count badge stays positioned on the correct button');
assert.match(css, /#canvasAgentMarkCount \{ display:grid; place-items:center; width:auto; min-width:15px; height:15px/, 'mark count remains a compact clickable badge');
assert.match(css, /\.canvas-agent-dock\.is-marking #canvasAgentMarkSend \{[\s\S]*?background: #191919; color: #eee;[\s\S]*?outline: 0;/, 'send mark control matches TapNow pill placement and treatment');
assert.match(html, /id="canvasAgentMarkTools"[\s\S]*?id="canvasAgentMarkSend"/, 'send mark control is a child of the floating drawing toolbar');
assert.match(css, /canvas-agent-mark-tools #canvasAgentMarkSend \{ position:relative; margin-left:2px; \}/, 'send mark control sits alongside close and brush in the toolbar');
assert.doesNotMatch(css, /#canvasAgentRef svg, #canvasAgentMarkCount \{ position: absolute/, 'icon is not taken out of button layout');
assert.match(js, /ref\.addEventListener\('pointerenter', openMarkListOnHover\)/, 'hovering the full reference button opens the records card');
assert.match(js, /markSend\.addEventListener\('pointerenter', openMarkListOnHover\)/, 'hovering the marking send button opens the records card');
assert.match(js, /markList\.addEventListener\('pointerleave', closeMarkListAfterHover\)/, 'leaving the card closes it after a short handoff delay');
assert.match(js, /ref\.hidden = speaking \|\| marking;/, 'hide reference while drawing');
assert.match(js, /ref\.disabled = tour\.active;/, 'disable reference during the tutorial');
assert.ok(js.includes('send.hidden = !tourAcceptsInput || speaking || (!count && (marking || !editing || !hasDraft));'), 'marks enable the composer arrow in either mode');
assert.ok(js.includes('if (marks.active || marks.count) return void submitMarks();'), 'retained marks are sent after drawing closes');
assert.match(js, /markSend\.hidden = !marking \|\| !count;/, 'the dedicated send-mark button is only available inside drawing mode');
assert.match(js, /ref\.addEventListener\('click', event => \{[\s\S]*?toggleMarks\(\);/, 'the mark button retains its click-to-toggle drawing mode handler');
assert.match(js, /function mountList\(root,toggle,items,clear\)[^{]*\{[^}]*clear\.addEventListener\('click',clearMarks\)/, 'card clear calls clearMarks');
assert.match(js, /function mountList\(root,toggle,items,clear\)[^{]*\{[^}]*clear\.addEventListener\('click',clearMarks\)/, 'records card clear button actually clears marks');
assert.match(js, /const sendable = note => note\.kind !== 'point' \|\| Boolean\(note\.field\.value\.trim\(\)\)/, 'unfinished point marks are removed when their note is cancelled');
assert.match(js, /const row=agentEl\('button','canvas-agent-mark-list-row'\)/, 'record rows are operable buttons, not decorative labels');

console.log('Agent mark list structure and clear placement checks passed.');
