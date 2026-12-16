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

const R = [{ id: 'r1', start: 0.5, end: 6.0 }, { id: 'r2', start: 10.0, end: 14.0 }];
const S = (time, hitter, speedKmh, rallyId, extra = {}) => ({ frame: Math.round(time * 30), time, hitter, speedKmh, rallyId, type: 'clear', ...extra });

test('rallyStrip: the hits of the rally being played, up to the current moment', () => {
  const list = [S(1.0, 'lower', 145, 'r1'), S(1.6, 'upper', null, 'r1'), S(2.8, 'lower', 210, 'r1'), S(11.0, 'upper', 133, 'r2')];
  assert.equal(M.rallyStrip(list, R, 0.9), null, 'before the first hit');
  const a = M.rallyStrip(list, R, 1.7);
  assert.deepEqual(a.items.map((x) => x.time), [1.0, 1.6]);
  assert.equal(a.items[1].newest, true);
  assert.equal(a.items[0].newest, false);
  assert.equal(a.more, 0);
  const b = M.rallyStrip(list, R, 7.49);
  assert.deepEqual(b.items.map((x) => x.time), [1.0, 1.6, 2.8], 'kept until 1.5 s after the rally ends');
  assert.equal(M.rallyStrip(list, R, 7.5), null, 'cleared 1.5 s after the rally end');
  assert.equal(M.rallyStrip(list, R, 10.5), null, 'next rally started, no hit yet');
  assert.deepEqual(M.rallyStrip(list, R, 11.2).items.map((x) => x.time), [11.0], 'a new rally starts a fresh strip');
});

test('rallyStrip: a last hit after the rally end keeps the strip 1.5 s past that hit', () => {
  const list = [S(5.0, 'lower', 145, 'r1'), S(6.3, 'upper', 120, 'r1')];
  assert.ok(M.rallyStrip(list, R, 7.7));
  assert.equal(M.rallyStrip(list, R, 7.8), null);
});

test('rallyStrip: the fastest shot is marked only when two or more hits have a speed', () => {
  const list = [S(1.0, 'lower', 145, 'r1'), S(1.6, 'upper', null, 'r1'), S(2.8, 'lower', 210, 'r1'), S(3.5, 'upper', 160, 'r1')];
  assert.deepEqual(M.rallyStrip(list, R, 1.7).items.map((x) => x.top), [false, false], 'one speed: no mark');
  assert.deepEqual(M.rallyStrip(list, R, 4).items.map((x) => x.top), [false, false, true, false]);
  const tie = [S(1.0, 'lower', 150, 'r1'), S(2.0, 'upper', 150, 'r1')];
  assert.deepEqual(M.rallyStrip(tie, R, 3).items.map((x) => x.top), [true, false], 'a tie marks the first');
});

test('rallyStrip: the last 6 hits, with a count of the earlier ones; the fastest counts every hit', () => {
  const list = Array.from({ length: 9 }, (_, k) => S(1 + k * 0.5, k % 2 ? 'upper' : 'lower', k === 0 ? 300 : 100 + k, 'r1'));
  const v = M.rallyStrip(list, R, 6);
  assert.equal(v.items.length, 6);
  assert.equal(v.more, 3);
  assert.equal(v.items[0].time, 2.5);
  assert.ok(v.items.every((x) => !x.top), 'the rally top (300) has scrolled off: no visible chip is marked');
  assert.equal(M.rallyStrip(list, R, 6, { max: 3 }).more, 6);
});

test('rallyStrip: no rally boundaries -> hits less than 3 s apart form one strip, cleared 3 s after the last', () => {
  const list = [S(1.0, 'lower', 145, null), S(2.0, 'upper', 133, null), S(6.0, 'lower', 150, null), S(7.0, 'upper', 151, null)];
  assert.deepEqual(M.rallyStrip(list, [], 2.5).items.map((x) => x.time), [1.0, 2.0]);
  assert.equal(M.rallyStrip(list, [], 5.0), null, '3 s after the last hit');
  assert.deepEqual(M.rallyStrip(list, [], 7.1).items.map((x) => x.time), [6.0, 7.0], 'a 4 s gap starts a new strip');
  assert.deepEqual(M.rallyStrip([S(2.0, 'upper', 133, null)], R, 2.5).items.map((x) => x.time), [2.0],
    'a hit outside every rally uses the gap rule even when rallies exist');
});

test('rallyStrip: bad input is harmless', () => {
  assert.equal(M.rallyStrip(null, R, 1), null);
  assert.equal(M.rallyStrip([S(1, 'lower', 1, 'r1')], R, NaN), null);
  assert.equal(M.rallyStrip([{ time: null }, null], R, 1), null);
  assert.ok(M.rallyStrip([S(1, 'lower', 1, 'r1')], null, 1.2));
});

test('speedMarks: one mark per hit with a speed, in time order', () => {
  const list = [S(3.0, 'lower', 210, 'r1'), S(1.0, 'upper', null, 'r1'), S(2.0, 'upper', 133, 'r1'), { time: null, speedKmh: 99 }];
  assert.deepEqual(M.speedMarks(list).map((x) => [x.time, x.speedKmh, x.hitter]), [[2.0, 133, 'upper'], [3.0, 210, 'lower']]);
  assert.deepEqual(M.speedMarks(null), []);
});

test('pref key and strings exist in both languages, with no validation wording', () => {
  assert.equal(PREF_KEYS.speedOverlay, 'kestrel_speed_overlay');
  for (const k of ['ws.speed', 'ws.speed_unit', 'ws.speed_toggle', 'ws.speed_marks']) {
    for (const lang of ['zh', 'en']) {
      assert.ok(STRINGS[lang][k], `${lang} ${k}`);
      assert.doesNotMatch(STRINGS[lang][k], /valid|estimat|approx|约|估|验证/i);
    }
  }
});
