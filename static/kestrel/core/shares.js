// Share-with-a-coach and delete-my-data view models (pilot accounts, spec 2026-12-03 sections 8 and 9), pure and
// tested. The server decides again: the age of consent does not matter here, but the exact-name gate and the
// coach limit do.

const str = (v) => (typeof v === 'string' ? v : '');

/** Pure: a loose client-side email check (the server validates). */
export function validEmail(value) {
  const s = str(value).trim();
  return s.length > 0 && s.length <= 254 && /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(s);
}

/** Pure: GET /api/profiles/<id>/shares -> [{accountId, email}], junk dropped. */
export function normShares(data) {
  const list = data && Array.isArray(data.shares) ? data.shares : [];
  return list
    .filter((s) => s && typeof s === 'object' && str(s.account_id) && str(s.email))
    .map((s) => ({ accountId: s.account_id, email: s.email }));
}

const SHARE_REASONS = { self: 'self', limit: 'limit', rate: 'rate', share_limit: 'daily' };

/** Pure: an ApiError from POST /api/profiles/<id>/shares -> the `share.err.*` suffix to show. */
export function shareErrorKey(err) {
  const body = err && err.body && typeof err.body === 'object' ? err.body : {};
  if (SHARE_REASONS[body.reason]) return SHARE_REASONS[body.reason];
  if (err && err.status === 400) return 'email';
  return 'generic';
}

/** Pure: the answer to a share -> the string key of the message to show. */
export function shareOutcomeKey(resp) {
  const r = resp && typeof resp === 'object' ? resp : {};
  if (r.already) return 'share.already';
  return r.emailed ? 'share.sent' : 'share.sent_no_email';
}

/**
 * Pure: the delete-my-data dialog's state from the preview (GET .../delete-preview) and what was typed.
 * `canDelete` only when the typed text equals the profile name exactly (the server checks the same gate).
 */
export function deleteModel(preview, typed) {
  const p = preview && typeof preview === 'object' ? preview : null;
  const name = p ? (str(p.confirm) || str(p.name)) : '';       // what must be typed (the server's gate)
  const matches = p && Number.isInteger(p.matches) ? p.matches : 0;
  const files = p && Number.isInteger(p.files) ? p.files : 0;
  const sizeMb = p && Number.isFinite(p.size_mb) ? p.size_mb : 0;
  const references = p && Number.isInteger(p.references) ? p.references : 0;     // other match records naming it
  const blocked = p && Number.isInteger(p.blocked) ? p.blocked : 0;               // matches the server cannot delete
  return { ready: !!p, name, matches, files, sizeMb, references, blocked,
    canDelete: !!p && name !== '' && typed === name && blocked === 0 };
}

/** Delete calls can take a while (a big library on a network drive): ten minutes, not the default 20 seconds. */
export const DELETE_TIMEOUT_MS = 10 * 60 * 1000;

/**
 * Pure: how a finished delete call ends. `err` is an ApiError or null, `result` the success body. A timeout or a
 * 404 means the delete may well be running or already done (the answer was lost, or the profile is gone), so it
 * is reported as 'pending' and the profile list is reloaded; a normal answer is 'done' (`complete` true) or
 * 'incomplete' (hidden from the account, files finish at the next restart); anything else is an error.
 */
export function deleteOutcome(result, err) {
  if (err) {
    if (err.kind === 'timeout' || err.status === 404) return 'pending';
    return 'error';
  }
  return result && result.complete === false ? 'incomplete' : 'done';
}

/** Pure: the string key for a delete outcome ('error' has none: the dialog shows its own error). */
export function deleteOutcomeKey(outcome) {
  return { done: 'delete_data.done', incomplete: 'delete_data.incomplete', pending: 'delete_data.pending' }[outcome] || '';
}

const DELETE_REASONS = { confirm: 'confirm', jobs: 'jobs', unsafe: 'unsafe' };
/** Pure: an ApiError from POST .../delete -> the `delete_data.err.*` suffix. */
export function deleteErrorKey(err) {
  const body = err && err.body && typeof err.body === 'object' ? err.body : {};
  return DELETE_REASONS[body.reason] || 'generic';
}
