// "Share with my coach" dialog on a profile (pilot accounts, spec 2026-12-03 section 8): an email field, the coaches
// the profile is shared with, and Revoke. The model is pure (core/shares.js); the server decides again. DOM text always
// goes through textContent.

import { t } from '../core/i18n.js';
import { el } from '../shell/dom.js';
import { validEmail, normShares, shareErrorKey, shareOutcomeKey } from '../core/shares.js';

/**
 * Mount the dialog. opts: {lang, api, profile: {id, name}, onClose()}. `api` needs profileShares(id),
 * shareProfile(id, email) and revokeShare(id, accountId). Returns {destroy()}.
 */
export function mountShareDialog(root, opts) {
  const { api, profile } = opts;
  const lang = opts.lang === 'en' ? 'en' : 'zh';
  const state = { shares: null, loadFailed: false, email: '', busy: false, revoking: '', message: null };
  let alive = true;

  function paint() {
    if (!alive) return;
    const name = profile.name || profile.id;
    const nameInput = el('input', {
      type: 'email', id: 'sh-email', class: 'auth-input', name: 'email', autocomplete: 'off', value: state.email,
    });
    nameInput.addEventListener('input', () => { state.email = nameInput.value; });
    const submit = el('button', { type: 'submit', class: 'shell-btn primary', text: t(state.busy ? 'share.sending' : 'share.send', lang) });
    submit.disabled = state.busy;
    const form = el('form', { class: 'auth-form', novalidate: true },
      el('label', { class: 'k-label', for: 'sh-email', text: t('share.email', lang) }), nameInput,
      el('p', {
        class: 'auth-msg' + (state.message && state.message.bad ? ' bad' : ''), role: 'status',
        text: state.message ? state.message.text : '',
      }),
      el('div', { class: 'shell-actions' }, submit,
        el('button', { type: 'button', class: 'shell-btn', text: t('share.close', lang), onclick: () => close() })));
    form.addEventListener('submit', (e) => { e.preventDefault(); share(); });

    const list = el('ul', { class: 'sh-list' });
    if (state.shares === null) {
      list.appendChild(el('li', { class: 'card-sub', text: t(state.loadFailed ? 'share.load_failed' : 'state.loading', lang) }));
    } else if (!state.shares.length) {
      list.appendChild(el('li', { class: 'card-sub', text: t('share.none', lang) }));
    } else {
      for (const s of state.shares) {
        const busy = state.revoking === s.accountId;
        const btn = el('button', {
          type: 'button', class: 'shell-btn', 'aria-label': t('share.revoke_aria', lang, { email: s.email }),
          text: t(busy ? 'share.revoking' : 'share.revoke', lang), onclick: () => revoke(s),
        });
        btn.disabled = !!state.revoking;
        list.appendChild(el('li', { class: 'sh-row' }, el('span', { class: 'sh-email', text: s.email }), btn));
      }
    }
    root.replaceChildren(el('main', { class: 'auth-screen' }, el('section', { class: 'card auth-card' },
      el('div', { class: 'k-label', text: t('brand', lang) }),
      el('h1', { class: 'auth-title', text: t('share.title', lang, { name }) }),
      el('p', { class: 'card-sub', text: t('share.lead', lang) }),
      form,
      el('h2', { class: 'k-label', text: t('share.list_title', lang) }),
      list)));
    if (!state.busy && !state.email && !state.message) nameInput.focus();
  }

  async function load() {
    try {
      state.shares = normShares(await api.profileShares(profile.id));
      state.loadFailed = false;
    } catch (e) {
      state.loadFailed = true;
    }
    paint();
  }

  async function share() {
    if (state.busy) return;
    if (!validEmail(state.email)) {
      state.message = { bad: true, text: t('share.err.email', lang) };
      paint();
      return;
    }
    state.busy = true;
    state.message = null;
    paint();
    try {
      const resp = await api.shareProfile(profile.id, state.email.trim());
      state.message = { bad: false, text: t(shareOutcomeKey(resp), lang) };
      state.email = '';
    } catch (e) {
      state.message = { bad: true, text: t('share.err.' + shareErrorKey(e), lang) };
    }
    state.busy = false;
    paint();
    if (!state.message.bad) await load();
  }

  async function revoke(share) {
    if (state.revoking) return;
    state.revoking = share.accountId;
    state.message = null;
    paint();
    try {
      await api.revokeShare(profile.id, share.accountId);
    } catch (e) {
      state.message = { bad: true, text: t('share.revoke_failed', lang) };
    }
    state.revoking = '';
    await load();
  }

  function close() {
    if (typeof opts.onClose === 'function') opts.onClose();
  }

  paint();
  load();
  return { destroy: () => { alive = false; root.replaceChildren(); } };
}
