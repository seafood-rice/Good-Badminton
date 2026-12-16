import test from 'node:test';
import assert from 'node:assert/strict';
import { installEnv, removeEnv, everything } from './fake_dom.mjs';
import { createPlayer, parseVolume } from '../../static/kestrel/widgets/player.js';

function memPrefs(init = {}) {
  const m = new Map(Object.entries(init));
  return { get: (k, fb = null) => (m.has(k) ? m.get(k) : fb), set: (k, v) => { m.set(k, String(v)); return true; }, m };
}

test('parseVolume: clamps and defaults to 1', () => {
  assert.equal(parseVolume('0.4'), 0.4);
  assert.equal(parseVolume('7'), 1);
  assert.equal(parseVolume('-1'), 0);
  assert.equal(parseVolume('x'), 1);
  assert.equal(parseVolume(null), 1);
});

test('player: restores volume and mute from prefs; the mute button toggles and saves', () => {
  installEnv();
  try {
    const prefs = memPrefs({ kestrel_volume: '0.3', kestrel_muted: '1' });
    const p = createPlayer({ files: ['/a.mp4'], lang: 'en', prefs });
    assert.equal(p.video.volume, 0.3);
    assert.equal(p.video.muted, true);
    const mute = everything(p.el).find((e) => e.classList && e.classList.contains('ws-mute'));
    assert.equal(mute.getAttribute('aria-pressed'), 'true');
    mute.dispatch('click');
    assert.equal(p.video.muted, false);
    assert.equal(prefs.m.get('kestrel_muted'), '0');
    const range = everything(p.el).find((e) => e.classList && e.classList.contains('ws-vol-range'));
    range.value = '0.6';
    range.dispatch('input');
    assert.equal(p.video.volume, 0.6);
    assert.equal(prefs.m.get('kestrel_volume'), '0.6');
    range.value = '0';
    range.dispatch('input');
    assert.equal(p.video.muted, true, 'volume 0 reads as muted');
    p.destroy();
  } finally { removeEnv(); }
});

test('player: M toggles mute from inside the card, not from a text field; storage that throws is harmless', () => {
  installEnv();
  try {
    const prefs = { get: () => { throw new Error('denied'); }, set: () => { throw new Error('denied'); } };
    const p = createPlayer({ files: ['/a.mp4'], lang: 'zh', prefs });
    assert.equal(p.video.muted, false);
    p.el.dispatch('keydown', { key: 'm', target: p.video, preventDefault() {} });
    assert.equal(p.video.muted, true);
    p.el.dispatch('keydown', { key: 'm', target: { tagName: 'INPUT', type: 'text' }, preventDefault() {} });
    assert.equal(p.video.muted, true, 'typing in a text field does not toggle');
    p.destroy();
  } finally { removeEnv(); }
});

test('player: Ctrl / Alt / Meta + M leave mute alone', () => {
  installEnv();
  try {
    const p = createPlayer({ files: ['/a.mp4'], lang: 'en', prefs: memPrefs() });
    for (const mod of ['ctrlKey', 'altKey', 'metaKey']) {
      const ev = p.el.dispatch('keydown', { key: 'm', target: p.video, [mod]: true });
      assert.equal(p.video.muted, false, mod);
      assert.equal(ev.defaultPrevented, false, mod + ' keeps its browser meaning');
    }
    p.el.dispatch('keydown', { key: 'M', target: p.video, shiftKey: true });
    assert.equal(p.video.muted, true, 'Shift+M still toggles');
    p.destroy();
  } finally { removeEnv(); }
});

test('player: when every source fails, the mute button and volume slider are disabled with the other controls', () => {
  installEnv();
  try {
    const p = createPlayer({ files: ['/a.mp4', '/b.mp4'], lang: 'en', prefs: memPrefs() });
    const find = (cls) => everything(p.el).find((e) => e.classList && e.classList.contains(cls));
    p.video.error = { code: 4 };
    p.video.dispatch('error');
    assert.equal(p.video.src, '/b.mp4', 'second candidate tried');
    assert.equal(find('ws-mute').disabled, false);
    p.video.dispatch('error');
    assert.equal(find('ws-mute').disabled, true);
    assert.equal(find('ws-vol-range').disabled, true);
    assert.equal(find('ws-play').disabled, true);
    p.destroy();
  } finally { removeEnv(); }
});

test('player: theater button moves the card under body and back', () => {
  installEnv();
  try {
    const host = document.createElement('div');
    document.body.appendChild(host);
    const p = createPlayer({ files: ['/a.mp4'], lang: 'en', prefs: memPrefs() });
    host.appendChild(p.el);
    const th = everything(p.el).find((e) => e.classList && e.classList.contains('ws-theater'));
    th.dispatch('click');
    assert.equal(p.el.parentNode, document.body);
    assert.equal(th.getAttribute('aria-pressed'), 'true');
    th.dispatch('click');
    assert.equal(p.el.parentNode, host);
    p.destroy();
  } finally { removeEnv(); }
});

test('player: M does nothing once every source has failed', () => {
  installEnv();
  try {
    const prefs = memPrefs();
    const p = createPlayer({ files: ['/a.mp4'], lang: 'en', prefs });
    p.video.error = { code: 4 };
    p.video.dispatch('error');
    const ev = p.el.dispatch('keydown', { key: 'm', target: p.el });
    assert.equal(p.video.muted, false);
    assert.equal(ev.defaultPrevented, false);
    assert.equal(prefs.m.has('kestrel_muted'), false, 'nothing saved');
    p.destroy();
  } finally { removeEnv(); }
});

test('player: a failed source falls back to the next file once, and the players video flag clears', () => {
  installEnv();
  try {
    const seen = [];
    const p = createPlayer({ files: ['/a.mp4', '/b.mp4'], lang: 'en', prefs: memPrefs(), playersVideo: true, onSourceFallback: (i) => seen.push(i) });
    assert.equal(p.video.src, '/a.mp4');
    assert.equal(p.playersVideo, true);
    p.video.error = { code: 4 };
    p.video.dispatch('error');
    assert.equal(p.video.src, '/b.mp4');
    assert.deepEqual(seen, [1]);
    assert.equal(p.playersVideo, false);
    p.destroy();
  } finally { removeEnv(); }
});

test('player: destroy while in theater puts the card back and clears the body class', () => {
  installEnv();
  try {
    const host = document.createElement('div');
    document.body.appendChild(host);
    const p = createPlayer({ files: ['/a.mp4'], lang: 'en', prefs: memPrefs() });
    host.appendChild(p.el);
    everything(p.el).find((e) => e.classList && e.classList.contains('ws-theater')).dispatch('click');
    assert.equal(p.el.parentNode, document.body);
    assert.ok(document.body.classList.contains('ws-theater-open'));
    p.destroy();
    assert.equal(document.body.classList.contains('ws-theater-open'), false);
    assert.notEqual(p.el.parentNode, document.body, 'not left under body');
    assert.equal(p.el.parentNode, host, 'back in its place');
    assert.equal(document.body.childNodes.includes(p.el), false);
  } finally { removeEnv(); }
});

test('player: Escape on the document leaves theater', () => {
  const { doc } = installEnv();
  try {
    const keydown = [];
    doc.addEventListener = (type, fn) => { if (type === 'keydown') keydown.push(fn); };
    doc.removeEventListener = (type, fn) => { const i = keydown.indexOf(fn); if (i >= 0) keydown.splice(i, 1); };
    const host = document.createElement('div');
    document.body.appendChild(host);
    const p = createPlayer({ files: ['/a.mp4'], lang: 'en', prefs: memPrefs() });
    host.appendChild(p.el);
    const th = everything(p.el).find((e) => e.classList && e.classList.contains('ws-theater'));
    th.dispatch('click');
    assert.equal(th.getAttribute('aria-pressed'), 'true');
    assert.equal(keydown.length, 1);
    keydown[0]({ key: 'Escape', target: doc.body });
    assert.equal(th.getAttribute('aria-pressed'), 'false');
    assert.equal(p.el.parentNode, host);
    assert.equal(document.body.classList.contains('ws-theater-open'), false);
    p.destroy();
    assert.equal(keydown.length, 0, 'released on destroy');
  } finally { removeEnv(); }
});

const chip = (key, value, extra = {}) => ({ key, value, sub: 'clear', tone: 'lower', newest: false, top: false, ...extra });

test('player strip: hidden without a function; one chip per hit, newest and top marked; toggle saves', () => {
  installEnv();
  try {
    const prefs = memPrefs();
    const p = createPlayer({ files: ['/a.mp4'], lang: 'en', prefs });
    const find = (cls) => everything(p.el).find((e) => e.classList && e.classList.contains(cls));
    const strip = find('ws-sp-strip');
    const btn = find('ws-speed-btn');
    assert.equal(btn.hidden, true, 'no overlay function: no toggle');
    assert.equal(strip.hidden, true);
    p.setOverlay((t) => (t >= 1 && t < 5 ? {
      items: [chip(30, '214', { top: true }), chip(48, '–', { tone: 'upper', newest: true })], more: 2,
    } : null));
    assert.equal(btn.hidden, false);
    assert.equal(btn.getAttribute('aria-pressed'), 'true', 'on by default');
    p.video.currentTime = 1.2;
    p.video.dispatch('timeupdate');
    assert.equal(strip.hidden, false);
    const chips = strip.children.filter((c) => c.classList.contains('ws-sp-chip'));
    assert.equal(chips.length, 2);
    assert.match(chips[0].textContent, /214/);
    assert.ok(chips[0].classList.contains('top') && chips[0].classList.contains('lower'));
    assert.ok(chips[1].classList.contains('newest') && chips[1].classList.contains('upper'));
    assert.ok(!chips[0].classList.contains('newest'));
    assert.equal(find('ws-sp-more').textContent, '+2');
    p.video.currentTime = 0.5;                 // scrub back before the hit
    p.video.dispatch('seeked');
    assert.equal(strip.hidden, true);
    p.video.currentTime = 1.5;
    p.video.dispatch('seeked');
    btn.dispatch('click');
    assert.equal(strip.hidden, true, 'toggled off');
    assert.equal(prefs.m.get('kestrel_speed_overlay'), '0');
    assert.equal(btn.getAttribute('aria-pressed'), 'false');
    p.setOverlay(null);
    assert.equal(btn.hidden, true);
    p.destroy();
  } finally { removeEnv(); }
});

test('player strip: chips are reused by key; still while paused or seeking; narrow stages show the last 3', () => {
  installEnv();
  try {
    let items = [chip(1, '100'), chip(2, '110', { newest: true })];
    const p = createPlayer({ files: ['/a.mp4'], lang: 'en', prefs: memPrefs() });
    const strip = everything(p.el).find((e) => e.classList && e.classList.contains('ws-sp-strip'));
    const stage = everything(p.el).find((e) => e.classList && e.classList.contains('ws-stage'));
    p.setOverlay(() => ({ items, more: 0 }));
    const kids = () => strip.children.filter((c) => c.classList.contains('ws-sp-chip'));
    const first = kids()[0];
    assert.ok(strip.classList.contains('still'), 'paused: no entry motion');
    p.video.paused = false;
    items = [chip(1, '100'), chip(2, '110'), chip(3, '120', { newest: true })];
    p.video.dispatch('timeupdate');
    assert.equal(kids().length, 3);
    assert.equal(kids()[0], first, 'an existing chip is kept, so only the new one enters');
    assert.ok(!kids()[1].classList.contains('newest'), 'the previous newest steps back');
    assert.ok(!strip.classList.contains('still'), 'playing: the new chip may enter with motion');
    p.video.seeking = true;
    p.video.dispatch('seeked');
    assert.ok(strip.classList.contains('still'));
    p.video.seeking = false;
    items = [1, 2, 3, 4, 5].map((k) => chip(k, String(k), { newest: k === 5 }));
    stage.clientWidth = 400;
    p.video.dispatch('timeupdate');
    assert.deepEqual(kids().map((c) => c.getAttribute('data-key')), ['3', '4', '5']);
    assert.equal(strip.children.find((c) => c.classList.contains('ws-sp-more')).textContent, '+2');
    p.destroy();
  } finally { removeEnv(); }
});

test('player strip: a saved "off" is restored', () => {
  installEnv();
  try {
    const p = createPlayer({ files: ['/a.mp4'], lang: 'en', prefs: memPrefs({ kestrel_speed_overlay: '0' }) });
    p.setOverlay(() => ({ items: [chip(1, '100', { newest: true })], more: 0 }));
    p.setMarks([{ time: 10, level: 0.5, tone: 'lower', label: '100 km/h' }]);
    const strip = everything(p.el).find((e) => e.classList && e.classList.contains('ws-sp-strip'));
    const marks = everything(p.el).find((e) => e.classList && e.classList.contains('ws-marks'));
    p.video.duration = 100;
    p.video.dispatch('durationchange');
    p.video.dispatch('timeupdate');
    assert.equal(strip.hidden, true);
    assert.equal(marks.hidden, true);
    p.destroy();
  } finally { removeEnv(); }
});

test('player marks: a tick per hit above the seek bar; hover shows its label; click jumps just before the hit', () => {
  installEnv();
  try {
    const p = createPlayer({ files: ['/a.mp4'], lang: 'en', prefs: memPrefs() });
    const find = (cls) => everything(p.el).find((e) => e.classList && e.classList.contains(cls));
    const marks = find('ws-marks');
    assert.equal(marks.hidden, true, 'no marks yet');
    p.setMarks([{ time: 42, level: 0.7, tone: 'lower', label: '214 km/h · Smash · 0:42' }, { time: 80, level: 0.3, tone: 'upper', label: '90 km/h' }]);
    assert.equal(marks.hidden, true, 'no duration yet');
    p.video.duration = 100;
    p.video.dispatch('durationchange');
    assert.equal(marks.hidden, false);
    assert.equal(marks.getAttribute('aria-label'), 'Shot speeds');
    const ticks = marks.children.filter((c) => c.classList.contains('ws-mark'));
    assert.equal(ticks.length, 2);
    assert.equal(ticks[0].style.left, '42%');
    assert.ok(ticks[0].classList.contains('lower') && ticks[1].classList.contains('upper'));
    assert.equal(ticks[0].getAttribute('aria-label'), '214 km/h · Smash · 0:42');
    const tip = find('ws-mark-tip');
    ticks[0].dispatch('pointerenter');
    assert.equal(tip.hidden, false);
    assert.equal(tip.textContent, '214 km/h · Smash · 0:42');
    ticks[0].dispatch('pointerleave');
    assert.equal(tip.hidden, true);
    p.video.readyState = 1;
    ticks[0].dispatch('click');
    assert.ok(Math.abs(p.video.currentTime - 41.6) < 1e-9);
    p.setMarks(null);
    assert.equal(marks.hidden, true);
    p.destroy();
  } finally { removeEnv(); }
});

test('player overlay: the toggle label is i18n text and its [hidden] state is styled to hide', async () => {
  installEnv();
  try {
    const p = createPlayer({ files: ['/a.mp4'], lang: 'zh', prefs: memPrefs() });
    const btn = everything(p.el).find((e) => e.classList && e.classList.contains('ws-speed-btn'));
    assert.equal(btn.textContent, '公里/小时');
    p.destroy();
  } finally { removeEnv(); }
  const { readFileSync } = await import('node:fs');
  const css = readFileSync(new URL('../../static/kestrel/widgets.css', import.meta.url), 'utf8');
  assert.match(css, /\.ws-speed-btn\[hidden\]\s*\{\s*display:\s*none/, '.ws-ibtn display:grid would otherwise override [hidden]');
  assert.match(css, /\.ws-ibtn\.ws-speed-btn\s*\{[^}]*width:\s*auto/, 'the speed toggle must out-specify .ws-ibtn width:36px');
});
