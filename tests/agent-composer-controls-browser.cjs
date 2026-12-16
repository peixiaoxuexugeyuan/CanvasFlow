// Verify that expanded Agent controls remain under the pointer through focus changes.
const assert = require('node:assert/strict');
const run = require('./canvas-node-dock-geometry-browser.cjs');

run(async (page, {addNode}) => {
  const by = selector => page.locator(selector);
  await addNode(page, 'image');
  const dock = by('#agentComposerDock');

  await by('#canvasAgentIdle').click();
  await page.waitForFunction(() => document.querySelector('#agentComposerDock').classList.contains('is-editing'));

  await by('#canvasAgentAttachmentInput').evaluate(input => {
    input.__pickerOpened = false;
    input.click = () => { input.__pickerOpened = true; };
  });
  await by('#canvasAgentAttach').click();
  assert.equal(await by('#canvasAgentAttachmentInput').evaluate(input => input.__pickerOpened), true,
    'attachment opens its picker from expanded editor');
  assert.equal(await dock.evaluate(el => el.classList.contains('is-editing')), true,
    'attachment click does not collapse the expanded editor before click');

  await by('#canvasAgentRef').click();
  await page.waitForFunction(() => document.querySelector('#canvasAgentRef').getAttribute('aria-pressed') === 'true');
  assert.equal(await dock.evaluate(el => el.classList.contains('is-marking')), true,
    'mark button toggles drawing mode from expanded editor');
  await by('#canvasAgentMarkClose').click();
  await page.waitForFunction(() => document.querySelector('#canvasAgentRef').getAttribute('aria-pressed') === 'false');

  assert.equal(await by('#canvasAgentVoiceStart').isVisible(), true,
    'voice control is visible after leaving mark mode');
  await by('#canvasAgentVoiceStart').evaluate(button => {
    button.addEventListener('click', event => {
      event.stopImmediatePropagation();
      window.__voiceButtonReceivedClick = true;
    }, {capture:true, once:true});
  });
  await by('#canvasAgentVoiceStart').click();
  assert.equal(await page.evaluate(() => window.__voiceButtonReceivedClick), true,
    'voice control receives a real mouse click without opening a microphone');

  await page.keyboard.press('Escape');
  assert.deepEqual(await page.evaluate(() => window.__voiceButtonReceivedClick), true);
  console.log('Expanded Agent attachment, mark and voice controls respond to mouse clicks.');
}).catch(error => { console.error(error); process.exitCode = 1; });
