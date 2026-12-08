// The profile switcher's model (core/profiles.js): pure, no DOM.
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ALL, normProfiles, resolveSelected, canWrite, uploadProfile, needsFirstProfile, switcherModel, videosQuery,
} from '../../static/kestrel/core/profiles.js';
import { STRINGS } from '../../static/kestrel/core/i18n.js';

const API = { profiles: [
  { id: 'a1', name: 'Me', relation: 'owner', birth_year: 1990 },
  { id: 'a2', name: 'Kid', relation: 'guardian', birth_year: 2015 },
  { id: 'a3', name: 'Shared', relation: 'coach', birth_year: null },
] };

test('normProfiles: clean rows, kinds from relation, junk dropped, duplicates dropped', () => {
  const rows = normProfiles({ profiles: [...API.profiles, null, { name: 'no id' }, { id: 'a1', name: 'dup' }, { id: 'a4', name: 5, relation: 'x' }] });
  assert.deepEqual(rows.map((r) => [r.id, r.kind]), [['a1', 'me'], ['a2', 'child'], ['a3', 'shared'], ['a4', 'me']]);
  assert.equal(rows[3].name, '');
  assert.equal(rows[0].birthYear, 1990);
  assert.equal(rows[2].birthYear, null);
  assert.deepEqual(normProfiles(null), []);
  assert.equal(normProfiles(API.profiles).length, 3);
});

test('resolveSelected: a saved profile that no longer exists falls back to all', () => {
  const rows = normProfiles(API);
  assert.equal(resolveSelected(rows, 'a2'), 'a2');
  assert.equal(resolveSelected(rows, 'gone'), ALL);
  assert.equal(resolveSelected([], 'a2'), ALL);
});

test('uploadProfile: the selected writable profile, the only writable one, else none', () => {
  const rows = normProfiles(API);
  assert.equal(uploadProfile(rows, 'a2'), 'a2');
  assert.equal(uploadProfile(rows, 'a3'), ALL);          // a coach's shared profile is read-only
  assert.equal(uploadProfile(rows, ALL), ALL);           // two writable profiles: do not guess
  assert.equal(uploadProfile(rows.filter((r) => r.id === 'a1'), ALL), 'a1');
  assert.equal(uploadProfile([], ALL), ALL);
  assert.equal(canWrite(rows[2]), false);
  assert.equal(canWrite(rows[0]), true);
  assert.equal(canWrite(null), false);
});

test('needsFirstProfile: only an empty list (a failed load is not "no profile")', () => {
  assert.equal(needsFirstProfile([]), true);
  assert.equal(needsFirstProfile(normProfiles(API)), false);
  assert.equal(needsFirstProfile(null), false);
  assert.equal(needsFirstProfile(undefined), false);
});

test('switcherModel: all first, the selection checked, tags, add-child always offered', () => {
  const rows = normProfiles(API);
  const m = switcherModel(rows, 'a2', 'en');
  assert.deepEqual(m.items.map((i) => i.id), [ALL, 'a1', 'a2', 'a3']);
  assert.equal(m.current, 'Kid');
  assert.deepEqual(m.items.map((i) => i.checked), [false, false, true, false]);
  assert.ok(m.items[1].tag);                              // exactly one "me" profile: tagged
  assert.ok(m.items[2].tag && m.items[3].tag);
  assert.equal(m.canAddChild, true);
  const none = switcherModel(rows, 'gone', 'zh');
  assert.equal(none.selected, ALL);
  assert.equal(none.items[0].checked, true);
  // several owner profiles (the legacy owner): none is labelled "me"
  const many = normProfiles({ profiles: [1, 2, 3].map((n) => ({ id: 'x' + n, name: 'P' + n, relation: 'owner' })) });
  assert.ok(switcherModel(many, ALL, 'en').items.slice(1).every((i) => i.tag === ''));
  assert.equal(switcherModel(null, ALL, 'en').items.length, 1);
});

test('videosQuery: nothing for all, the profile otherwise', () => {
  assert.deepEqual(videosQuery(ALL), {});
  assert.deepEqual(videosQuery('a2'), { profile: 'a2' });
});

test('every profile string exists in both languages', () => {
  const keys = Object.keys(STRINGS.en).filter((k) => k.startsWith('profile.') || k === 'plan.strategy_paid');
  assert.ok(keys.length > 20);
  for (const k of keys) assert.ok(STRINGS.zh[k], k);
});

test('the default is "All matches": nothing stored, or a profile that no longer exists', () => {
  // The owner's legacy matches have no profile until assigned, so a profile filter would show an empty library.
  const rows = normProfiles(API);
  for (const saved of [undefined, null, '', 'gone']) {
    assert.equal(resolveSelected(rows, saved), ALL, String(saved));
    const m = switcherModel(rows, saved, 'en');
    assert.equal(m.selected, ALL);
    assert.equal(m.items[0].id, ALL);
    assert.equal(m.items[0].checked, true);
    assert.deepEqual(videosQuery(m.selected), {});
  }
  assert.equal(switcherModel(rows, ALL, 'zh').items[0].label, STRINGS.zh['profile.all']);
  assert.equal(switcherModel(rows, ALL, 'en').items[0].label, STRINGS.en['profile.all']);
});
