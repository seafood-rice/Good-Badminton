// "Create your profile" (first run) and "Add a child" (pilot accounts, spec 2026-12-03 section 7).
// The form model is pure and tested; the server decides again (the age gate and the guardian consent). The market
// rule here is a client mirror of the server constant (auth/markets.py, a proposal): a minor is a person for whom
// current year - birth year <= 18. DOM text always goes through textContent.

import { t } from '../core/i18n.js';
import { el } from '../shell/dom.js';

export const GUARDIAN_AGE = 18;                        // mirror of markets.MARKETS['AU']['guardian_under'] (proposal)
export const GUARDIAN_CONSENT_VERSION = 'guardian-1';  // the guardian text shown below; a proposal like the terms text
export const MAX_NAME = 60;
export const MIN_BIRTH_YEAR = 1900;

/** Pure: minor when the current year minus the birth year is at most 18 (only the year is stored: conservative). */
export function isMinorYear(birthYear, now = new Date()) {
  return Number.isInteger(birthYear) && now.getFullYear() - birthYear <= GUARDIAN_AGE;
}

/** Pure: "1990" / 1990 -> 1990; anything else (blank, 19.5, "abc") -> null. */
export function parseYear(value) {
  const s = typeof value === 'number' ? String(value) : typeof value === 'string' ? value.trim() : '';
  return /^\d{4}$/.test(s) ? Number(s) : null;
}

/**
 * Pure: validate the form. values {mode: 'self' | 'child', name, birthYear, consent}. Returns {ok, errors, body}:
 * `errors` maps a field to a `profile.err.*` suffix ('name', 'birth_year', 'minor', 'adult', 'consent'); `body` is
 * what POST /api/profiles takes (null when not ok).
 */
export function validateProfile(values, now = new Date()) {
  const v = values || {};
  const mode = v.mode === 'child' ? 'child' : 'self';
  const errors = {};
  const name = typeof v.name === 'string' ? v.name.trim() : '';
  if (!name || name.length > MAX_NAME || /[\u0000-\u001f\u007f]/.test(name)) errors.name = 'name';
  const year = parseYear(v.birthYear);
  if (year === null || year < MIN_BIRTH_YEAR || year > now.getFullYear()) {
    errors.birthYear = 'birth_year';
  } else if (mode === 'self' && isMinorYear(year, now)) {
    errors.birthYear = 'minor';
  } else if (mode === 'child' && !isMinorYear(year, now)) {
    errors.birthYear = 'adult';
  }
  if (mode === 'child' && !errors.birthYear && v.consent !== true) errors.consent = 'consent';
  if (Object.keys(errors).length) return { ok: false, errors, body: null };
  const body = { for: mode, name, birth_year: year };
  if (mode === 'child') body.guardian_consent_version = GUARDIAN_CONSENT_VERSION;
  return { ok: true, errors: {}, body };
}

const SERVER_REASONS = {
  minor: 'minor', adult: 'adult', guardian_consent: 'consent', duplicate: 'duplicate', exists: 'exists',
  limit: 'limit', name: 'name', birth_year: 'birth_year',
};

/** Pure: an ApiError from POST /api/profiles -> the `profile.err.*` suffix to show (generic when unknown). */
export function serverErrorKey(err) {
  const reason = err && err.body && typeof err.body.reason === 'string' ? err.body.reason : '';
  return SERVER_REASONS[reason] || 'generic';
}

/**
 * Mount the form. opts: {lang, api, mode: 'self' | 'child' | 'choose', first?: boolean, onCreated(profile),
 * onCancel()?, onSignOut()?, now?}. `choose` lets the person pick "Me" or "My child" (first run); `child` is the
 * "Add a child" dialog. Returns {destroy()}.
 */
export function mountProfileForm(root, opts) {
  const { api } = opts;
  const lang = opts.lang === 'en' ? 'en' : 'zh';
  const now = opts.now || new Date();
  const state = { mode: opts.mode === 'child' ? 'child' : 'self', name: '', year: '', consent: false,
    errors: {}, serverError: '', busy: false };
  const chooser = opts.mode === 'choose';

  function paint() {
    const children = [];
    const title = opts.first ? t('profile.first.title', lang) : t('profile.child.title', lang);
    const lead = opts.first ? t('profile.first.lead', lang) : t('profile.child.lead', lang);
    children.push(el('div', { class: 'k-label', text: t('brand', lang) }),
      el('h1', { class: 'auth-title', text: title }),
      el('p', { class: 'card-sub', text: lead }));

    if (chooser) {
      const radio = (value, key) => {
        const input = el('input', { type: 'radio', name: 'pf-for', value, class: 'auth-check' });
        input.checked = state.mode === value;
        input.addEventListener('change', () => { state.mode = value; state.errors = {}; state.serverError = ''; paint(); });
        return el('label', { class: 'auth-accept' }, input, el('span', { text: t(key, lang) }));
      };
      children.push(el('div', { class: 'pf-for', role: 'radiogroup', 'aria-label': t('profile.for', lang) },
        radio('self', 'profile.for.self'), radio('child', 'profile.for.child')));
    }

    const nameInput = el('input', {
      type: 'text', id: 'pf-name', class: 'auth-input', name: 'name', autocomplete: 'off', maxlength: String(MAX_NAME),
      value: state.name,
    });
    nameInput.addEventListener('input', () => { state.name = nameInput.value; });
    const yearInput = el('input', {
      type: 'text', id: 'pf-year', class: 'auth-input', name: 'birth_year', inputmode: 'numeric', autocomplete: 'off',
      maxlength: '4', value: state.year,
    });
    yearInput.addEventListener('input', () => { state.year = yearInput.value; });
    const err = (field) => (state.errors[field] ? el('p', { class: 'auth-msg bad', role: 'alert', text: t('profile.err.' + state.errors[field], lang) }) : null);

    const form = el('form', { class: 'auth-form', novalidate: true },
      el('label', { class: 'k-label', for: 'pf-name', text: t('profile.name', lang) }), nameInput, err('name'),
      el('label', { class: 'k-label', for: 'pf-year', text: t('profile.birth_year', lang) }), yearInput, err('birthYear'));
    if (state.mode === 'child') {
      const box = el('input', { type: 'checkbox', id: 'pf-consent', class: 'auth-check' });
      box.checked = state.consent;
      box.addEventListener('change', () => { state.consent = box.checked; });
      form.appendChild(el('label', { class: 'auth-accept', for: 'pf-consent' }, box, el('span', { text: t('profile.consent', lang) })));
      const consentErr = err('consent');
      if (consentErr) form.appendChild(consentErr);
    }
    const submit = el('button', { type: 'submit', class: 'shell-btn primary', text: t(state.busy ? 'profile.creating' : 'profile.create', lang) });
    submit.disabled = state.busy;
    const actions = [submit];
    if (typeof opts.onCancel === 'function') {
      actions.push(el('button', { type: 'button', class: 'shell-btn', text: t('profile.cancel', lang), onclick: () => opts.onCancel() }));
    }
    if (typeof opts.onSignOut === 'function') {
      actions.push(el('button', { type: 'button', class: 'shell-btn auth-lang', text: t('auth.signout', lang), onclick: () => opts.onSignOut() }));
    }
    form.appendChild(el('p', { class: 'auth-msg bad', role: 'alert', text: state.serverError ? t('profile.err.' + state.serverError, lang) : '' }));
    form.appendChild(el('div', { class: 'shell-actions' }, ...actions));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (state.busy) return;
      const checked = validateProfile({ mode: state.mode, name: state.name, birthYear: state.year, consent: state.consent }, now);
      state.errors = checked.errors;
      state.serverError = '';
      if (!checked.ok) { paint(); return; }
      state.busy = true;
      paint();
      try {
        const created = await api.createProfile(checked.body);
        state.busy = false;
        if (typeof opts.onCreated === 'function') opts.onCreated(created);
        return;
      } catch (e2) {
        state.serverError = serverErrorKey(e2);
        state.busy = false;
      }
      paint();
    });
    children.push(form);
    root.replaceChildren(el('main', { class: 'auth-screen' }, el('section', { class: 'card auth-card' }, ...children)));
    if (!state.busy && !state.name) nameInput.focus();
  }

  paint();
  return { destroy: () => root.replaceChildren() };
}
