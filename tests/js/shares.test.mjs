// Share-with-a-coach and delete-my-data (core/shares.js, views/share_dialog.js, views/delete_data.js), the coach
// read-only state, and the profile menu actions. Fake DOM, no jsdom.
import test from 'node:test';
import assert from 'node:assert/strict';
import { installEnv, removeEnv, FakeEl, tick, everything } from './fake_dom.mjs';
import {
  validEmail, normShares, shareErrorKey, shareOutcomeKey, deleteModel, deleteErrorKey, deleteOutcome, deleteOutcomeKey,
  DELETE_TIMEOUT_MS,
} from '../../static/kestrel/core/shares.js';
import { mountShareDialog } from '../../static/kestrel/views/share_dialog.js';
import { mountDeleteData } from '../../static/kestrel/views/delete_data.js';
import { normProfiles, switcherModel } from '../../static/kestrel/core/profiles.js';
import { readOnly } from '../../static/kestrel/views/library_model.js';
import { createTopbar } from '../../static/kestrel/shell/topbar.js';
import { ApiError } from '../../static/kestrel/core/api.js';
import { STRINGS, t } from '../../static/kestrel/core/i18n.js';
import { groupJobs } from '../../static/kestrel/views/pipeline.js';
import { isAdmin, canEditLabels, profileReadOnly, canControlJob, playerControls } from '../../static/kestrel/core/access.js';

const byClass = (root, cls) => everything(root).filter((e) => e.classList.contains(cls));
const refusal = (status, reason) => {
  const e = new ApiError('http', status, { zh: 'x', en: 'x' });
  e.body = { reason };
  return e;
};
const buttonText = (root, text) => everything(root).find((e) => e.tagName === 'BUTTON' && e.textContent === text);

// --------------------------------------------------------------------------------------------- pure models

test('validEmail: loose client check', () => {
  for (const ok of ['a@b.co', ' coach@example.com ']) assert.equal(validEmail(ok), true, ok);
  for (const bad of ['', 'abc', 'a@b', '@b.co', 'a b@c.de', null, undefined, 5]) assert.equal(validEmail(bad), false, String(bad));
});

test('normShares keeps only rows with an account id and an email', () => {
  const rows = normShares({ shares: [{ account_id: 'acc_1', email: 'a@b.co' }, { email: 'x@y.zz' }, null, { account_id: 'acc_2', email: '' }] });
  assert.deepEqual(rows, [{ accountId: 'acc_1', email: 'a@b.co' }]);
  assert.deepEqual(normShares(null), []);
});

test('shareErrorKey and shareOutcomeKey', () => {
  assert.equal(shareErrorKey(refusal(400, 'self')), 'self');
  assert.equal(shareErrorKey(refusal(429, 'rate')), 'rate');
  assert.equal(shareErrorKey(refusal(429, 'share_limit')), 'daily');
  assert.equal(shareErrorKey(refusal(409, 'limit')), 'limit');
  assert.equal(shareErrorKey(refusal(400, undefined)), 'email');
  assert.equal(shareErrorKey(refusal(500, undefined)), 'generic');
  assert.equal(shareErrorKey(null), 'generic');
  assert.equal(shareOutcomeKey({ emailed: true }), 'share.sent');
  assert.equal(shareOutcomeKey({ emailed: false }), 'share.sent_no_email');
  assert.equal(shareOutcomeKey({ already: true, emailed: false }), 'share.already');
  assert.equal(shareOutcomeKey(null), 'share.sent_no_email');
});

test('deleteModel: the button needs the exact name', () => {
  const preview = { name: 'Tom Smith', confirm: 'Tom Smith', matches: 3, files: 12, size_mb: 4.5 };
  assert.equal(deleteModel(preview, 'Tom Smith').canDelete, true);
  for (const typed of ['', 'tom smith', 'Tom Smith ', 'Tom', undefined]) assert.equal(deleteModel(preview, typed).canDelete, false, String(typed));
  assert.deepEqual([deleteModel(preview, '').matches, deleteModel(preview, '').files, deleteModel(preview, '').sizeMb], [3, 12, 4.5]);
  assert.equal(deleteModel(null, 'x').canDelete, false);                          // not loaded yet
  assert.equal(deleteModel({ name: '', confirm: 'p_1', matches: 0 }, 'p_1').canDelete, true);   // no name: the id
  assert.equal(deleteModel({ name: '', matches: 0 }, '').canDelete, false);
  assert.equal(deleteErrorKey(refusal(400, 'confirm')), 'confirm');
  assert.equal(deleteErrorKey(refusal(409, 'jobs')), 'jobs');
  assert.equal(deleteErrorKey(refusal(500, undefined)), 'generic');
});

test('every share and delete_data string exists in both languages', () => {
  const keys = Object.keys(STRINGS.en).filter((k) => k.startsWith('share.') || k.startsWith('delete_data.'));
  assert.ok(keys.length > 30);
  for (const k of keys) assert.ok(STRINGS.zh[k], k);
});

// ------------------------------------------------------------------------- the switcher and the read-only state

test('the switcher offers share and delete only for a selected profile the account owns or guards', () => {
  const rows = normProfiles({ profiles: [
    { id: 'a1', name: 'Me', relation: 'owner' }, { id: 'a2', name: 'Kid', relation: 'guardian' },
    { id: 'a3', name: 'Shared', relation: 'coach' }] });
  assert.deepEqual(switcherModel(rows, '', 'en').actions, []);                 // "All matches": nothing to act on
  assert.deepEqual(switcherModel(rows, 'a3', 'en').actions, []);               // a coach's view is read-only
  assert.deepEqual(switcherModel(rows, 'a2', 'en').actions.map((a) => [a.key, a.id, a.name]),
    [['share', 'a2', 'Kid'], ['delete', 'a2', 'Kid']]);
  assert.equal(switcherModel(rows, 'a3', 'en').items.find((i) => i.id === 'a3').tag, t('profile.kind.shared', 'en'));
});

test('readOnly: only a video shared with access "read"', () => {
  assert.equal(readOnly({ video: { access: 'read' } }), true);
  assert.equal(readOnly({ video: { access: 'write' } }), false);
  assert.equal(readOnly({ video: null }), false);
  assert.equal(readOnly({}), false);
  assert.equal(readOnly(null), false);
});

test('top bar: the profile menu has Share and Delete my data for the selected profile and calls the handlers', () => {
  installEnv();
  try {
    const calls = [];
    const bar = createTopbar({
      onScope() {}, onPalette() {}, onToggleTheme() {}, onNotifications() {},
      onProfile() {}, onAddChild() {}, onShare: (id) => calls.push(['share', id]), onDeleteData: (id) => calls.push(['delete', id]),
    });
    const profiles = normProfiles({ profiles: [{ id: 'a1', name: 'Tom', relation: 'owner' }, { id: 'a3', name: 'Sh', relation: 'coach' }] });
    const base = { lang: 'en', theme: 'night', scope: {}, athletes: { athletes: [], squads: [] }, running: 0, profiles };
    const open = () => byClass(bar.el, 'profile')[0].click();
    const actionLabels = () => everything(bar.el).filter((e) => e.classList.contains('tb-action')).map((e) => e.textContent);
    bar.update({ ...base, profile: 'a1' });
    open();
    assert.deepEqual(actionLabels(), [t('profile.add_child', 'en'), t('share.menu', 'en'), t('delete_data.menu', 'en')]);
    everything(bar.el).find((e) => e.classList.contains('tb-action') && e.textContent === t('share.menu', 'en')).click();
    open();
    everything(bar.el).find((e) => e.classList.contains('tb-action') && e.textContent === t('delete_data.menu', 'en')).click();
    assert.deepEqual(calls, [['share', 'a1'], ['delete', 'a1']]);
    bar.update({ ...base, profile: 'a3' });                        // a coach's profile selected: no such rows
    open();
    assert.deepEqual(actionLabels(), [t('profile.add_child', 'en')]);
  } finally { removeEnv(); }
});

// ----------------------------------------------------------------------------------------------- share dialog

function setup() { installEnv(); return new FakeEl('div'); }

test('share dialog: lists the coaches, shares an email, shows the outcome and refreshes the list', async () => {
  const root = setup();
  try {
    const shares = [{ account_id: 'acc_1', email: 'old@coach.test' }];
    const posts = [];
    const api = {
      profileShares: async () => ({ shares: shares.slice() }),
      shareProfile: async (id, email) => {
        posts.push([id, email]);
        shares.push({ account_id: 'acc_2', email });
        return { ok: true, emailed: true, already: false };
      },
      revokeShare: async () => ({ ok: true }),
    };
    mountShareDialog(root, { lang: 'en', api, profile: { id: 'p1', name: 'Tom' } });
    await tick();
    assert.ok(everything(root).some((e) => e.textContent === 'old@coach.test'));
    assert.ok(everything(root).some((e) => e.textContent === t('share.title', 'en', { name: 'Tom' })));
    const email = byClass(root, 'auth-input')[0];
    email.value = 'not an email';
    email.dispatch('input');
    byClass(root, 'auth-form')[0].dispatch('submit');
    await tick();
    assert.deepEqual(posts, []);                                           // caught before any request
    assert.ok(byClass(root, 'auth-msg').some((m) => m.textContent === t('share.err.email', 'en')));
    const field = byClass(root, 'auth-input')[0];
    field.value = ' new@coach.test ';
    field.dispatch('input');
    byClass(root, 'auth-form')[0].dispatch('submit');
    await tick(5);
    assert.deepEqual(posts, [['p1', 'new@coach.test']]);
    assert.ok(byClass(root, 'auth-msg').some((m) => m.textContent === t('share.sent', 'en')));
    assert.ok(everything(root).some((e) => e.textContent === 'new@coach.test'));      // the list reloaded
  } finally { removeEnv(); }
});

test('share dialog: a server refusal shows its own message; revoke calls the api and reloads', async () => {
  const root = setup();
  try {
    let shares = [{ account_id: 'acc_1', email: 'c@coach.test' }];
    const revoked = [];
    const api = {
      profileShares: async () => ({ shares: shares.slice() }),
      shareProfile: async () => { throw refusal(429, 'share_limit'); },
      revokeShare: async (id, accountId) => { revoked.push([id, accountId]); shares = []; return { ok: true }; },
    };
    mountShareDialog(root, { lang: 'en', api, profile: { id: 'p1', name: 'Tom' } });
    await tick();
    const field = byClass(root, 'auth-input')[0];
    field.value = 'x@coach.test';
    field.dispatch('input');
    byClass(root, 'auth-form')[0].dispatch('submit');
    await tick(5);
    assert.ok(byClass(root, 'auth-msg').some((m) => m.textContent === t('share.err.daily', 'en')));
    buttonText(root, t('share.revoke', 'en')).click();
    await tick(5);
    assert.deepEqual(revoked, [['p1', 'acc_1']]);
    assert.ok(everything(root).some((e) => e.textContent === t('share.none', 'en')));
  } finally { removeEnv(); }
});

// ---------------------------------------------------------------------------------------- delete-my-data dialog

test('delete dialog: the button is off until the exact name is typed, then deletes once', async () => {
  const root = setup();
  try {
    const calls = [];
    const done = [];
    const api = {
      profileDeletePreview: async () => ({ name: 'Tom Smith', confirm: 'Tom Smith', matches: 2, files: 9, size_mb: 1.5 }),
      deleteProfile: async (id, confirm) => { calls.push([id, confirm]); return { ok: true, complete: true }; },
    };
    mountDeleteData(root, { lang: 'en', api, profile: { id: 'p1', name: 'Tom Smith' }, onDeleted: (r) => done.push(r) });
    await tick();
    assert.ok(byClass(root, 'card-sub').some((e) => e.textContent === t('delete_data.lead', 'en', { matches: 2, files: 9, size: 1.5 })));
    const del = buttonText(root, t('delete_data.confirm', 'en'));
    assert.equal(del.disabled, true);
    const field = byClass(root, 'auth-input')[0];
    field.value = 'tom smith';
    field.dispatch('input');
    assert.equal(buttonText(root, t('delete_data.confirm', 'en')).disabled, true);
    byClass(root, 'auth-form')[0].dispatch('submit');
    await tick();
    assert.deepEqual(calls, []);                                            // a wrong name never posts
    field.value = 'Tom Smith';
    field.dispatch('input');
    assert.equal(buttonText(root, t('delete_data.confirm', 'en')).disabled, false);
    byClass(root, 'auth-form')[0].dispatch('submit');
    await tick(5);
    assert.deepEqual(calls, [['p1', 'Tom Smith']]);
    assert.deepEqual(done, ['done']);
  } finally { removeEnv(); }
});

test('delete dialog: a running job (409) shows its message and stays', async () => {
  const root = setup();
  try {
    const api = {
      profileDeletePreview: async () => ({ name: 'Tom', confirm: 'Tom', matches: 1, files: 3, size_mb: 0.1 }),
      deleteProfile: async () => { throw refusal(409, 'jobs'); },
    };
    const done = [];
    mountDeleteData(root, { lang: 'zh', api, profile: { id: 'p1', name: 'Tom' }, onDeleted: () => done.push(1) });
    await tick();
    const field = byClass(root, 'auth-input')[0];
    field.value = 'Tom';
    field.dispatch('input');
    byClass(root, 'auth-form')[0].dispatch('submit');
    await tick(5);
    assert.deepEqual(done, []);
    assert.ok(byClass(root, 'auth-msg').some((m) => m.textContent === t('delete_data.err.jobs', 'zh')));
  } finally { removeEnv(); }
});

test('delete dialog: a failed preview says so and offers no delete', async () => {
  const root = setup();
  try {
    const api = { profileDeletePreview: async () => { throw refusal(500, undefined); }, deleteProfile: async () => ({}) };
    mountDeleteData(root, { lang: 'en', api, profile: { id: 'p1', name: 'Tom' } });
    await tick();
    assert.ok(byClass(root, 'card-sub').some((e) => e.textContent === t('delete_data.err.load', 'en')));
    assert.equal(buttonText(root, t('delete_data.confirm', 'en')).disabled, true);
  } finally { removeEnv(); }
});

// --------------------------------------------------------------- review fixes: outcomes, references, access gating

test('deleteOutcome: done, incomplete, and a lost answer (timeout or 404) is pending, not an error', () => {
  assert.equal(deleteOutcome({ ok: true, complete: true }, null), 'done');
  assert.equal(deleteOutcome({ ok: true, complete: false }, null), 'incomplete');
  const timeout = new ApiError('timeout', 0, { zh: 'x', en: 'x' });
  assert.equal(deleteOutcome(null, timeout), 'pending');
  assert.equal(deleteOutcome(null, refusal(404, undefined)), 'pending');
  assert.equal(deleteOutcome(null, refusal(409, 'jobs')), 'error');
  assert.equal(deleteOutcome(null, refusal(500, undefined)), 'error');
  assert.equal(deleteOutcomeKey('done'), 'delete_data.done');
  assert.equal(deleteOutcomeKey('incomplete'), 'delete_data.incomplete');
  assert.equal(deleteOutcomeKey('pending'), 'delete_data.pending');
  assert.equal(deleteOutcomeKey('error'), '');
  assert.ok(DELETE_TIMEOUT_MS >= 5 * 60 * 1000);
});

test('deleteModel: references and blocked matches; a blocked profile cannot be deleted', () => {
  const m = deleteModel({ name: 'Tom', confirm: 'Tom', matches: 1, files: 1, size_mb: 1, references: 3, blocked: 0 }, 'Tom');
  assert.equal(m.references, 3);
  assert.equal(m.canDelete, true);
  const blocked = deleteModel({ name: 'Tom', confirm: 'Tom', matches: 1, references: 0, blocked: 1 }, 'Tom');
  assert.equal(blocked.canDelete, false);
  assert.equal(deleteErrorKey(refusal(409, 'unsafe')), 'unsafe');
});

test('delete dialog: sends a long timeout, reports an incomplete delete and a lost answer to the shell', async () => {
  const root = setup();
  try {
    const seen = [];
    const done = [];
    let mode = 'incomplete';
    const api = {
      profileDeletePreview: async () => ({ name: 'Tom', confirm: 'Tom', matches: 1, files: 2, size_mb: 1, references: 2 }),
      deleteProfile: async (id, confirm, opts) => {
        seen.push(opts);
        if (mode === 'lost') throw new ApiError('timeout', 0, { zh: 'x', en: 'x' });
        return { ok: true, complete: false };
      },
    };
    mountDeleteData(root, { lang: 'en', api, profile: { id: 'p1', name: 'Tom' }, onDeleted: (o) => done.push(o) });
    await tick();
    // other records name this athlete: a warning says they stay with the side cleared
    assert.ok(everything(root).some((e) => e.textContent === t('delete_data.references', 'en', { n: 2 })));
    const field = byClass(root, 'auth-input')[0];
    field.value = 'Tom';
    field.dispatch('input');
    byClass(root, 'auth-form')[0].dispatch('submit');
    await tick(5);
    assert.deepEqual(done, ['incomplete']);
    assert.equal(seen[0].timeout, DELETE_TIMEOUT_MS);
  } finally { removeEnv(); }
  const root2 = setup();
  try {
    const done = [];
    const api = {
      profileDeletePreview: async () => ({ name: 'Tom', confirm: 'Tom', matches: 0 }),
      deleteProfile: async () => { throw new ApiError('timeout', 0, { zh: 'x', en: 'x' }); },
    };
    mountDeleteData(root2, { lang: 'en', api, profile: { id: 'p1', name: 'Tom' }, onDeleted: (o) => done.push(o) });
    await tick();
    const field = byClass(root2, 'auth-input')[0];
    field.value = 'Tom';
    field.dispatch('input');
    byClass(root2, 'auth-form')[0].dispatch('submit');
    await tick(5);
    assert.deepEqual(done, ['pending']);                   // the shell reloads the profiles and says so
  } finally { removeEnv(); }
});

test('access helpers: admin-only labels, coach profiles, read-only jobs, player controls', () => {
  assert.equal(isAdmin({ is_admin: true }), true);
  assert.equal(isAdmin({ is_admin: false }), false);
  assert.equal(isAdmin(null), true);                       // no account known (legacy screens): nothing hidden
  assert.equal(canEditLabels({ is_admin: true }, { access: 'write' }), true);
  assert.equal(canEditLabels({ is_admin: true }, { access: 'read' }), false);
  assert.equal(canEditLabels({ is_admin: false }, { access: 'write' }), false);
  const profiles = [{ id: 'a1', relation: 'owner' }, { id: 'a2', relation: 'coach' }];
  assert.equal(profileReadOnly(profiles, 'a2'), true);
  assert.equal(profileReadOnly(profiles, 'a1'), false);
  assert.equal(profileReadOnly(null, 'a1'), false);
  assert.equal(canControlJob({ access: 'read' }), false);
  assert.equal(canControlJob({ access: 'write' }), true);
  assert.equal(canControlJob({}), true);
  assert.equal(canControlJob(null), true);
  assert.deepEqual(playerControls({ is_admin: false }, profiles, 'a1'), { add: false, remove: false, edit: true });
  assert.deepEqual(playerControls({ is_admin: true }, profiles, 'a2'), { add: true, remove: false, edit: false });
  assert.deepEqual(playerControls(null, profiles, 'a1'), { add: true, remove: true, edit: true });
});

test('pipeline job rows carry the server access and a read-only job gets no buttons', () => {
  const g = groupJobs([
    { id: 'm1', video: 'm1.mp4', kind: 'match', status: 'running', progress: 10, access: 'read' },
    { id: 'm2', video: 'm2.mp4', kind: 'match', status: 'pending', progress: 0, access: 'write' },
    { id: 'm3', video: 'm3.mp4', kind: 'match', status: 'running', progress: 5 },
  ]);
  const byId = Object.fromEntries(g.active.map((r) => [r.id, r]));
  assert.equal(byId.m1.access, 'read');
  assert.equal(canControlJob(byId.m1), false);
  assert.equal(canControlJob(byId.m2), true);
  assert.equal(canControlJob(byId.m3), true);                     // an older server with no access field
});
