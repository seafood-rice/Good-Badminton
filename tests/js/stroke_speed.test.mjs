import test from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../../static/kestrel/views/workspace_model.js';
import { PREF_KEYS } from '../../static/kestrel/core/prefs.js';
import { STRINGS } from '../../static/kestrel/core/i18n.js';

const strokes = { schema: 2, strokes: [
  { frame: 30, hitter: 'lower', stroke: 'smash', group: 'smash' },
  { frame: 60, hitter: 'upper', stroke: 'lift', group: 'lift' },
  { frame: 90, hitter: 'lower', stroke: 'clear', group: 'clear' },
] };
const speeds = { schema: 1, model: 'drag_endpoint_v1', fps: 30, speeds: [
  { frame: 30, hitter: 'lower', speed_kmh: 214, flight_s: 1.0, reason: null },
  { frame: 60, hitter: 'upper', speed_kmh: null, flight_s: null, reason: 'link_broken' },
] };

test('speedByFrame: numbers only, bad docs give an empty map', () => {
  assert.deepEqual([...M.speedByFrame(speeds)], [[30, 214]]);
  assert.equal(M.speedByFrame(null).size, 0);
  assert.equal(M.speedByFrame({ speeds: 'x' }).size, 0);
  assert.equal(M.speedByFrame({ speeds: [{ frame: 'a', speed_kmh: 3 }] }).size, 0);
});

test('buildWorkspaceModel: joins speedKmh by frame; missing file = all null', () => {
  const m = M.buildWorkspaceModel({ strokes, speeds, fps: 30 });
  assert.deepEqual(m.strokes.map((s) => s.speedKmh), [214, null, null]);
  const bare = M.buildWorkspaceModel({ strokes, fps: 30 });
  assert.deepEqual(bare.strokes.map((s) => s.speedKmh), [null, null, null]);
});

test('activeSpeed: window [hit, hit + 1.5 s); the latest containing stroke decides, null if it has no speed', () => {
  const list = [
    { i: 1, time: 1.0, speedKmh: 214 },
    { i: 2, time: 2.0, speedKmh: null },
    { i: 3, time: 2.2, speedKmh: 150 },
  ];
  assert.equal(M.SPEED_SHOW_SEC, 1.5);
  assert.equal(M.activeSpeed(list, 0.99), null);
  assert.equal(M.activeSpeed(list, 1.0).i, 1);
  assert.equal(M.activeSpeed(list, 2.1), null);  // stroke 2 has no speed and supersedes stroke 1
  assert.equal(M.activeSpeed(list, 2.3).i, 3);   // overlaps stroke 1's window: latest wins
  assert.equal(M.activeSpeed(list, 3.69).i, 3);
  assert.equal(M.activeSpeed(list, 3.7), null);
  assert.equal(M.activeSpeed(list, 1.2, 0), null);
  assert.equal(M.activeSpeed(null, 1.0), null);
  assert.equal(M.activeSpeed(list, NaN), null);
});

test('activeSpeed: a later stroke with a speed supersedes an earlier one inside its window', () => {
  const list = [
    { i: 1, time: 1.0, speedKmh: 214 },
    { i: 2, time: 1.2, speedKmh: 150 },
  ];
  assert.equal(M.activeSpeed(list, 1.1).i, 1);
  assert.equal(M.activeSpeed(list, 1.3).i, 2);
  assert.equal(M.activeSpeed(list, 2.6).i, 2);   // stroke 1's window ended at 2.5; stroke 2's runs to 2.7
});

test('pref key and strings exist in both languages, with no validation wording', () => {
  assert.equal(PREF_KEYS.speedOverlay, 'kestrel_speed_overlay');
  for (const k of ['ws.speed', 'ws.speed_unit', 'ws.speed_toggle']) {
    for (const lang of ['zh', 'en']) {
      assert.ok(STRINGS[lang][k], `${lang} ${k}`);
      assert.doesNotMatch(STRINGS[lang][k], /valid|estimat|approx|约|估|验证/i);
    }
  }
});
