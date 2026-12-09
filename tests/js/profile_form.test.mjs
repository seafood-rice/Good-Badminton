// Create-profile form (views/profile_form.js): the pure validation and the mounted form against the fake DOM.
import test from 'node:test';
import assert from 'node:assert/strict';
import { installEnv, removeEnv, FakeEl, tick, everything } from './fake_dom.mjs';
import {
  isMinorYear, parseYear, validateProfile, serverErrorKey, mountProfileForm, GUARDIAN_CONSENT_VERSION,
} from '../../static/kestrel/views/profile_form.js';
import { ApiError } from '../../static/kestrel/core/api.js';
import { STRINGS, t } from '../../static/kestrel/core/i18n.js';

const NOW = new Date('2026-12-08T00:00:00Z');
const byClass = (root, cls) => everything(root).filter((e) => e.classList.contains(cls));
const one = (root, cls) => { const f = byClass(root, cls); assert.equal(f.length, 1, cls); return f[0]; };
const refusal = (status, reason) => {
  const e = new ApiError('http', status, { zh: 'x', en: 'x' });
  e.body = { reason };
  return e;
};

test('isMinorYear: current year minus birth year <= 18', () => {
  assert.equal(isMinorYear(2008, NOW), true);       // 18: still a minor (conservative, year only)
  assert.equal(isMinorYear(2007, NOW), false);
  assert.equal(isMinorYear(null, NOW), false);
});

test('parseYear', () => {
  assert.equal(parseYear('1990'), 1990);
  assert.equal(parseYear(' 1990 '), 1990);
  assert.equal(parseYear(1990), 1990);
  for (const bad of ['', '19.5', 'abc', '90', '12345', null, undefined]) assert.equal(parseYear(bad), null, String(bad));
});

test('validateProfile: self adult is fine', () => {
  const r = validateProfile({ mode: 'self', name: ' Tom ', birthYear: '1990' }, NOW);
  assert.deepEqual(r, { ok: true, errors: {}, body: { for: 'self', name: 'Tom', birth_year: 1990 } });
});

test('validateProfile: self minor, bad name, bad year', () => {
  assert.equal(validateProfile({ mode: 'self', name: 'Kid', birthYear: '2015' }, NOW).errors.birthYear, 'minor');
  assert.equal(validateProfile({ mode: 'self', name: '', birthYear: '1990' }, NOW).errors.name, 'name');
  assert.equal(validateProfile({ mode: 'self', name: 'x'.repeat(61), birthYear: '1990' }, NOW).errors.name, 'name');
  assert.equal(validateProfile({ mode: 'self', name: 'A', birthYear: '1800' }, NOW).errors.birthYear, 'birth_year');
  assert.equal(validateProfile({ mode: 'self', name: 'A', birthYear: '2030' }, NOW).errors.birthYear, 'birth_year');
  assert.equal(validateProfile({ mode: 'self', name: 'A', birthYear: '' }, NOW).ok, false);
});

test('validateProfile: a child needs a minor birth year and the guardian consent', () => {
  assert.equal(validateProfile({ mode: 'child', name: 'K', birthYear: '1990', consent: true }, NOW).errors.birthYear, 'adult');
  assert.equal(validateProfile({ mode: 'child', name: 'K', birthYear: '2015', consent: false }, NOW).errors.consent, 'consent');
  const ok = validateProfile({ mode: 'child', name: 'K', birthYear: '2015', consent: true }, NOW);
  assert.deepEqual(ok.body, { for: 'child', name: 'K', birth_year: 2015, guardian_consent_version: GUARDIAN_CONSENT_VERSION });
});

test('serverErrorKey maps the server reason', () => {
  assert.equal(serverErrorKey(refusal(400, 'minor')), 'minor');
  assert.equal(serverErrorKey(refusal(400, 'guardian_consent')), 'consent');
  assert.equal(serverErrorKey(refusal(409, 'limit')), 'limit');
  assert.equal(serverErrorKey(refusal(400, 'nonsense')), 'generic');
  assert.equal(serverErrorKey(null), 'generic');
  for (const k of ['minor', 'adult', 'consent', 'duplicate', 'exists', 'limit', 'name', 'birth_year', 'generic']) {
    assert.ok(STRINGS.zh['profile.err.' + k] && STRINGS.en['profile.err.' + k], k);
  }
});

function setup() { installEnv(); return new FakeEl('div'); }
function fill(root, name, year) {
  const inputs = byClass(root, 'auth-input');
  inputs[0].value = name; inputs[0].dispatch('input');
  inputs[1].value = year; inputs[1].dispatch('input');
}

test('mounted form: an invalid form posts nothing and shows the error', async () => {
  const root = setup();
  try {
    const calls = [];
    mountProfileForm(root, { lang: 'en', mode: 'self', first: true, now: NOW, api: { createProfile: async (b) => { calls.push(b); return {}; } } });
    fill(root, 'Tom', '2015');
    one(root, 'auth-form').dispatch('submit');
    await tick();
    assert.deepEqual(calls, []);
    assert.ok(byClass(root, 'auth-msg').some((m) => m.textContent === t('profile.err.minor', 'en')));
  } finally { removeEnv(); }
});

test('mounted form: self creates once and reports the created profile', async () => {
  const root = setup();
  try {
    const calls = []; const created = [];
    mountProfileForm(root, { lang: 'en', mode: 'self', first: true, now: NOW,
      api: { createProfile: async (b) => { calls.push(b); return { id: 'a1' }; } }, onCreated: (p) => created.push(p) });
    fill(root, 'Tom', '1990');
    one(root, 'auth-form').dispatch('submit');
    await tick();
    assert.deepEqual(calls, [{ for: 'self', name: 'Tom', birth_year: 1990 }]);
    assert.deepEqual(created, [{ id: 'a1' }]);
  } finally { removeEnv(); }
});

test('mounted form: a server refusal shows its message and stays', async () => {
  const root = setup();
  try {
    mountProfileForm(root, { lang: 'en', mode: 'self', now: NOW, api: { createProfile: async () => { throw refusal(409, 'duplicate'); } } });
    fill(root, 'Tom', '1990');
    one(root, 'auth-form').dispatch('submit');
    await tick();
    assert.ok(byClass(root, 'auth-msg').some((m) => m.textContent === t('profile.err.duplicate', 'en')));
  } finally { removeEnv(); }
});

test('mounted form: child mode shows the consent box and cancel', () => {
  const root = setup();
  try {
    let cancelled = 0;
    mountProfileForm(root, { lang: 'en', mode: 'child', now: NOW, api: {}, onCancel: () => { cancelled += 1; } });
    assert.equal(byClass(root, 'auth-check').length, 1);
    const cancel = everything(root).find((e) => e.tagName === 'BUTTON' && e.textContent === t('profile.cancel', 'en'));
    cancel.click();
    assert.equal(cancelled, 1);
  } finally { removeEnv(); }
});
