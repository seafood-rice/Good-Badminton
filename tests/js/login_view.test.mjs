// Sign-in screen and terms panel (views/login.js) against the fake DOM and a fake api, plus the top bar's sign-out
// button. No jsdom: no new dependency.
import test from 'node:test';
import assert from 'node:assert/strict';
import { installEnv, removeEnv, FakeEl, tick, everything, buttonWithText } from './fake_dom.mjs';
import { validEmail, linkOutcome, outcomeKey, mountLogin, mountTerms } from '../../static/kestrel/views/login.js';
import { createTopbar } from '../../static/kestrel/shell/topbar.js';
import { ApiError } from '../../static/kestrel/core/api.js';
import { STRINGS, t } from '../../static/kestrel/core/i18n.js';

const byClass = (root, cls) => everything(root).filter((e) => e.classList.contains(cls));
const one = (root, cls) => {
  const found = byClass(root, cls);
  assert.equal(found.length, 1, cls);
  return found[0];
};

test('validEmail: loose client check', () => {
  for (const ok of ['a@b.co', ' tom@example.com ', 'a.b+c@sub.example.org']) assert.equal(validEmail(ok), true, ok);
  for (const bad of ['', 'abc', 'a@b', '@b.co', 'a b@c.de', 'a@@b.co', null, undefined, 5, 'x'.repeat(260) + '@b.co']) {
    assert.equal(validEmail(bad), false, String(bad));
  }
});

test('linkOutcome maps the response to a message key', () => {
  assert.equal(linkOutcome(null), 'sent');
  assert.equal(linkOutcome({ status: 429 }), 'too_many');
  assert.equal(linkOutcome({ status: 400 }), 'bad_email');
  assert.equal(linkOutcome({ status: 500 }), 'error');
  assert.equal(linkOutcome(new ApiError('network', 0, { zh: 'x', en: 'x' })), 'error');
  assert.equal(outcomeKey('sent'), 'auth.sent');
  assert.equal(outcomeKey('nonsense'), 'auth.error');
  for (const k of ['sent', 'too_many', 'bad_email', 'error']) {
    assert.ok(STRINGS.zh[outcomeKey(k)] && STRINGS.en[outcomeKey(k)], k);
  }
});

test('the neutral sent message does not say whether the email has an account', () => {
  assert.ok(/if that email has an account/i.test(STRINGS.en['auth.sent']));
  assert.ok(STRINGS.zh['auth.sent'].includes('如果该邮箱已有账户'));
});

function setup() {
  installEnv();
  return new FakeEl('div');
}

test('login: an invalid email is caught before any request', async () => {
  const root = setup();
  try {
    const calls = [];
    mountLogin(root, { lang: 'en', api: { requestLink: async (e) => { calls.push(e); return { ok: true }; } } });
    const input = one(root, 'auth-input');
    input.value = 'not-an-email';
    one(root, 'auth-form').dispatch('submit');
    await tick();
    assert.deepEqual(calls, []);
    assert.equal(one(root, 'auth-msg').textContent, t('auth.bad_email', 'en'));
  } finally { removeEnv(); }
});

test('login: a valid email posts once and shows the neutral message', async () => {
  const root = setup();
  try {
    const calls = [];
    mountLogin(root, { lang: 'en', api: { requestLink: async (e) => { calls.push(e); return { ok: true }; } } });
    one(root, 'auth-input').value = '  Tom@Example.com ';
    one(root, 'auth-form').dispatch('submit');
    await tick();
    assert.deepEqual(calls, ['Tom@Example.com']);
    assert.equal(one(root, 'auth-msg').textContent, t('auth.sent', 'en'));
    assert.ok(!one(root, 'auth-msg').classList.contains('bad'));
    assert.equal(one(root, 'primary').disabled, false);
  } finally { removeEnv(); }
});

test('login: rate limit and server errors show their own message', async () => {
  for (const [status, key] of [[429, 'auth.too_many'], [500, 'auth.error']]) {
    const root = setup();
    try {
      const err = new ApiError('http', status, { zh: 'x', en: 'x' });
      mountLogin(root, { lang: 'zh', api: { requestLink: async () => { throw err; } } });
      one(root, 'auth-input').value = 'a@b.co';
      one(root, 'auth-form').dispatch('submit');
      await tick();
      assert.equal(one(root, 'auth-msg').textContent, t(key, 'zh'));
      assert.ok(one(root, 'auth-msg').classList.contains('bad'));
    } finally { removeEnv(); }
  }
});

test('login: the language button switches and reports it', () => {
  const root = setup();
  try {
    const seen = [];
    mountLogin(root, { lang: 'zh', api: {}, onLang: (L) => seen.push(L) });
    assert.equal(one(root, 'auth-title').textContent, t('auth.title', 'zh'));
    one(root, 'auth-lang').click();
    assert.deepEqual(seen, ['en']);
    assert.equal(one(root, 'auth-title').textContent, t('auth.title', 'en'));
  } finally { removeEnv(); }
});

test('terms: Continue needs the age and terms box; accepting posts the server version', async () => {
  const root = setup();
  try {
    const posted = [];
    let accepted = 0;
    mountTerms(root, {
      lang: 'en', version: 'pilot-1', onAccepted: () => { accepted += 1; },
      api: { acceptTerms: async (v) => { posted.push(v); return { ok: true }; } },
    });
    const go = buttonWithText(root, t('terms.continue', 'en'));
    assert.equal(go.disabled, true);
    assert.ok(everything(root).some((e) => e.textContent === t('terms.accept', 'en')));
    go.click();
    await tick();
    assert.deepEqual(posted, []);
    const box = one(root, 'auth-check');
    box.checked = true;
    box.dispatch('change');
    assert.equal(go.disabled, false);
    go.click();
    await tick();
    assert.deepEqual(posted, ['pilot-1']);
    assert.equal(accepted, 1);
  } finally { removeEnv(); }
});

test('terms: a failed save shows an error and stays on the panel', async () => {
  const root = setup();
  try {
    let accepted = 0;
    mountTerms(root, {
      lang: 'en', version: 'pilot-1', onAccepted: () => { accepted += 1; },
      api: { acceptTerms: async () => { throw new ApiError('http', 500, { zh: 'x', en: 'x' }); } },
    });
    const box = one(root, 'auth-check');
    box.checked = true;
    box.dispatch('change');
    buttonWithText(root, t('terms.continue', 'en')).click();
    await tick();
    assert.equal(accepted, 0);
    assert.equal(one(root, 'auth-msg').textContent, t('terms.error', 'en'));
  } finally { removeEnv(); }
});

test('terms: sign out is offered', () => {
  const root = setup();
  try {
    let out = 0;
    mountTerms(root, { lang: 'en', api: {}, version: 'v', onSignOut: () => { out += 1; } });
    buttonWithText(root, t('auth.signout', 'en')).click();
    assert.equal(out, 1);
  } finally { removeEnv(); }
});

test('top bar: the sign-out button shows only when a handler is given', () => {
  installEnv();
  try {
    let out = 0;
    const withOut = createTopbar({ onScope() {}, onPalette() {}, onToggleTheme() {}, onNotifications() {}, onSignOut: () => { out += 1; } });
    withOut.update({ lang: 'en', theme: 'night', scope: {}, athletes: { athletes: [], squads: [] }, running: 0 });
    const btn = byClass(withOut.el, 'tb-signout');
    assert.equal(btn.length, 1);
    assert.equal(btn[0].getAttribute('aria-label'), t('auth.signout', 'en'));
    btn[0].click();
    assert.equal(out, 1);
    const without = createTopbar({ onScope() {}, onPalette() {}, onToggleTheme() {}, onNotifications() {} });
    without.update({ lang: 'en', theme: 'night', scope: {}, athletes: { athletes: [], squads: [] }, running: 0 });
    assert.equal(byClass(without.el, 'tb-signout').length, 0);
  } finally { removeEnv(); }
});

test('top bar: the profile switcher shows only with profiles and a handler, and its menu picks and adds a child', () => {
  installEnv();
  try {
    const picked = []; let added = 0;
    const base = { onScope() {}, onPalette() {}, onToggleTheme() {}, onNotifications() {} };
    const bar = createTopbar({ ...base, onProfile: (id) => picked.push(id), onAddChild: () => { added += 1; } });
    const state = { lang: 'en', theme: 'night', scope: {}, athletes: { athletes: [], squads: [] }, running: 0 };
    bar.update({ ...state });
    assert.equal(byClass(bar.el, 'profile').length, 0);                       // list not loaded yet
    bar.update({ ...state, profiles: [{ id: 'a1', name: 'Tom', relation: 'owner', kind: 'me' }, { id: 'a2', name: 'Kid', relation: 'guardian', kind: 'child' }], profile: 'a2' });
    const btn = byClass(bar.el, 'profile');
    assert.equal(btn.length, 1);
    assert.ok(btn[0].getAttribute('aria-label').includes('Kid'));
    btn[0].click();
    const items = everything(bar.el).filter((e) => e.tagName === 'BUTTON' && /^menuitem/.test(e.getAttribute('role') || ''));
    assert.ok(items.some((e) => e.classList.contains('tb-action')), 'add a child entry');
    const tom = items.find((e) => e.textContent.includes('Tom'));
    tom.click();
    assert.deepEqual(picked, ['a1']);
    btn[0].click();
    everything(bar.el).filter((e) => e.classList.contains('tb-action'))[0].click();
    assert.equal(added, 1);
    const plain = createTopbar(base);
    plain.update({ ...state, profiles: [{ id: 'a1', name: 'Tom', relation: 'owner', kind: 'me' }] });
    assert.equal(byClass(plain.el, 'profile').length, 0);
  } finally { removeEnv(); }
});
