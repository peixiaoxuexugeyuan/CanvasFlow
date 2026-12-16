(() => {
  "use strict";

  const storageKey = "canvasflow-reverse-prompt-preferences-v1";
  const maxFrames = 30;

  function validCount(count) {
    return Number.isInteger(count) && count >= 1 && count <= maxFrames;
  }

  function normalize(value) {
    return {
      frameCount: validCount(value?.frameCount) ? value.frameCount : null,
      frameModelId: typeof value?.frameModelId === "string" ? value.frameModelId.trim() : "",
      videoModelId: typeof value?.videoModelId === "string" ? value.videoModelId.trim() : "",
    };
  }

  function read() {
    try {
      return normalize(JSON.parse(localStorage.getItem(storageKey)));
    } catch {
      return normalize(null);
    }
  }

  function save(value) {
    if (value.frameCount != null && !validCount(value.frameCount)) {
      throw new Error(`截取画面数必须是 1 到 ${maxFrames} 的整数。`);
    }
    const preferences = normalize(value);
    localStorage.setItem(storageKey, JSON.stringify(preferences));
    return preferences;
  }

  window.CanvasFlowReversePreferences = Object.freeze({ read, save, maxFrames });
})();

// Only store edits, so untouched tools continue to use their built-in defaults.
(() => {
  'use strict';
  const defaults = Object.freeze({
    image: '请根据这张图片写一段可直接用于图像生成的中文提示词。描述可见的主体及其姿态、服饰、环境、构图、视角、光线、色彩与画面风格，仅输出提示词正文。',
    frames: '你是影视分镜师。请写一段可以直接用于视频生成的中文提示词，按时间先后交代可见的主体、动作、场景、景别、镜头运动、光线和风格。只描述素材中有依据的内容。',
    video: '分析所附视频，按画面中动作发生的先后顺序写出可直接用于视频生成的中文提示词。描述主体、环境、动作、镜头运动、景别、光线与节奏。发生明显切镜时分镜描述，单镜头直接写一段；只写有依据的细节，不猜测原作者的提示词，仅输出提示词正文。',
    breakdown: '按实际切镜和动作变化划分有意义的时间段。叙事分镜描述构图、人物、动作、景别、光色和剪辑；运镜动作区分人物和摄影机的移动，注明方向、速度和时机；',
    motion: '将@视频1中主体的动作迁移到参考图片中的主体，保持目标主体的外观及动作时序。',
    replace: '按描述编辑@视频1，以参考图片中指定的主体或物体替换目标，保持其余场景和镜头运动一致。',
  });
  const key = name => 'canvasflow-tool-prompt-v1:' + name;
  function override(name) {
    try {
      const text = localStorage.getItem(key(name))?.trim() || '';
      return text.length <= 4000 ? text : '';
    } catch { return ''; }
  }
  function get(name) { return override(name) || defaults[name]; }
  function save(name, value) {
    const text = value.trim();
    if (text.length > 4000) throw new Error('提示词最多 4000 字。');
    if (!text || text === defaults[name]) localStorage.removeItem(key(name));
    else localStorage.setItem(key(name), text);
    return text || defaults[name];
  }
  window.CanvasFlowToolPrompts = Object.freeze({ defaults, get, override, save });
})();
