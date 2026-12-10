// "Delete my data" dialog on a profile (pilot accounts, spec 2026-12-03 section 9): shows what would go (the preview
// counts), and enables the delete button only after the exact profile name is typed. The server checks the same
// gate. DOM text always goes through textContent.

import { t } from '../core/i18n.js';
import { el } from '../shell/dom.js';
import { deleteModel, deleteErrorKey, deleteOutcome, DELETE_TIMEOUT_MS } from '../core/shares.js';

/**
 * Mount the dialog. opts: {lang, api, profile: {id, name}, onDeleted(result), onClose()}. `api` needs
 * profileDeletePreview(id) and deleteProfile(id, confirm). Returns {destroy()}.
 */
export function mountDeleteData(root, opts) {
  const { api, profile } = opts;
  const lang = opts.lang === 'en' ? 'en' : 'zh';
  const state = { preview: null, loadFailed: false, typed: '', busy: false, error: '' };
  let alive = true;

  function paint() {
    if (!alive) return;
    const model = deleteModel(state.preview, state.typed);
    const name = model.name || profile.name || profile.id;
    const typed = el('input', {
      type: 'text', id: 'dd-name', class: 'auth-input', name: 'confirm', autocomplete: 'off', value: state.typed,
    });
    const del = el('button', { type: 'submit', class: 'shell-btn danger', text: t(state.busy ? 'delete_data.busy' : 'delete_data.confirm', lang) });
    del.disabled = !model.canDelete || state.busy;
    // Typing only toggles the button: the field itself is not rebuilt, so the cursor stays where it is.
    typed.addEventListener('input', () => { state.typed = typed.value; del.disabled = !deleteModel(state.preview, state.typed).canDelete || state.busy; });

    let lead;
    if (state.preview) {
      lead = model.matches
        ? t('delete_data.lead', lang, { matches: model.matches, files: model.files, size: model.sizeMb })
        : t('delete_data.lead_none', lang);
    } else {
      lead = t(state.loadFailed ? 'delete_data.err.load' : 'delete_data.loading', lang);
    }
    const form = el('form', { class: 'auth-form', novalidate: true },
      el('label', { class: 'k-label', for: 'dd-name', text: t('delete_data.confirm_label', lang, { name }) }), typed,
      el('p', { class: 'auth-msg bad', role: 'alert', text: state.error ? t('delete_data.err.' + state.error, lang) : '' }),
      el('div', { class: 'shell-actions' }, del,
        el('button', { type: 'button', class: 'shell-btn', text: t('delete_data.cancel', lang), onclick: () => close() })));
    form.addEventListener('submit', (e) => { e.preventDefault(); remove(); });
    root.replaceChildren(el('main', { class: 'auth-screen' }, el('section', { class: 'card auth-card' },
      el('div', { class: 'k-label', text: t('brand', lang) }),
      el('h1', { class: 'auth-title', text: t('delete_data.title', lang, { name }) }),
      el('p', { class: 'card-sub', text: lead }),
      // an athlete other match records point at (an opponent, another account's record): those records stay, with
      // that side cleared
      model.references ? el('p', { class: 'auth-msg bad', role: 'note', text: t('delete_data.references', lang, { n: model.references }) }) : null,
      model.blocked ? el('p', { class: 'auth-msg bad', role: 'alert', text: t('delete_data.err.unsafe', lang) }) : null,
      form)));
    if (!state.busy && !state.typed && state.preview) typed.focus();
  }

  async function load() {
    try {
      state.preview = await api.profileDeletePreview(profile.id);
      state.loadFailed = false;
    } catch (e) {
      state.loadFailed = true;
    }
    paint();
  }

  async function remove() {
    const model = deleteModel(state.preview, state.typed);
    if (state.busy || !model.canDelete) return;
    state.busy = true;
    state.error = '';
    paint();
    try {
      const result = await api.deleteProfile(profile.id, state.typed, { timeout: DELETE_TIMEOUT_MS });
      state.busy = false;
      if (typeof opts.onDeleted === 'function') opts.onDeleted(deleteOutcome(result, null), result);
      return;
    } catch (e) {
      state.busy = false;
      const outcome = deleteOutcome(null, e);
      if (outcome === 'pending') {         // the answer is unknown: the delete may be running or already done
        if (typeof opts.onDeleted === 'function') opts.onDeleted(outcome, null);
        return;
      }
      state.error = deleteErrorKey(e);
    }
    paint();
  }

  function close() {
    if (typeof opts.onClose === 'function') opts.onClose();
  }

  paint();
  load();
  return { destroy: () => { alive = false; root.replaceChildren(); } };
}
