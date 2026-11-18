'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');
const source = readFileSync(`${__dirname}/clipboard-image-preview.user.js`, 'utf8');
const sample = ['ZOP2a', 'j0Q0q', 'OroGy', 'gszKj', 'VLs9e', 's5WBt'].map((id) => `https://i.urusai.cc/${id}.gif`);
const flush = () => new Promise(setImmediate);

function setup(selectionText = () => sample.map((url) => `[img]${url}[/img]`).join('\n'), config = {}) {
  const elements = [];
  const timers = new Map();
  const logs = [];
  let timerId = 0;
  let clipboardReads = 0;
  let clipboardWrites = 0;
  let selectionOverride;
  class Target {
    listeners = new Map();
    addEventListener(type, fn) {
      const list = this.listeners.get(type) || [];
      list.push(fn);
      this.listeners.set(type, list);
    }
    emit(type, values = {}) {
      const event = { isTrusted: true, preventDefault() {}, stopImmediatePropagation() {}, ...values };
      for (const fn of this.listeners.get(type) || []) fn(event);
    }
  }
  class Element extends Target {
    constructor(tag) {
      super();
      this.tag = tag;
      this.tagName = tag.toUpperCase();
      this.style = {};
      this.children = [];
      this.parent = null;
      elements.push(this);
    }
    get isConnected() { return this === document.body || this === document.documentElement || Boolean(this.parent?.isConnected); }
    append(...children) {
      for (const child of children) {
        child.remove();
        child.parent = this;
        this.children.push(child);
      }
    }
    attachShadow() { const root = new Element('shadow'); root.parent = this; return root; }
    setAttribute(name, value) { this[name] = value; }
    removeAttribute(name) { delete this[name]; }
    remove() {
      if (this.parent) this.parent.children = this.parent.children.filter((child) => child !== this);
      this.parent = null;
    }
    focus() { document.activeElement = this; }
    contains(target) { return target === this || this.children.some((child) => child.contains(target)); }
  }
  const document = new Target();
  document.createElement = (tag) => new Element(tag);
  document.body = new Element('body');
  document.documentElement = new Element('html');
  document.activeElement = document.body;
  const window = new Target();
  window.getSelection = () => {
    const text = selectionOverride ?? selectionText();
    return { isCollapsed: !text, anchorNode: document.body, focusNode: document.body, toString: () => text };
  };
  let code = source;
  if (config.triggerKey) code = code.replace("triggerKey: 'Control'", `triggerKey: '${config.triggerKey}'`);
  for (const key of ['preloadAhead', 'preloadBehind', 'maxConcurrentLoads']) {
    if (key in config) code = code.replace(new RegExp(`${key}: \\d+`), `${key}: ${config[key]}`);
  }
  if (config.debug === false) code = code.replace('debug: true', 'debug: false');
  vm.runInNewContext(code, {
    document, window, URL,
    console: { info: (prefix, json) => logs.push({ prefix, data: JSON.parse(json) }), error: (message) => logs.push({ error: message }) },
    navigator: { clipboard: {
      readText: () => { clipboardReads++; throw new Error('Clipboard must not be read'); },
      writeText: () => { clipboardWrites++; throw new Error('Clipboard must not be written'); },
    } },
    setTimeout: (fn, delay) => { timers.set(++timerId, { fn, delay }); return timerId; },
    clearTimeout: (id) => timers.delete(id),
  });
  const key = (type, name, extra = {}) => window.emit(type, { key: name, code: name, ...extra });
  return {
    elements, timers, document, window, key, logs,
    get clipboardReads() { return clipboardReads; },
    get clipboardWrites() { return clipboardWrites; },
    async press(name = 'Control') { key('keydown', name); key('keyup', name); await flush(); },
    select(text, event = 'selectionchange') { selectionOverride = text; document.emit(event); },
    async replaceSelection(text) {
      key('keydown', 'Escape'); key('keyup', 'Escape');
      selectionOverride = text; document.emit('selectionchange');
      key('keydown', 'Control'); key('keyup', 'Control');
      await flush();
    },
    image() { return elements.findLast((el) => el.tag === 'img' && el.isConnected); },
    button(text) { return elements.findLast((el) => el.tag === 'button' && el.textContent === text); },
    counter() { return elements.findLast((el) => el.className === 'counter').textContent; },
    report() { return JSON.parse(elements.findLast((el) => el.tag === 'pre').textContent); },
    textIncludes(text) { return elements.some((el) => el.textContent?.includes(text)); },
  };
}

test('metadata only matches the requested site and uses no system clipboard or copy interception', () => {
  assert.deepEqual([...source.matchAll(/^\/\/ @match\s+(.+)$/gm)].map((match) => match[1]), ['https://south-plus.net/*']);
  assert.match(source, /^\/\/ @noframes$/m);
  assert.doesNotMatch(source, /elementFromPoint|caretPositionFromPoint|navigator\.clipboard|execCommand|addEventListener\('(?:copy|paste)'/);
});

test('the six user-provided GIFs parse in order and start with bounded preloading', async () => {
  const app = setup();
  await app.press();
  assert.equal(app.clipboardReads, 0);
  assert.deepEqual(app.report().urls, sample);
  assert.equal(app.image().src, sample[0]);
  assert.equal(app.counter(), '1 / 6');
  assert.equal(app.elements.filter((el) => el.tag === 'img').length, 2);
  const img = app.image();
  img.naturalWidth = 800;
  img.naturalHeight = 600;
  img.onload();
  assert.equal(img.hidden, false);
  assert.deepEqual(app.report().dimensions, { width: 800, height: 600 });
});

test('mixed BBCode, prose, markdown, HTML and plain URLs preserve order and deduplicate', async () => {
  const input = `第一张 ${sample[0]}\n[IMG] ${sample[1]} [/IMG]\n![预览](${sample[2]})\n<img src="${sample[3]}">\n${sample[4]},${sample[5]}\n${sample[0]}`;
  const app = setup(() => input);
  await app.press();
  assert.deepEqual(app.report().urls, sample);
});

test('multiple raw URLs accept spaces, newlines, Chinese punctuation and adjacent separators', async () => {
  for (const separator of [' ', '\n', '，', '；', ',', ';', '|']) {
    const app = setup(() => sample.join(separator));
    await app.press();
    assert.deepEqual(app.report().urls, sample, separator);
  }
});

test('handles adjacent BBCode, signed URLs, balanced brackets and extensionless links', async () => {
  const urls = ['https://images.example/a?signature=x!', 'https://images.example/photo_(1).png', 'https://images.example/view?id=2'];
  const app = setup(() => `[img]${urls[0]}[/img][img]${urls[1]}[/img] 原图：（${urls[2]}）。`);
  await app.press();
  assert.deepEqual(app.report().urls, urls);
});

test('left/right navigation wraps, retains nearby loads and does not reread clipboard', async () => {
  const app = setup();
  await app.press();
  const first = app.image();
  const oldLoad = first.onload;
  const oldError = first.onerror;
  app.button('下一张 →').emit('click');
  assert.equal(app.image().src, sample[1]);
  assert.equal(first.src, sample[0]);
  assert.equal(app.timers.size, 2);
  first.naturalWidth = 100;
  first.naturalHeight = 100;
  oldLoad();
  oldError();
  assert.equal(app.report().finalUrl, sample[1]);
  await app.press('ArrowLeft');
  assert.equal(app.image().src, sample[0]);
  app.button('← 上一张').emit('click');
  assert.equal(app.image().src, sample[5]);
  await app.press('ArrowRight');
  assert.equal(app.counter(), '1 / 6');
  assert.equal(app.clipboardReads, 0);
});

test('failed and timed-out images show debug and allow moving to the next image', async () => {
  for (const timeout of [false, true]) {
    const app = setup();
    await app.press();
    if (timeout) [...app.timers.values()][0].fn();
    else app.image().onerror();
    assert.equal(app.image(), undefined);
    assert.equal(app.timers.size, 2);
    assert.equal(app.elements.findLast((el) => el.tag === 'details').open, true);
    assert.match(app.report().result, timeout ? /超时/ : /原因未确定/);
    assert.equal(app.report().finalUrl, sample[0]);
    await app.press('ArrowRight');
    assert.equal(app.image().src, sample[1]);
  }
});

test('selection is cached without clipboard access and empty selections retain it', async () => {
  const app = setup(() => '');
  app.select(sample[1]);
  app.select('');
  assert.equal(app.elements.some((el) => el.tag === 'img'), false);
  await app.press();
  assert.equal(app.image().src, sample[1]);
  assert.equal(app.report().source, '页面选区缓存');
  assert.equal(app.report().selectionText.text, sample[1]);
  app.button('重新加载').emit('click');
  assert.equal(app.image().src, sample[1]);
  assert.equal(app.clipboardReads, 0);
  assert.equal(app.clipboardWrites, 0);
  await app.replaceSelection(sample[2]);
  assert.equal(app.image().src, sample[2]);
});

test('no selection gives instructions without starting image requests', async () => {
  const app = setup(() => '');
  await app.press();
  assert.equal(app.image(), undefined);
  assert.match(app.report().result, /尚未选中/);
  assert.equal(app.counter(), '0 / 0');
  assert.equal(app.clipboardReads, 0);
  assert.equal(app.clipboardWrites, 0);
});

test('Ctrl combinations, repeat events and synthetic events do not open the preview', async () => {
  const app = setup();
  for (const name of ['c', 'v', 'a']) {
    app.key('keydown', 'Control');
    app.key('keydown', name, { ctrlKey: true });
    app.key('keyup', name, { ctrlKey: true });
    app.key('keydown', 'Control', { repeat: true });
    app.key('keyup', 'Control');
  }
  for (const type of ['pointerdown', 'wheel', 'blur']) {
    app.key('keydown', 'Control');
    app.window.emit(type);
    app.key('keyup', 'Control');
  }
  app.key('keydown', 'Control', { isTrusted: false });
  app.key('keyup', 'Control', { isTrusted: false });
  await flush();
  assert.equal(app.clipboardReads, 0);
  assert.equal(app.elements.some((el) => el.tag === 'img'), false);
});

test('trigger key is configurable and Debug can be disabled', async () => {
  const app = setup(undefined, { triggerKey: 'F8', debug: false });
  await app.press();
  assert.equal(app.clipboardReads, 0);
  assert.equal(app.image(), undefined);
  await app.press('F8');
  assert.equal(app.clipboardReads, 0);
  assert.equal(app.image().src, sample[0]);
  assert.equal(app.logs.length, 0);
  assert.equal(app.elements.findLast((el) => el.tag === 'details').hidden, true);
  await app.press('F8');
  assert.equal(app.image(), undefined);
});

test('empty or unsupported input clears the gallery without a network request', async () => {
  for (const text of ['', '普通文本', '[img]javascript:alert(1)[/img]', 'file:///a.png', 'data:image/png;base64,abc']) {
    const app = setup(() => text);
    await app.press();
    assert.equal(app.image(), undefined);
    assert.equal(app.counter(), '0 / 0');
    assert.equal(app.button('下一张 →').disabled, true);
    assert.match(app.report().result, text ? /未找到/ : /尚未选中/);
  }
});

test('single image disables navigation buttons; Escape releases resources and restores focus', async () => {
  const app = setup(() => sample[0]);
  await app.press();
  assert.equal(app.button('← 上一张').disabled, true);
  assert.equal(app.button('下一张 →').disabled, true);
  await app.press('Escape');
  assert.equal(app.image(), undefined);
  assert.equal(app.timers.size, 0);
  assert.equal(app.document.activeElement, app.document.body);
});

test('large inputs and galleries are bounded and debug truncation is explicit', async () => {
  const app = setup(() => Array.from({ length: 501 }, (_, i) => `https://example.com/${i}`).join('\n'));
  await app.press();
  assert.equal(app.report().urls.length, 500);
  assert.equal(app.report().truncated, true);
  assert.equal(app.report().selectionText.truncated, true);
  assert.equal(app.report().selectionText.text.length, 8192);
  await app.replaceSelection('x'.repeat(1000001));
  assert.match(app.report().result, /超过 100 万/);
  assert.equal(app.image(), undefined);
});

test('Tab navigation includes debug and skips disabled navigation controls', async () => {
  const app = setup(() => sample[0]);
  await app.press();
  app.image().onerror();
  await app.press('Tab');
  assert.equal(app.document.activeElement.tag, 'summary');
  await app.press('Tab');
  assert.equal(app.document.activeElement.tag, 'pre');
  await app.press('Tab');
  assert.equal(app.document.activeElement.textContent, '重新加载');
});

test('selections inside the preview do not overwrite the cached page text', async () => {
  const app = setup();
  await app.press();
  app.select('debug selection');
  app.button('重新加载').emit('click');
  assert.equal(app.image().src, sample[0]);
  app.select('');
  await app.press('Escape');
  await app.press();
  assert.equal(app.image().src, sample[0]);
});

test('multiple URLs inside a nonstandard img tag are still separate candidates', async () => {
  for (const separator of [',', ';', '|', '\n', ' ']) {
    const app = setup(() => `[img]${sample.join(separator)}[/img]`);
    await app.press();
    assert.deepEqual(app.report().urls, sample);
  }
});

test('malformed tag and bracket storms do not block parsing', { timeout: 2000 }, async () => {
  for (const text of ['[img]'.repeat(30000) + sample[0], sample[0] + ')'.repeat(100000)]) {
    const app = setup(() => text);
    await app.press();
    assert.deepEqual(app.report().urls, [sample[0]]);
  }
});

test('configured function keys suppress native actions only when used standalone', async () => {
  const app = setup(undefined, { triggerKey: 'F5' });
  let prevented = 0;
  app.key('keydown', 'F5', { preventDefault: () => prevented++ });
  app.key('keyup', 'F5');
  await flush();
  assert.equal(prevented, 1);
  assert.equal(app.clipboardReads, 0);
  app.key('keydown', 'F5', { ctrlKey: true, preventDefault: () => prevented++ });
  app.key('keyup', 'F5', { ctrlKey: true });
  assert.equal(prevented, 1);
});

function loaded(img) {
  img.naturalWidth = 800;
  img.naturalHeight = 600;
  img.onload();
}
const pendingImages = (app) => app.elements.filter((el) => el.tag === 'img' && el.src && el.onload);
const cachedImages = (app) => app.elements.filter((el) => el.tag === 'img' && el.src);

test('a 500-image gallery only preloads the nearby window with bounded concurrency', async () => {
  const urls = Array.from({ length: 500 }, (_, i) => `https://example.com/${i}.gif`);
  const app = setup(() => urls.join('\n'));
  await app.press();
  assert.deepEqual(pendingImages(app).map((img) => img.src), urls.slice(0, 2));
  while (pendingImages(app).length) {
    assert.ok(pendingImages(app).length <= 2);
    loaded(pendingImages(app)[0]);
  }
  assert.deepEqual(cachedImages(app).map((img) => img.src), [...urls.slice(0, 4), urls[499]]);
  assert.equal(app.timers.size, 0);
  assert.equal(app.image().src, urls[0]);
  assert.equal(cachedImages(app).filter((img) => img.isConnected).length, 1);
});

test('switching to a preloaded image reuses the exact element without reloading', async () => {
  const app = setup();
  await app.press();
  const first = app.image();
  const second = pendingImages(app)[1];
  loaded(second); // background finishes before the visible image
  assert.equal(app.image(), first);
  assert.match(app.report().result, /正在加载/);
  await app.press('ArrowRight');
  assert.equal(app.image(), second);
  assert.equal(second.hidden, false);
  assert.equal(second.onload, null);
  assert.deepEqual(app.report().dimensions, { width: 800, height: 600 });
  loaded(first);
  await app.press('ArrowLeft');
  assert.equal(app.image(), first);
  assert.equal(first.hidden, false);
});

test('rapid navigation prioritizes current image and ignores cancelled request callbacks', async () => {
  const app = setup();
  await app.press();
  const first = app.image();
  const staleLoad = first.onload;
  const staleError = first.onerror;
  const staleTimeout = [...app.timers.values()][0].fn;
  await app.press('ArrowRight');
  await app.press('ArrowRight');
  assert.equal(first.src, undefined);
  assert.equal(app.image().src, sample[2]);
  assert.equal(pendingImages(app).length, 2);
  staleLoad(); staleError(); staleTimeout();
  assert.equal(app.image().src, sample[2]);
  assert.match(app.report().result, /正在加载/);
  assert.equal(pendingImages(app).length, 2);
});

test('background failure frees a slot without overwriting the current image status', async () => {
  const app = setup();
  await app.press();
  const background = pendingImages(app)[1];
  background.onerror();
  assert.match(app.report().result, /正在加载/);
  assert.equal(app.report().finalUrl, sample[0]);
  assert.equal(pendingImages(app).length, 2);
  await app.press('ArrowRight');
  assert.equal(app.image(), undefined);
  assert.match(app.report().result, /加载失败/);
  await app.press('ArrowRight');
  assert.equal(app.image().src, sample[2]);
});

test('closing or replacing a gallery releases all cached images and invalidates callbacks', async () => {
  for (const close of [true, false]) {
    const app = setup();
    await app.press();
    const old = cachedImages(app);
    const callbacks = old.flatMap((img) => [img.onload, img.onerror]);
    const timers = [...app.timers.values()].map((timer) => timer.fn);
    if (close) await app.press('Escape');
    else await app.replaceSelection('https://example.com/new.gif');
    for (const img of old) assert.equal(img.src, undefined);
    for (const callback of [...callbacks, ...timers]) callback();
    assert.equal(pendingImages(app).length, close ? 0 : 1);
    assert.equal(app.timers.size, close ? 0 : 1);
    assert.equal(app.image()?.src, close ? undefined : 'https://example.com/new.gif');
  }
});

test('preload window and concurrency are configurable, including disabling preloading', async () => {
  const app = setup(undefined, { preloadAhead: 0, preloadBehind: 0, maxConcurrentLoads: 1 });
  await app.press();
  assert.equal(cachedImages(app).length, 1);
  const old = app.image();
  loaded(old);
  assert.equal(cachedImages(app).length, 1);
  await app.press('ArrowRight');
  assert.equal(old.src, undefined);
  assert.equal(cachedImages(app).length, 1);
  const serial = setup(undefined, { maxConcurrentLoads: 1 });
  await serial.press();
  assert.equal(pendingImages(serial).length, 1);
  await serial.press('ArrowRight');
  assert.equal(pendingImages(serial).length, 1);
  assert.equal(serial.image().src, sample[1]);
});

test('moving the window evicts distant images and keeps resources bounded', async () => {
  const app = setup(() => Array.from({ length: 30 }, (_, i) => `https://example.com/${i}`).join('\n'));
  await app.press();
  for (let i = 0; i < 40; i++) {
    while (pendingImages(app).length) loaded(pendingImages(app)[0]);
    assert.ok(cachedImages(app).length <= 5);
    assert.equal(app.image().src, `https://example.com/${i % 30}`);
    await app.press('ArrowRight');
    assert.ok(pendingImages(app).length <= 2);
  }
  await app.press('Escape');
  assert.equal(cachedImages(app).length, 0);
  assert.equal(app.timers.size, 0);
});

test('text input and textarea selections cache only the selected substring', async () => {
  for (const tag of ['input', 'textarea']) {
    const app = setup(() => '');
    const input = app.document.createElement(tag);
    input.type = 'text';
    input.value = `prefix ${sample[2]} suffix`;
    input.selectionStart = 7;
    input.selectionEnd = 7 + sample[2].length;
    app.document.body.append(input);
    input.focus();
    app.document.emit('select');
    input.selectionEnd = input.selectionStart; // lose selection before pressing Ctrl
    app.document.activeElement = app.document.body;
    await app.press();
    assert.equal(app.image().src, sample[2]);
    assert.equal(app.report().selectionText.text, sample[2]);
  }
});

test('password input selection is ignored and never replaces cached text', async () => {
  const app = setup(() => '');
  app.select(sample[0]);
  const input = app.document.createElement('input');
  input.type = 'password';
  input.value = sample[1];
  input.selectionStart = 0;
  input.selectionEnd = input.value.length;
  app.document.body.append(input);
  input.focus();
  app.document.emit('selectionchange');
  await app.press();
  assert.equal(app.image().src, sample[0]);
  assert.equal(app.clipboardWrites, 0);
});

test('keyboard and pointer selection completion cache text before selection disappears', async () => {
  for (const type of ['pointerup', 'keyup']) {
    let text = sample[3];
    const app = setup(() => text);
    app.window.emit(type, { key: 'Shift', code: 'Shift' });
    text = '';
    await app.press();
    assert.equal(app.image().src, sample[3]);
  }
});

test('latest nonempty selection replaces old cache even when it contains no image', async () => {
  const app = setup(() => '');
  app.select(sample[0]);
  app.select('新的普通文本');
  app.select(' \n ');
  await app.press();
  assert.equal(app.image(), undefined);
  assert.match(app.report().result, /未找到/);
  assert.equal(app.report().selectionText.text, '新的普通文本');
});

test('selection cache belongs to one page instance and is not persisted', async () => {
  const first = setup(() => '');
  first.select(sample[0]);
  await first.press();
  assert.equal(first.image().src, sample[0]);
  const fresh = setup(() => '');
  await fresh.press();
  assert.equal(fresh.image(), undefined);
  assert.match(fresh.report().result, /尚未选中/);
});
