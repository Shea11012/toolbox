// ==UserScript==
// @name         选中文本图片集 · 快捷键预览
// @namespace    scriptcats/clipboard-image-preview
// @version      2.2.0
// @description  自动缓存网页选中文本，按 Ctrl 预览其中的图片，支持有限预加载、左右切换及 Debug，不读写系统剪贴板。
// @match        https://south-plus.net/*
// @run-at       document-start
// @noframes
// @grant        none
// ==/UserScript==

(() => {
  'use strict';

  // 可配置项：单独按下并松开此键触发。Control = Ctrl，也支持 Alt、Shift、F2～F12。
  const CONFIG = Object.freeze({
    triggerKey: 'Control',
    loadTimeoutMs: 15000,
    preloadAhead: 3,       // 提前加载后面几张；设为 0 可关闭向前预加载。
    preloadBehind: 1,      // 保留/预加载前面几张，方便返回。
    maxConcurrentLoads: 2, // 包含当前图片在内，同时加载的数量。
    debug: true,
  });
  const MAX_TEXT_LENGTH = 1000000;
  const MAX_IMAGES = 500;
  const DEBUG_TEXT_LENGTH = 8192;
  const triggerKey = CONFIG.triggerKey === 'Ctrl' ? 'Control' : CONFIG.triggerKey;
  if (!['Control', 'Alt', 'Shift', ...Array.from({ length: 11 }, (_, i) => `F${i + 2}`)].includes(triggerKey)) {
    console.error('[选中文本图片预览] triggerKey 配置无效，请使用 Control、Alt、Shift 或 F2～F12。');
    return;
  }
  for (const [key, min, max] of [['preloadAhead', 0, 20], ['preloadBehind', 0, 20], ['maxConcurrentLoads', 1, 6]]) {
    if (!Number.isInteger(CONFIG[key]) || CONFIG[key] < min || CONFIG[key] > max) {
      console.error(`[选中文本图片预览] ${key} 必须是 ${min}～${max} 的整数。`);
      return;
    }
  }
  const triggerLabel = triggerKey === 'Control' ? 'Ctrl' : triggerKey;
  const pressedKeys = new Set();
  let armed = false;
  let overlay = null;

  // 仅保存在当前页面内存中；空选区不清除最近一次选择。
  let selectedText = { text: '', length: 0 };

  function captureSelection() {
    if (overlay) return; // 预览窗口内的 Debug 选区不能覆盖原文。
    let active = document.activeElement;
    while (active?.shadowRoot?.activeElement) active = active.shadowRoot.activeElement;
    let text;
    if (active?.tagName === 'INPUT' || active?.tagName === 'TEXTAREA') {
      if (active.tagName === 'INPUT' && !['text', 'search', 'url', 'tel'].includes(active.type)) return;
      if (typeof active.selectionStart !== 'number' || typeof active.selectionEnd !== 'number') return;
      text = active.value.slice(active.selectionStart, active.selectionEnd);
    } else {
      const selection = window.getSelection();
      if (!selection || selection.isCollapsed || !selection.anchorNode?.isConnected || !selection.focusNode?.isConnected) return;
      text = selection.toString();
    }
    if (!text.trim()) return;
    // 超大选区仅记录长度，避免长期保留整段文本；预览时给出明确提示。
    selectedText = { text: text.length <= MAX_TEXT_LENGTH ? text : '', length: text.length };
  }

  document.addEventListener('selectionchange', captureSelection, true);
  document.addEventListener('select', captureSelection, true);
  window.addEventListener('pointerup', captureSelection, true);
  window.addEventListener('keyup', captureSelection, true);

  function imageUrl(text) {
    const value = text.trim();
    if (!/^https?:\/\/\S+$/i.test(value)) return null;
    try {
      const url = new URL(value);
      return url.hostname ? url.href : null;
    } catch {
      return null;
    }
  }

  function parseImages(text) {
    if (text.length > MAX_TEXT_LENGTH) throw new Error('选中文本超过 100 万字符，请缩小选择范围。');
    const urls = [];
    const seen = new Set();
    let truncated = false;
    function add(value) {
      const url = imageUrl(value);
      if (!url || seen.has(url)) return;
      if (urls.length >= MAX_IMAGES) {
        truncated = true;
        return;
      }
      seen.add(url);
      urls.push(url);
    }
    // 在 BBCode 边界或紧接下一个 URL 的分隔符前停止，不吞掉相邻链接。
    const pattern = /https?:\/\/(?:(?!\[\/?(?:img|url)\b|[,;|](?=https?:\/\/))[^\s<>"'`，。；！？、【】「」『』])+/gi;
    function addPlain(fragment) {
      for (const match of fragment.matchAll(pattern)) {
        const value = match[0];
        const pairs = { '(': ')', '[': ']', '{': '}', '（': '）' };
        const balance = new Map(Object.values(pairs).map((close) => [close, 0]));
        for (const char of value) {
          if (pairs[char]) balance.set(pairs[char], balance.get(pairs[char]) + 1);
          else if (balance.has(char)) balance.set(char, balance.get(char) - 1);
        }
        let end = value.length;
        while (end > 0) {
          const char = value[end - 1];
          if (/[.,;:!?|]/.test(char)) end--;
          else if (balance.has(char) && balance.get(char) < 0) {
            balance.set(char, balance.get(char) + 1);
            end--;
          } else break;
        }
        add(value.slice(0, end));
      }
    }
    // 标签内外都解析，保持混合文本的原始顺序；完整 img 地址保留末尾特殊字符。
    let cursor = 0;
    // 遇到下一处 opening tag 即停止本次匹配，避免大量残缺标签反复扫描全文。
    for (const match of text.matchAll(/\[img(?:=[^\]\r\n]*)?\]((?:(?!\[img(?:=|\]))[\s\S])*?)\[\/img\]/gi)) {
      addPlain(text.slice(cursor, match.index));
      if (imageUrl(match[1]) && Array.from(match[1].matchAll(pattern)).length === 1) add(match[1]);
      else addPlain(match[1]);
      cursor = match.index + match[0].length;
    }
    addPlain(text.slice(cursor));
    return { urls, mode: '自动提取：普通 URL / BBCode / 混合文本', truncated };
  }

  function updateDebug(state, result) {
    state.debug.result = result;
    state.status.textContent = result;
    if (!CONFIG.debug) return;
    const json = JSON.stringify(state.debug, null, 2);
    state.report.textContent = json;
    console.info('[选中文本图片预览 Debug]', json);
  }

  function releaseImage(entry) {
    clearTimeout(entry.timer);
    entry.timer = null;
    if (entry.img) {
      entry.img.onload = null;
      entry.img.onerror = null;
      entry.img.removeAttribute('src');
      entry.img.remove();
      entry.img = null;
    }
  }

  function stopImage(state) {
    for (const entry of state.images.values()) releaseImage(entry);
    state.images.clear();
    state.priority = [];
    state.img = null;
  }

  function closePreview() {
    if (!overlay) return;
    const state = overlay;
    overlay = null;
    stopImage(state);
    state.host.remove();
    if (state.previousFocus?.isConnected) state.previousFocus.focus({ preventScroll: true });
  }

  function renderImage(state) {
    if (overlay !== state) return;
    const entry = state.images.get(state.index);
    if (!entry) return;
    if (state.img && state.img !== entry.img) state.img.remove();
    state.img = entry.img;
    state.debug.request = { src: state.urls[state.index], referrerPolicy: 'no-referrer', timeoutMs: CONFIG.loadTimeoutMs };
    delete state.debug.dimensions;
    if (entry.img) {
      state.stage.append(entry.img);
      entry.img.hidden = entry.status !== 'loaded';
    }
    if (entry.status === 'loaded') {
      const { naturalWidth: width, naturalHeight: height } = entry.img;
      state.debug.dimensions = { width, height };
      updateDebug(state, `${width} × ${height}`);
    } else if (entry.status === 'error') {
      state.details.open = CONFIG.debug;
      updateDebug(state, entry.error);
    } else updateDebug(state, '正在加载图片…');
  }

  function pumpImages(state) {
    if (overlay !== state) return;
    let active = [...state.images.values()].filter((entry) => entry.status === 'loading').length;
    for (const index of state.priority) {
      if (active >= CONFIG.maxConcurrentLoads) break;
      const entry = state.images.get(index);
      if (entry.status !== 'queued') continue;
      active++;
      entry.status = 'loading';
      const img = document.createElement('img');
      entry.img = img;
      img.alt = `第 ${index + 1} 张图片`;
      img.hidden = true;
      img.referrerPolicy = 'no-referrer';
      img.decoding = 'async';
      img.fetchPriority = index === state.index ? 'high' : 'low';
      const finish = (error) => {
        // 关闭、替换列表或淘汰条目后，旧回调不得修改新的队列。
        if (overlay !== state || state.images.get(index) !== entry || entry.img !== img || entry.status !== 'loading') return;
        clearTimeout(entry.timer);
        entry.timer = null;
        img.onload = img.onerror = null;
        entry.status = error ? 'error' : 'loaded';
        entry.error = error;
        if (error) releaseImage(entry);
        if (index === state.index) renderImage(state);
        pumpImages(state);
      };
      img.onload = () => finish(img.naturalWidth && img.naturalHeight ? null : '图片没有有效尺寸，可按左右键继续查看。');
      img.onerror = () => finish('图片加载失败，原因未确定。可按左右键继续；请查看 Debug 中的 URL。');
      entry.timer = setTimeout(() => finish('图片加载超时，可按左右键继续查看。'), CONFIG.loadTimeoutMs);
      img.src = state.urls[index];
    }
  }

  function showImage(state, index) {
    if (overlay !== state || !state.urls.length) return;
    if (state.img) state.img.remove();
    state.img = null;
    state.index = (index + state.urls.length) % state.urls.length;
    const priority = new Set([state.index]);
    for (let offset = 1; offset <= CONFIG.preloadAhead; offset++) priority.add((state.index + offset) % state.urls.length);
    for (let offset = 1; offset <= CONFIG.preloadBehind; offset++) priority.add((state.index - offset % state.urls.length + state.urls.length) % state.urls.length);
    state.priority = [...priority];
    for (const [key, entry] of state.images) {
      if (!priority.has(key)) {
        releaseImage(entry);
        state.images.delete(key);
      }
    }
    for (const key of priority) {
      if (!state.images.has(key)) state.images.set(key, { status: 'queued', img: null, timer: null });
    }
    // 快速切换时，当前图片优先获得一个请求名额，不等待后台慢图。
    const current = state.images.get(state.index);
    if (current.status === 'queued') {
      const loading = state.priority.filter((key) => state.images.get(key).status === 'loading');
      if (loading.length >= CONFIG.maxConcurrentLoads) {
        const entry = state.images.get(loading[loading.length - 1]);
        releaseImage(entry);
        entry.status = 'queued';
      }
    }
    if (current.img) current.img.fetchPriority = 'high';
    state.counter.textContent = `${state.index + 1} / ${state.urls.length}${state.truncated ? '（已截取前 500 张）' : ''}`;
    state.previous.disabled = state.next.disabled = state.urls.length < 2;
    state.debug.index = state.index + 1;
    state.debug.finalUrl = state.urls[state.index];
    state.details.open = false;
    pumpImages(state);
    renderImage(state);
  }

  function resetGallery(state) {
    stopImage(state);
    state.urls = [];
    state.index = 0;
    state.counter.textContent = '0 / 0';
    state.previous.disabled = state.next.disabled = true;
    state.details.open = false;
  }

  function acceptText(state, text, source, originalLength = text.length) {
    resetGallery(state);
    state.debug = {
      version: '2.2.0', source,
      selectionText: { text: text.slice(0, DEBUG_TEXT_LENGTH), length: originalLength, truncated: originalLength > DEBUG_TEXT_LENGTH },
      note: '图片错误事件不提供 HTTP 状态码、响应类型或重定向后的地址，加载失败不能证明链接不是图片。',
    };
    try {
      if (originalLength > MAX_TEXT_LENGTH) throw new Error('选中文本超过 100 万字符，请缩小选择范围。');
      const parsed = parseImages(text);
      state.urls = parsed.urls;
      state.truncated = parsed.truncated;
      state.debug.parseMode = parsed.mode;
      state.debug.urls = parsed.urls;
      state.debug.truncated = parsed.truncated;
      if (!state.urls.length) {
        state.details.open = CONFIG.debug;
        updateDebug(state, originalLength ? '选中文本中未找到有效的 HTTP/HTTPS 图片 URL 或 [img]…[/img]。'
          : `尚未选中文字。请关闭窗口，在网页中选中图片链接或含链接的文本，再单独按 ${triggerLabel}。`);
        return;
      }
      showImage(state, 0);
    } catch (error) {
      state.details.open = CONFIG.debug;
      updateDebug(state, error.message);
    }
  }

  function readSelection(state) {
    acceptText(state, selectedText.text, '页面选区缓存', selectedText.length);
  }

  function openPreview() {
    captureSelection(); // 在弹窗夺取焦点前同步捕获，避免 selectionchange 的时序影响。
    const previousFocus = document.activeElement;
    const host = document.createElement('div');
    host.style.cssText = 'all:initial!important;position:fixed!important;inset:0!important;z-index:2147483647!important;pointer-events:none!important;';
    const root = host.attachShadow({ mode: 'closed' });
    const style = document.createElement('style');
    style.textContent = `
      * { box-sizing: border-box; }
      .backdrop { position: absolute; inset: 0; padding: 18px; display: flex;
        align-items: center; justify-content: center; background: #000d; pointer-events: auto;
        color: #fff; font: 14px/1.5 system-ui, sans-serif; }
      .panel { width: min(1100px, 100%); max-height: 100%; display: flex; flex-direction: column;
        gap: 12px; overflow: auto; overscroll-behavior: contain; padding: 16px;
        background: #17191f; border-radius: 12px; }
      .toolbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 10px; }
      .stage { display: flex; justify-content: center; min-height: 0; }
      img { display: block; max-width: 100%; max-height: 60dvh; object-fit: contain; }
      img[hidden], details[hidden] { display: none; }
      .panel > * { flex-shrink: 0; }
      .status, .hint { margin: 0; text-align: center; white-space: pre-line; overflow-wrap: anywhere; }
      .hint { color: #bbb; font-size: 12px; }
      button { padding: 8px 14px; border: 1px solid #ffffff55; border-radius: 7px;
        background: #30343f; color: #fff; font: inherit; cursor: pointer; }
      button:disabled { opacity: .4; cursor: default; }
      button:focus-visible, summary:focus-visible, pre:focus-visible { outline: 2px solid #9bc5ff; outline-offset: 2px; }
      details { padding: 10px; border: 1px solid #ffffff44; border-radius: 7px; }
      summary { color: #9bc5ff; cursor: pointer; }
      pre { max-height: 30dvh; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere;
        user-select: text; font: 12px/1.6 ui-monospace, monospace; overscroll-behavior: contain; }
    `;
    function element(tag, className, text) {
      const node = document.createElement(tag);
      if (className) node.className = className;
      if (text) node.textContent = text;
      return node;
    }
    function button(text) {
      const node = element('button', '', text);
      node.type = 'button';
      return node;
    }
    const backdrop = element('div', 'backdrop');
    backdrop.setAttribute('role', 'dialog');
    backdrop.setAttribute('aria-modal', 'true');
    backdrop.setAttribute('aria-label', '选中文本图片集预览');
    const panel = element('div', 'panel');
    const toolbar = element('div', 'toolbar');
    const previous = button('← 上一张');
    const next = button('下一张 →');
    const counter = element('span', 'counter', '0 / 0');
    counter.setAttribute('aria-live', 'polite');
    const read = button('重新加载');
    const close = button('关闭 ×');
    const stage = element('div', 'stage');
    const status = element('p', 'status');
    status.setAttribute('role', 'status');
    const hint = element('p', 'hint', `← / → 切换 · Esc / ${triggerLabel} 关闭 · 关闭后重新选择文字可更换图片列表`);
    const details = element('details');
    details.hidden = !CONFIG.debug;
    const summary = element('summary', '', 'Debug：选中文本、解析列表和当前 URL');
    const report = element('pre');
    report.tabIndex = 0;
    details.append(summary, report);
    toolbar.append(previous, counter, next, read, close);
    panel.append(toolbar, stage, status, hint, details);
    backdrop.append(panel);
    root.append(style, backdrop);
    (document.body || document.documentElement).append(host);
    const state = { host, root, previousFocus, previous, next, counter, read, close, stage, status, details, summary, report,
      urls: [], index: 0, img: null, images: new Map(), priority: [], debug: {} };
    overlay = state;
    previous.addEventListener('click', () => showImage(state, state.index - 1));
    next.addEventListener('click', () => showImage(state, state.index + 1));
    read.addEventListener('click', () => readSelection(state));
    close.addEventListener('click', closePreview);
    backdrop.addEventListener('click', (event) => { if (event.target === backdrop) closePreview(); });
    backdrop.addEventListener('wheel', (event) => { if (!panel.contains(event.target)) event.preventDefault(); }, { passive: false });
    backdrop.addEventListener('touchmove', (event) => { if (!panel.contains(event.target)) event.preventDefault(); }, { passive: false });
    close.focus({ preventScroll: true });
    readSelection(state);
  }

  function otherModifiers(event) {
    return (event.ctrlKey && triggerKey !== 'Control') || (event.altKey && triggerKey !== 'Alt') ||
      (event.shiftKey && triggerKey !== 'Shift') || event.metaKey;
  }

  window.addEventListener('keydown', (event) => {
    if (!event.isTrusted) return;
    const wasEmpty = pressedKeys.size === 0;
    pressedKeys.add(event.code || event.key);
    if (event.key === triggerKey) {
      if (!event.repeat) armed = wasEmpty && !otherModifiers(event);
      // F5/F11 等默认动作在 keydown 时执行，须在触发前阻止刷新或全屏。
      if (armed && /^F\d+$/.test(triggerKey)) event.preventDefault();
    } else {
      armed = false;
    }
    if (overlay && ['Escape', 'ArrowLeft', 'ArrowRight', 'Tab'].includes(event.key) &&
        (event.key === 'Tab' || !(event.ctrlKey || event.altKey || event.metaKey || event.shiftKey))) {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (event.key === 'Escape') closePreview();
      else if (event.key === 'ArrowLeft') showImage(overlay, overlay.index - 1);
      else if (event.key === 'ArrowRight') showImage(overlay, overlay.index + 1);
      else {
        const state = overlay;
        const controls = [state.previous, state.next, state.read, state.close];
        if (CONFIG.debug) {
          controls.push(state.summary);
          if (state.details.open) controls.push(state.report);
        }
        const enabled = controls.filter((control) => !control.disabled);
        const current = enabled.indexOf(state.root.activeElement || document.activeElement);
        const next = current < 0 ? (event.shiftKey ? enabled.length - 1 : 0)
          : (current + (event.shiftKey ? -1 : 1) + enabled.length) % enabled.length;
        enabled[next].focus({ preventScroll: true });
      }
    }
  }, true);

  window.addEventListener('keyup', (event) => {
    if (!event.isTrusted) return;
    pressedKeys.delete(event.code || event.key);
    if (event.key !== triggerKey) return;
    const shouldTrigger = armed && pressedKeys.size === 0 && !otherModifiers(event);
    armed = false;
    if (shouldTrigger) {
      event.preventDefault();
      if (overlay) closePreview();
      else openPreview();
    }
  }, true);

  window.addEventListener('blur', () => { armed = false; pressedKeys.clear(); });
  window.addEventListener('pointerdown', () => { armed = false; }, true);
  window.addEventListener('wheel', () => { armed = false; }, { capture: true, passive: true });
})();
