// Sign-in screen and the first-sign-in terms panel (pilot accounts, spec 2026-12-03 sections 6 and 7).
// main.js shows these instead of the shell when /api/auth/me answers 401 or needs_terms. DOM is built with the
// shell's el() helper; user-derived text goes through textContent only. Pure helpers are exported for tests.

import { t } from '../core/i18n.js';
import { el } from '../shell/dom.js';

const MAX_EMAIL = 254;

/** A loose client-side check (the server decides): one "@", something either side, a dot in the domain. */
export function validEmail(value) {
  const s = typeof value === 'string' ? value.trim() : '';
  return s.length > 0 && s.length <= MAX_EMAIL && /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(s);
}

/** Which message follows a link request: null error -> 'sent', else by status. */
export function linkOutcome(err) {
  if (!err) return 'sent';
  if (err.status === 429) return 'too_many';
  if (err.status === 400) return 'bad_email';
  return 'error';
}

const OUTCOME_KEY = { sent: 'auth.sent', too_many: 'auth.too_many', bad_email: 'auth.bad_email', error: 'auth.error' };

/** The message key for an outcome from `linkOutcome`. */
export function outcomeKey(outcome) {
  return OUTCOME_KEY[outcome] || OUTCOME_KEY.error;
}

function shell(children) {
  return el('main', { class: 'auth-screen' }, el('section', { class: 'card auth-card' }, ...children));
}

/**
 * Email form. opts: {lang, api, onLang(next)?}. Returns {destroy()}. The answer is always the neutral
 * "if that email has an account, a link is on its way" (the server never says whether it does).
 */
export function mountLogin(root, opts) {
  const { api } = opts;
  let lang = opts.lang === 'en' ? 'en' : 'zh';
  let busy = false;
  let outcome = null;
  let value = '';

  function paint() {
    const input = el('input', {
      type: 'email', id: 'auth-email', class: 'auth-input', name: 'email', autocomplete: 'email',
      inputmode: 'email', required: true, maxlength: String(MAX_EMAIL), value,
    });
    input.addEventListener('input', () => { value = input.value; });
    const submit = el('button', { type: 'submit', class: 'shell-btn primary', text: t(busy ? 'auth.sending' : 'auth.send', lang) });
    submit.disabled = busy;
    const msg = el('p', {
      class: 'auth-msg' + (outcome && outcome !== 'sent' ? ' bad' : ''), role: 'status', 'aria-live': 'polite',
      text: outcome ? t(outcomeKey(outcome), lang) : '',
    });
    const form = el('form', { class: 'auth-form', novalidate: true },
      el('label', { class: 'k-label', for: 'auth-email', text: t('auth.email', lang) }), input, submit, msg);
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (busy) return;
      value = input.value;
      if (!validEmail(value)) {
        outcome = 'bad_email';
        paint();
        return;
      }
      busy = true;
      outcome = null;
      paint();
      try {
        await api.requestLink(value.trim());
        outcome = linkOutcome(null);
      } catch (err) {
        outcome = linkOutcome(err);
      }
      busy = false;
      paint();
    });
    const toggle = el('button', {
      type: 'button', class: 'shell-btn auth-lang', text: lang === 'zh' ? 'English' : '中文',
      onclick: () => {
        lang = lang === 'zh' ? 'en' : 'zh';
        if (typeof opts.onLang === 'function') opts.onLang(lang);
        paint();
      },
    });
    root.replaceChildren(shell([
      el('div', { class: 'k-label', text: t('brand', lang) }),
      el('h1', { class: 'auth-title', text: t('auth.title', lang) }),
      el('p', { class: 'card-sub', text: t('auth.lead', lang) }),
      form, toggle,
    ]));
    if (!busy && !outcome) input.focus();
  }

  paint();
  return { destroy: () => root.replaceChildren() };
}

/**
 * Terms panel. opts: {lang, api, version, onAccepted(), onSignOut()}. Continue stays disabled until the box
 * ("I am 18 or older and accept the terms") is ticked; accepting posts the version the server named.
 */
export function mountTerms(root, opts) {
  const { api, version } = opts;
  const lang = opts.lang === 'en' ? 'en' : 'zh';
  let busy = false;
  let failed = false;
  let checked = false;

  function paint() {
    const box = el('input', { type: 'checkbox', id: 'terms-ok', class: 'auth-check' });
    box.checked = checked;
    const go = el('button', { type: 'button', class: 'shell-btn primary', text: t('terms.continue', lang) });
    go.disabled = busy || !checked;
    box.addEventListener('change', () => { checked = box.checked; go.disabled = busy || !checked; });
    go.addEventListener('click', async () => {
      if (busy || !checked) return;
      busy = true;
      failed = false;
      paint();
      try {
        await api.acceptTerms(version);
        busy = false;
        if (typeof opts.onAccepted === 'function') opts.onAccepted();
        return;
      } catch (err) {
        failed = true;
      }
      busy = false;
      paint();
    });
    const out = el('button', {
      type: 'button', class: 'shell-btn auth-lang', text: t('auth.signout', lang),
      onclick: () => { if (typeof opts.onSignOut === 'function') opts.onSignOut(); },
    });
    root.replaceChildren(shell([
      el('div', { class: 'k-label', text: t('brand', lang) }),
      el('h1', { class: 'auth-title', text: t('terms.title', lang) }),
      el('div', { class: 'auth-terms', tabindex: '0' },
        el('p', { text: t('terms.p1', lang) }), el('p', { text: t('terms.p2', lang) }), el('p', { text: t('terms.p3', lang) })),
      el('p', { class: 'card-sub', text: t('terms.version', lang, { version }) }),
      el('label', { class: 'auth-accept', for: 'terms-ok' }, box, el('span', { text: t('terms.accept', lang) })),
      el('p', { class: 'auth-msg bad', role: 'alert', text: failed ? t('terms.error', lang) : '' }),
      el('div', { class: 'shell-actions' }, go, out),
    ]));
  }

  paint();
  return { destroy: () => root.replaceChildren() };
}
