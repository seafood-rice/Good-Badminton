// Who may change what in the UI (pilot accounts, spec 2026-12-03 sections 5 and 8), pure and tested. The server
// decides again on every request (policies.py); these helpers only hide controls that would be refused, so a coach or
// a non-admin account is not offered buttons that answer 403.
//
// A missing `account` (the legacy screens, the unit tests that mount a view alone) counts as the owner: nothing is
// hidden that the server would still allow.

/** The signed-in account is the administrator (the owner). Labels, models, squads and creating athletes are admin-only. */
export function isAdmin(account) {
  return account && typeof account === 'object' ? account.is_admin === true : true;
}

/** A video row from /api/videos shared read-only (a coach's): `access: 'read'`. */
export function videoReadOnly(video) {
  return !!video && typeof video === 'object' && video.access === 'read';
}

/** Rally-point and stroke labels: admin only (so retraining sees the owner's labels), and never on a read-only match. */
export function canEditLabels(account, video) {
  return isAdmin(account) && !videoReadOnly(video);
}

/** True when the account holds only a coach grant on this profile (the switcher's rows: {id, relation}). */
export function profileReadOnly(profiles, id) {
  const rows = Array.isArray(profiles) ? profiles : [];
  const row = rows.find((p) => p && p.id === id);
  return !!row && row.relation === 'coach';
}

/** Pure: cancel / pause / resume are shown unless the server says the job is read-only for the caller (`access: 'read'`
 *  on the /api/jobs row, set from the caller's access to the job's match). */
export function canControlJob(job) {
  return !(job && typeof job === 'object' && job.access === 'read');
}

/** Pure: which controls the Players page shows an account: {add, remove, edit} (`edit`: rename and squad of one athlete). */
export function playerControls(account, profiles, athleteId) {
  const admin = isAdmin(account);
  const coach = profileReadOnly(profiles, athleteId);
  return { add: admin, remove: admin && !coach, edit: !coach };
}
