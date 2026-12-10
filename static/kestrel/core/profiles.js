// The profile switcher's model (pilot accounts, spec 2026-12-03 sections 3, 7 and 10), pure and tested.
// A profile is an athlete the signed-in account manages: its own ("me"), a child it is the guardian of, or (from
// PR 3) one shared with it by a guardian. The selection is remembered in prefs and drives /api/videos?profile=.

import { t } from './i18n.js';

/** The "all matches" choice: no profile filter. */
export const ALL = '';

const str = (v) => (typeof v === 'string' ? v : '');

/** Pure: the GET /api/profiles body (or its array) -> clean rows, dropping anything without an id. */
export function normProfiles(data) {
  const list = Array.isArray(data) ? data : data && Array.isArray(data.profiles) ? data.profiles : [];
  const out = [];
  const seen = new Set();
  for (const p of list) {
    if (!p || typeof p !== 'object' || !str(p.id) || seen.has(p.id)) continue;
    seen.add(p.id);
    const relation = ['owner', 'guardian', 'coach'].includes(p.relation) ? p.relation : 'owner';
    out.push({
      id: p.id,
      name: str(p.name),
      relation,
      kind: relation === 'guardian' ? 'child' : relation === 'coach' ? 'shared' : 'me',
      birthYear: Number.isInteger(p.birth_year) ? p.birth_year : null,
    });
  }
  return out;
}

/** Pure: the saved selection if that profile still exists, else ALL (a deleted or unshared profile falls back). */
export function resolveSelected(profiles, saved) {
  return profiles.some((p) => p.id === saved) ? saved : ALL;
}

/** Pure: can this account upload to the profile (a coach's shared profile is read-only)? */
export function canWrite(profile) {
  return !!profile && profile.relation !== 'coach';
}

/**
 * Pure: the profile an upload goes to: the selected one when it is writable; with "all" selected, the only writable
 * profile when there is exactly one; otherwise ALL (no profile: the match is the uploader's alone).
 */
export function uploadProfile(profiles, selected) {
  const chosen = profiles.find((p) => p.id === selected);
  if (chosen) return canWrite(chosen) ? chosen.id : ALL;
  const writable = profiles.filter(canWrite);
  return writable.length === 1 ? writable[0].id : ALL;
}

/** Pure: does the account need the first-run "create your profile" panel (it has no profile at all)? */
export function needsFirstProfile(profiles) {
  return Array.isArray(profiles) && profiles.length === 0;
}

/**
 * Pure: the switcher menu. {current: label of the selection, items: [{id, label, tag, checked}], canAddChild}.
 * "All matches" comes first. The tag ("me" / "child" / "shared with me") is shown for children and shared
 * profiles, and for "me" only when the account has a single such profile (the owner's five legacy athletes are not
 * all "me"). `canAddChild` is always true: any signed-in adult can be a guardian.
 */
export function switcherModel(profiles, selected, lang) {
  const list = Array.isArray(profiles) ? profiles : [];
  const sel = resolveSelected(list, selected);
  const mine = list.filter((p) => p.kind === 'me').length;
  const items = [{ id: ALL, label: t('profile.all', lang), tag: '', checked: sel === ALL }].concat(list.map((p) => ({
    id: p.id,
    label: p.name || p.id,
    tag: p.kind === 'me' && mine !== 1 ? '' : t('profile.kind.' + p.kind, lang),
    checked: sel === p.id,
  })));
  const current = items.find((i) => i.checked) || items[0];
  // Actions on the selected profile: only one the account owns or guards (a coach's shared profile is read-only).
  const chosen = list.find((p) => p.id === sel);
  const actions = chosen && canWrite(chosen) ? [{ key: 'share', id: chosen.id, name: chosen.name || chosen.id },
    { key: 'delete', id: chosen.id, name: chosen.name || chosen.id }] : [];
  return { current: current.label, selected: sel, items, canAddChild: true, actions };
}

/** Pure: the query for GET /api/videos for a selection (`{}` for all). */
export function videosQuery(selected) {
  return selected ? { profile: selected } : {};
}
