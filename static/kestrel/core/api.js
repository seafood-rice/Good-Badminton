// Fetch helpers with timeout, abort and bilingual error mapping, plus a URL builder per backend route.
// `fetch` is injectable (opts.fetch) so the module imports and tests cleanly under Node.

export const DEFAULT_TIMEOUT_MS = 15000;

// Every request carries this header: the server refuses unsafe methods without it (cross-site CSRF), and
// cross-origin pages cannot set it without CORS. Cookies (the sign-in session) travel on their own.
export const CLIENT_HEADER = 'X-Kestrel-Client';
export const CLIENT_HEADER_VALUE = '1';

let authHandler = null;
/** Called once for every 401 (the session ended or never existed). Pass null to clear. */
export function setAuthHandler(fn) {
  authHandler = typeof fn === 'function' ? fn : null;
}

const GENERIC = {
  network: { zh: '无法连接到服务', en: 'Cannot reach the server' },
  timeout: { zh: '请求超时', en: 'The request timed out' },
  aborted: { zh: '请求已取消', en: 'The request was cancelled' },
  parse: { zh: '服务返回的内容无法识别', en: 'The server sent an unexpected response' },
  400: { zh: '请求无效', en: 'Invalid request' },
  401: { zh: '请先登录', en: 'Please sign in' },
  403: { zh: '没有权限', en: 'Not allowed' },
  404: { zh: '未找到', en: 'Not found' },
  409: { zh: '已存在相同的项', en: 'That already exists' },
  5: { zh: '服务器出错', en: 'Server error' },
  http: { zh: '请求失败', en: 'The request failed' },
};

export class ApiError extends Error {
  /** kind: 'network' | 'timeout' | 'aborted' | 'parse' | 'http' | 'auth' (401); messages: {zh, en}. */
  constructor(kind, status, messages) {
    super(messages.en);
    this.name = 'ApiError';
    this.kind = kind;
    this.status = status;
    this.messages = messages;
  }
}

function httpMessages(status) {
  return GENERIC[status] || (status >= 500 ? GENERIC[5] : GENERIC.http);
}

// Server error bodies are static "<zh> / <en>" strings. Anything else (tracebacks, paths) is not shown.
function bilingualFromBody(body) {
  const msg = body && typeof body === 'object' ? body.error : null;
  if (typeof msg !== 'string' || msg.length > 200 || /[\n\r\\]/.test(msg)) return null;
  const m = /^(.+?) \/ (.+)$/.exec(msg);
  if (!m || !/[一-鿿]/.test(m[1])) return null;
  return { zh: m[1].trim(), en: m[2].trim() };
}

export function errorText(err, lang) {
  const key = lang === 'en' ? 'en' : 'zh';
  const messages = err && err.messages ? err.messages : GENERIC.http;
  return messages[key];
}

function resolveFetch(opts) {
  if (opts && typeof opts.fetch === 'function') return opts.fetch;
  if (typeof fetch === 'function') return (...args) => fetch(...args);
  throw new ApiError('network', 0, GENERIC.network);
}

async function request(method, url, body, opts = {}) {
  const fetchImpl = resolveFetch(opts);
  const timeout = opts.timeout === undefined ? DEFAULT_TIMEOUT_MS : opts.timeout;
  const ctl = new AbortController();
  let timedOut = false;
  const timer = timeout > 0 ? setTimeout(() => { timedOut = true; ctl.abort(); }, timeout) : null;
  const outer = opts.signal;
  const onOuterAbort = () => ctl.abort();
  if (outer) {
    if (outer.aborted) ctl.abort();
    else outer.addEventListener('abort', onOuterAbort, { once: true });
  }
  try {
    const init = { method, signal: ctl.signal, headers: { Accept: 'application/json', [CLIENT_HEADER]: CLIENT_HEADER_VALUE } };
    if (body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    let res;
    try {
      res = await fetchImpl(url, init);
    } catch (e) {
      if (timedOut) throw new ApiError('timeout', 0, GENERIC.timeout);
      if ((outer && outer.aborted) || (e && e.name === 'AbortError')) throw new ApiError('aborted', 0, GENERIC.aborted);
      throw new ApiError('network', 0, GENERIC.network);
    }
    if (!res.ok) {
      let errBody = null;
      try { errBody = await res.json(); } catch (e) { errBody = null; }
      const apiErr = new ApiError(res.status === 401 ? 'auth' : 'http', res.status,
        bilingualFromBody(errBody) || httpMessages(res.status));
      // The parsed error body (a plain object or null), for callers that read fields such as `reason` / `revision`.
      apiErr.body = errBody && typeof errBody === 'object' ? errBody : null;
      // opts.authHook === false: the caller handles the 401 itself (the sign-in check at start-up).
      if (apiErr.kind === 'auth' && authHandler && opts.authHook !== false) authHandler(apiErr);
      throw apiErr;
    }
    try {
      return await res.json();
    } catch (e) {
      if (timedOut) throw new ApiError('timeout', 0, GENERIC.timeout);
      throw new ApiError('parse', res.status, GENERIC.parse);
    }
  } finally {
    if (timer) clearTimeout(timer);
    if (outer) outer.removeEventListener('abort', onOuterAbort);
  }
}

/**
 * True when `url` (resolved against the page address) is not on the page's origin. Compares parsed origins, not
 * string prefixes ("https://host.evil.tld" does not start a match for "https://host"; "//evil/x" is cross-origin).
 * Without a page origin (Node), only an absolute or protocol-relative URL counts as cross-origin.
 */
export function isCrossOrigin(url, origin, base) {
  try {
    if (!origin) return /^([a-z][a-z0-9+.-]*:|\/\/)/i.test(url);
    return new URL(url, base || origin + '/').origin !== origin;
  } catch (e) {
    return true;
  }
}

/**
 * Make every same-origin unsafe `fetch` in the page (the legacy screens call fetch directly) carry the client
 * header. Safe methods and cross-origin URLs are left alone. Idempotent.
 */
export function installClientHeader(target = globalThis) {
  if (!target || typeof target.fetch !== 'function' || target.fetch.kestrelWrapped) return;
  const original = target.fetch.bind(target);
  const origin = target.location && target.location.origin ? target.location.origin : '';
  const wrapped = (input, init) => {
    const isReq = input && typeof input === 'object' && typeof input.url === 'string';
    const method = String((init && init.method) || (isReq && input.method) || 'GET').toUpperCase();
    const url = isReq ? input.url : String(input);
    const crossOrigin = isCrossOrigin(url, origin, target.location && target.location.href);
    if (method === 'GET' || method === 'HEAD' || method === 'OPTIONS' || crossOrigin) return original(input, init);
    const headers = new Headers((init && init.headers) || (isReq ? input.headers : undefined));
    headers.set(CLIENT_HEADER, CLIENT_HEADER_VALUE);
    return original(input, { ...(init || {}), headers });
  };
  wrapped.kestrelWrapped = true;
  target.fetch = wrapped;
}

export const getJSON = (url, opts) => request('GET', url, undefined, opts);
export const sendJSON = (method, url, body, opts) => request(method, url, body, opts);

const enc = encodeURIComponent;

function qs(params) {
  const pairs = Object.entries(params || {})
    .filter(([, v]) => v !== undefined && v !== null && v !== '')
    .map(([k, v]) => enc(k) + '=' + enc(v));
  return pairs.length ? '?' + pairs.join('&') : '';
}

/** URL builders for every route the UI uses (spec sections 4, 5.4, 5.5 plus the existing library routes). */
export const endpoints = {
  overview: (q) => '/api/insights/overview' + qs({ athlete: q && q.athlete, squad: q && q.squad, range: q && q.range }),
  videoInsights: (stem) => '/api/insights/video/' + enc(stem),
  landings: (stem) => '/api/insights/video/' + enc(stem) + '/landings',
  jobs: () => '/api/jobs',
  jobSlots: () => '/api/jobs/slots',
  cancelJob: (id) => '/api/jobs/' + enc(id) + '/cancel',
  pauseJob: (id) => '/api/jobs/' + enc(id) + '/pause',
  resumeJob: (id) => '/api/jobs/' + enc(id) + '/resume',
  athletes: () => '/api/athletes',
  athlete: (id) => '/api/athletes/' + enc(id),
  squads: () => '/api/squads',
  squad: (id) => '/api/squads/' + enc(id),
  match: (stem) => '/api/matches/' + enc(stem),
  videos: (q) => '/api/videos' + qs({ profile: q && q.profile }),
  profiles: () => '/api/profiles',
  matchProfile: (stem) => '/api/matches/' + enc(stem) + '/profile',
  profileShares: (id) => '/api/profiles/' + enc(id) + '/shares',
  profileShare: (id, accountId) => '/api/profiles/' + enc(id) + '/shares/' + enc(accountId),
  profileDeletePreview: (id) => '/api/profiles/' + enc(id) + '/delete-preview',
  profileDelete: (id) => '/api/profiles/' + enc(id) + '/delete',
  videoTags: (stem) => '/api/videos/' + enc(stem) + '/tags',
  tagRename: () => '/api/tags/rename',
  tag: (name) => '/api/tags/' + enc(name),
  deletePreview: (stem, scope = 'all') => '/api/delete-preview/' + enc(stem) + '?scope=' + enc(scope),
  deleteVideo: (stem) => '/api/delete/' + enc(stem),
  stats: () => '/api/stats',
  status: (jobId) => '/api/status/' + enc(jobId),
  rallyLabels: (stem) => '/api/rally-labels/' + enc(stem),
  strokeLabels: (stem) => '/api/stroke-labels/' + enc(stem),
  strokeModel: () => '/api/stroke-model',
  strokeModelRetrain: () => '/api/stroke-model/retrain',
  strokeModelRollback: () => '/api/stroke-model/rollback',
  rallyModel: () => '/api/rally-model',
  rallyModelRetrain: () => '/api/rally-model/retrain',
  rallyModelRollback: () => '/api/rally-model/rollback',
  authMe: () => '/api/auth/me',
  authLink: () => '/api/auth/link',
  authLogout: () => '/api/auth/logout',
  consents: () => '/api/consents',
  output: (stem, subpath) => '/api/output/' + enc(stem) + '/' + String(subpath).split('/').map(enc).join('/'),
};

// (stem, 'match', opts) | (stem, undefined, opts) | (stem, opts) | (stem): a missing scope means "all".
const scopeArgs = (scope, opts) => {
  if (typeof scope === 'string') return [scope, opts];
  if (scope === undefined || scope === null) return ['all', opts];
  return ['all', scope];
};

/** Ready-made calls. Every function accepts trailing `opts` ({timeout, signal, fetch}). */
export const api = {
  // Sign-in (spec 2026-12-03 section 6). me -> {account: {id, email, is_admin, plan, locale}, needs_terms, terms_version};
  // a 401 (kind 'auth') means nobody is signed in. requestLink always answers {ok: true} for a well-formed email
  // (a 429 means too many requests); acceptTerms posts the version the server sent.
  me: (opts) => getJSON(endpoints.authMe(), { ...opts, authHook: false }),
  requestLink: (email, opts) => sendJSON('POST', endpoints.authLink(), { email }, { ...opts, authHook: false }),
  logout: (opts) => sendJSON('POST', endpoints.authLogout(), undefined, { ...opts, authHook: false }),
  acceptTerms: (version, opts) => sendJSON('POST', endpoints.consents(), { kind: 'terms', version }, opts),
  overview: (q, opts) => getJSON(endpoints.overview(q), opts),
  videoInsights: (stem, opts) => getJSON(endpoints.videoInsights(stem), opts),
  // Estimated shot landings and depth bands (landing spec 2026-11-02 section 6).
  landings: (stem, opts) => getJSON(endpoints.landings(stem), opts),
  jobs: (opts) => getJSON(endpoints.jobs(), opts),
  // {max_jobs, running:[id], queued:[id]}. cancelJob drops a queued job only; a 409 means it already started.
  jobSlots: (opts) => getJSON(endpoints.jobSlots(), opts),
  cancelJob: (id, opts) => sendJSON('POST', endpoints.cancelJob(id), undefined, opts),
  // pauseJob freezes a running analysis and frees its slot; resumeJob continues it now or ahead of the queue
  // ({queued, position}). Both answer 409 when the job is not in the right state, with a bilingual error.
  pauseJob: (id, opts) => sendJSON('POST', endpoints.pauseJob(id), undefined, opts),
  resumeJob: (id, opts) => sendJSON('POST', endpoints.resumeJob(id), undefined, opts),
  athletes: (opts) => getJSON(endpoints.athletes(), opts),
  createAthlete: (data, opts) => sendJSON('POST', endpoints.athletes(), data, opts),
  updateAthlete: (id, data, opts) => sendJSON('PUT', endpoints.athlete(id), data, opts),
  deleteAthlete: (id, opts) => sendJSON('DELETE', endpoints.athlete(id), undefined, opts),
  createSquad: (data, opts) => sendJSON('POST', endpoints.squads(), data, opts),
  updateSquad: (id, data, opts) => sendJSON('PUT', endpoints.squad(id), data, opts),
  deleteSquad: (id, opts) => sendJSON('DELETE', endpoints.squad(id), undefined, opts),
  match: (stem, opts) => getJSON(endpoints.match(stem), opts),
  saveMatch: (stem, record, opts) => sendJSON('PUT', endpoints.match(stem), record, opts),
  // opts.profile (a profile id) filters the library to that profile's matches; a profile the account cannot see is a 404.
  // Rows carry display_name (what the file was called when uploaded), profile_id and access ('write' | 'read').
  videos: (opts) => getJSON(endpoints.videos(opts), opts),
  // Profiles (pilot accounts, spec 2026-12-03 section 7). profiles -> {profiles: [{id, name, relation, kind, birth_year,
  // guardian_managed}]}. createProfile takes {for: 'self' | 'child', name, birth_year, guardian_consent_version?} and
  // answers 201 with the row, or a 400/409 whose body.reason names the problem (minor, adult, guardian_consent,
  // duplicate, exists, limit). setMatchProfile assigns a match to a profile (null clears it).
  profiles: (opts) => getJSON(endpoints.profiles(), opts),
  createProfile: (body, opts) => sendJSON('POST', endpoints.profiles(), body, opts),
  setMatchProfile: (stem, profileId, opts) => sendJSON('PUT', endpoints.matchProfile(stem), { profile_id: profileId }, opts),
  // Share with my coach (spec section 8): shares -> {shares: [{account_id, email, granted_at}]}; shareProfile answers
  // {ok, account_id, email, created, already, emailed} (201, or 200 when already shared) or a 400/409 whose body.reason
  // is self | owner | limit; revokeShare is 200 or 404. Only the owner or a guardian of the profile may call these.
  profileShares: (id, opts) => getJSON(endpoints.profileShares(id), opts),
  shareProfile: (id, email, opts) => sendJSON('POST', endpoints.profileShares(id), { email }, opts),
  revokeShare: (id, accountId, opts) => sendJSON('DELETE', endpoints.profileShare(id, accountId), undefined, opts),
  // Delete my data (spec section 9): the preview is {name, confirm, matches, files, size_mb}; deleteProfile takes the
  // exact name and answers {ok, complete} (complete false: the rest is finished at the next start), a 400 with reason
  // 'confirm', or a 409 with reason 'jobs' (an analysis is queued or running).
  profileDeletePreview: (id, opts) => getJSON(endpoints.profileDeletePreview(id), opts),
  deleteProfile: (id, confirm, opts) => sendJSON('POST', endpoints.profileDelete(id), { confirm }, opts),
  // Library tools (the merged Matches page): whole-list tag replacement, tag rename / delete across videos, and the
  // "all" delete scope (source video + every output) with its preview. A 409 from deleteVideo means a job is running.
  setTags: (stem, tags, opts) => sendJSON('PUT', endpoints.videoTags(stem), { tags }, opts),
  renameTag: (from, to, opts) => sendJSON('POST', endpoints.tagRename(), { from, to }, opts),
  deleteTag: (name, opts) => sendJSON('DELETE', endpoints.tag(name), undefined, opts),
  // `scope` ("all" | "match" | "clips" ...) is optional: a call without one (or with opts in its place) means "all".
  deletePreview: (stem, scope, opts) => {
    const [sc, o] = scopeArgs(scope, opts);
    return getJSON(endpoints.deletePreview(stem, sc), o);
  },
  deleteVideo: (stem, scope, opts) => {
    const [sc, o] = scopeArgs(scope, opts);
    return sendJSON('POST', endpoints.deleteVideo(stem), { scope: sc }, o);
  },
  stats: (opts) => getJSON(endpoints.stats(), opts),
  // Doubles run files (spec 2026-10-20 section 2): a 404 means the file is absent (callers treat it as none).
  players: (stem, opts) => getJSON(endpoints.output(stem, 'players.json'), opts),
  hits: (stem, opts) => getJSON(endpoints.output(stem, 'hits.json'), opts),
  // Rally outcome labelling (spec 2026-10-27 section 7). rallyLabels -> {schema, revision, labels}; saveRallyLabels sends
  // {revision, labels} and answers {revision, outcomes_rebuilt, rebuild_skipped?}, a 409 meaning the revision is stale
  // (err.status === 409: reload the labels). rallyOutcomes is the built file (a 404 means none yet).
  rallyLabels: (stem, opts) => getJSON(endpoints.rallyLabels(stem), opts),
  saveRallyLabels: (stem, doc, opts) => sendJSON('PUT', endpoints.rallyLabels(stem), { revision: doc.revision, labels: doc.labels }, opts),
  rallyOutcomes: (stem, opts) => getJSON(endpoints.output(stem, 'rally_outcomes.json'), opts),
  // Stroke correction (spec 2026-10-28 section 5.3). getStrokeLabels -> {schema, revision, split, split_locked, labels};
  // putStrokeLabels sends {revision, split?, labels} and answers {revision, applied, apply_skipped?}; a 409 carries
  // body.reason 'stale' (reload), 'unreadable' or 'split_locked'.
  getStrokeLabels: (stem, opts) => getJSON(endpoints.strokeLabels(stem), opts),
  putStrokeLabels: (stem, body, opts) => sendJSON('PUT', endpoints.strokeLabels(stem), body, opts),
  // Stroke model card (spec 2026-10-28 section 6). strokeModel -> {live, counts, can_retrain, missing, history, job};
  // retrain answers {job_id, queued} or a 409 (body.reason 'busy' | 'not_enough_labels'); rollback a 409 busy / 404 none.
  strokeModel: (opts) => getJSON(endpoints.strokeModel(), opts),
  retrainStrokeModel: (opts) => sendJSON('POST', endpoints.strokeModelRetrain(), undefined, opts),
  rollbackStrokeModel: (opts) => sendJSON('POST', endpoints.strokeModelRollback(), undefined, opts),
  // Rally model card (rally-winner-learning spec 7.3). rallyModel -> {live: {segmenter, decoder}, counts, can_retrain,
  // missing, history, can_rollback, job}; retrain answers {job_id, queued} or a 409 (body.reason 'busy' |
  // 'not_enough_labels'); rollback a 409 busy / 404 none and queues the re-segment job.
  rallyModel: (opts) => getJSON(endpoints.rallyModel(), opts),
  retrainRallyModel: (opts) => sendJSON('POST', endpoints.rallyModelRetrain(), undefined, opts),
  rollbackRallyModel: (opts) => sendJSON('POST', endpoints.rallyModelRollback(), undefined, opts),
};
