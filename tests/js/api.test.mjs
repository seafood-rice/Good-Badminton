import test from 'node:test';
import assert from 'node:assert/strict';
import {
  getJSON, sendJSON, ApiError, errorText, endpoints, api, CLIENT_HEADER, setAuthHandler, installClientHeader, isCrossOrigin,
} from '../../static/kestrel/core/api.js';

const resp = (status, body, ok = status >= 200 && status < 300) => ({
  ok, status, json: async () => { if (body === undefined) throw new Error('no body'); return body; },
});

const abortable = () => (url, init) => new Promise((_, reject) => {
  init.signal.addEventListener('abort', () => { const e = new Error('aborted'); e.name = 'AbortError'; reject(e); });
});

test('getJSON returns parsed JSON', async () => {
  const fetchImpl = async (url) => { assert.equal(url, '/x'); return resp(200, { a: 1 }); };
  assert.deepEqual(await getJSON('/x', { fetch: fetchImpl }), { a: 1 });
});

test('HTTP error maps to a bilingual message; bilingual server bodies pass through', async () => {
  const bad = async () => resp(400, { error: '\u53c2\u6570\u65e0\u6548 / Invalid parameter' });
  await assert.rejects(getJSON('/x', { fetch: bad }), (e) => {
    assert.ok(e instanceof ApiError);
    assert.equal(e.kind, 'http');
    assert.equal(e.status, 400);
    assert.equal(errorText(e, 'zh'), '\u53c2\u6570\u65e0\u6548');
    assert.equal(errorText(e, 'en'), 'Invalid parameter');
    return true;
  });
  const leaky = async () => resp(500, { error: 'Traceback (most recent call last): C:\\secret' });
  await assert.rejects(getJSON('/x', { fetch: leaky }), (e) => {
    assert.ok(!errorText(e, 'en').includes('Traceback'));
    assert.ok(errorText(e, 'en').length > 0 && errorText(e, 'zh').length > 0);
    return true;
  });
  const nobody = async () => resp(404, undefined);
  await assert.rejects(getJSON('/x', { fetch: nobody }), (e) => e.status === 404 && e.kind === 'http');
});

test('network failure and bad JSON are distinct kinds', async () => {
  await assert.rejects(getJSON('/x', { fetch: async () => { throw new TypeError('failed'); } }), (e) => e.kind === 'network');
  await assert.rejects(getJSON('/x', { fetch: async () => resp(200, undefined) }), (e) => e.kind === 'parse');
});

test('timeout aborts the request', async () => {
  await assert.rejects(getJSON('/x', { fetch: abortable(), timeout: 20 }), (e) => e.kind === 'timeout');
});

test('caller abort is reported as aborted, not timeout', async () => {
  const ctl = new AbortController();
  const p = getJSON('/x', { fetch: abortable(), timeout: 5000, signal: ctl.signal });
  ctl.abort();
  await assert.rejects(p, (e) => e.kind === 'aborted');
});

test('sendJSON posts a JSON body', async () => {
  let seen;
  const fetchImpl = async (url, init) => { seen = { url, init }; return resp(201, { id: 'a_1' }); };
  const out = await sendJSON('POST', '/api/athletes', { name: 'X' }, { fetch: fetchImpl });
  assert.deepEqual(out, { id: 'a_1' });
  assert.equal(seen.init.method, 'POST');
  assert.equal(seen.init.headers['Content-Type'], 'application/json');
  assert.equal(seen.init.body, '{"name":"X"}');
});

test('endpoint helpers encode stems and skip empty query values', () => {
  assert.equal(endpoints.overview({ athlete: 'a_1', range: '30d', squad: null }), '/api/insights/overview?athlete=a_1&range=30d');
  assert.equal(endpoints.overview({}), '/api/insights/overview');
  assert.equal(endpoints.videoInsights('Dji 0004 D'), '/api/insights/video/Dji%200004%20D');
  assert.equal(endpoints.match('a b'), '/api/matches/a%20b');
  assert.equal(endpoints.jobs(), '/api/jobs');
  assert.equal(endpoints.jobSlots(), '/api/jobs/slots');
  assert.equal(endpoints.cancelJob('posture_a b'), '/api/jobs/posture_a%20b/cancel');
  assert.equal(endpoints.pauseJob('posture_a b'), '/api/jobs/posture_a%20b/pause');
  assert.equal(endpoints.resumeJob('a'), '/api/jobs/a/resume');
  assert.equal(endpoints.athletes(), '/api/athletes');
  assert.equal(endpoints.athlete('a_1'), '/api/athletes/a_1');
  assert.equal(endpoints.squads(), '/api/squads');
  assert.equal(endpoints.squad('s_1'), '/api/squads/s_1');
  assert.equal(endpoints.output('a b', 'detect_a b_h264.mp4'), '/api/output/a%20b/detect_a%20b_h264.mp4');
  assert.equal(endpoints.output('a', 'sub/dir/x.json'), '/api/output/a/sub/dir/x.json');
});

test('api.players / api.hits read the doubles run files; a 404 is an http error the caller treats as absent', async () => {
  const urls = [];
  const fetchImpl = async (url) => { urls.push(url); return url.endsWith('players.json') ? resp(200, { status: 'ok' }) : resp(404, {}); };
  assert.deepEqual(await api.players('a b', { fetch: fetchImpl }), { status: 'ok' });
  await assert.rejects(api.hits('a b', { fetch: fetchImpl }), (e) => e.kind === 'http' && e.status === 404);
  assert.deepEqual(urls, ['/api/output/a%20b/players.json', '/api/output/a%20b/hits.json']);
});

test('library calls: tags, tag rename / delete, delete preview and delete (stems percent-encoded)', async () => {
  const seen = [];
  const fetchImpl = async (url, init) => { seen.push([init.method, url, init.body ? JSON.parse(init.body) : undefined]); return resp(200, { ok: true }); };
  const o = { fetch: fetchImpl };
  await api.setTags('a b', ['smash'], o);
  await api.renameTag('old', 'new', o);
  await api.deleteTag('x/y', o);
  await api.deletePreview('a b', o);
  await api.deleteVideo('a b', o);
  assert.deepEqual(seen, [
    ['PUT', '/api/videos/a%20b/tags', { tags: ['smash'] }],
    ['POST', '/api/tags/rename', { from: 'old', to: 'new' }],
    ['DELETE', '/api/tags/x%2Fy', undefined],
    ['GET', '/api/delete-preview/a%20b?scope=all', undefined],
    ['POST', '/api/delete/a%20b', { scope: 'all' }],
  ]);
  assert.equal(endpoints.videoTags('q"'), '/api/videos/q%22/tags');
});

test('deletePreview / deleteVideo keep opts when the scope is passed as undefined (it means "all")', async () => {
  const seen = [];
  const fetchImpl = async (url, init) => { seen.push([init.method, url, init.body ? JSON.parse(init.body) : undefined]); return resp(200, { ok: true }); };
  await api.deletePreview('v', undefined, { fetch: fetchImpl });
  await api.deleteVideo('v', undefined, { fetch: fetchImpl });
  await api.deletePreview('v', 'clips', { fetch: fetchImpl });
  assert.deepEqual(seen, [
    ['GET', '/api/delete-preview/v?scope=all', undefined],
    ['POST', '/api/delete/v', { scope: 'all' }],
    ['GET', '/api/delete-preview/v?scope=clips', undefined],
  ]);
});

// ---------- sign-in plumbing (pilot accounts) ----------

test('every request carries the client header, GET and unsafe alike', async () => {
  const seen = [];
  const fetchImpl = async (url, init) => { seen.push(init); return resp(200, {}); };
  await getJSON('/x', { fetch: fetchImpl });
  await sendJSON('DELETE', '/x', undefined, { fetch: fetchImpl });
  await sendJSON('POST', '/x', { a: 1 }, { fetch: fetchImpl });
  assert.equal(CLIENT_HEADER, 'X-Kestrel-Client');
  for (const init of seen) assert.equal(init.headers[CLIENT_HEADER], '1');
  assert.equal(seen[2].headers['Content-Type'], 'application/json');
});

test('a 401 is a typed auth error, shows the bilingual body, and calls the auth handler once', async () => {
  const hits = [];
  setAuthHandler((e) => hits.push(e.status));
  try {
    const body = { error: '请先登录 / please sign in', reason: 'auth' };
    await assert.rejects(getJSON('/x', { fetch: async () => resp(401, body) }), (e) => {
      assert.equal(e.kind, 'auth');
      assert.equal(e.status, 401);
      assert.equal(errorText(e, 'en'), 'please sign in');
      assert.equal(e.body.reason, 'auth');
      return true;
    });
    assert.deepEqual(hits, [401]);
    // a caller that handles the 401 itself opts out of the hook
    await assert.rejects(getJSON('/x', { fetch: async () => resp(401, body), authHook: false }), (e) => e.kind === 'auth');
    // other errors never reach it
    await assert.rejects(getJSON('/x', { fetch: async () => resp(403, { error: 'x' }) }), (e) => e.kind === 'http');
    assert.deepEqual(hits, [401]);
  } finally {
    setAuthHandler(null);
  }
});

test('a 401 without a bilingual body still has bilingual text', async () => {
  await assert.rejects(getJSON('/x', { fetch: async () => resp(401, undefined) }), (e) => {
    assert.equal(e.kind, 'auth');
    assert.ok(errorText(e, 'zh').length > 0 && errorText(e, 'en') === 'Please sign in');
    return true;
  });
});

test('sign-in calls: me, requestLink, logout, acceptTerms', async () => {
  const calls = [];
  const fetchImpl = async (url, init) => { calls.push([init.method, url, init.body]); return resp(200, { ok: true }); };
  await api.me({ fetch: fetchImpl });
  await api.requestLink('a@b.co', { fetch: fetchImpl });
  await api.logout({ fetch: fetchImpl });
  await api.acceptTerms('pilot-1', { fetch: fetchImpl });
  assert.deepEqual(calls, [
    ['GET', '/api/auth/me', undefined],
    ['POST', '/api/auth/link', '{"email":"a@b.co"}'],
    ['POST', '/api/auth/logout', undefined],
    ['POST', '/api/consents', '{"kind":"terms","version":"pilot-1"}'],
  ]);
});

test('me() does not trigger the auth handler (start-up decides what to show)', async () => {
  const hits = [];
  setAuthHandler(() => hits.push(1));
  try {
    await assert.rejects(api.me({ fetch: async () => resp(401, { error: '请先登录 / please sign in' }) }), (e) => e.kind === 'auth');
    assert.deepEqual(hits, []);
  } finally {
    setAuthHandler(null);
  }
});

test('installClientHeader adds the header to same-origin unsafe fetches only, once', async () => {
  const seen = [];
  const target = {
    location: { origin: 'https://k.example' },
    fetch: async (input, init) => { seen.push([String(input), init]); return {}; },
  };
  installClientHeader(target);
  const wrapped = target.fetch;
  installClientHeader(target);
  assert.equal(target.fetch, wrapped);
  await target.fetch('/api/upload', { method: 'POST', body: 'x' });
  await target.fetch('/api/videos');
  await target.fetch('https://k.example/api/clip', { method: 'POST', headers: { 'Content-Type': 'application/json' } });
  await target.fetch('https://other.example/hook', { method: 'POST' });
  assert.equal(seen[0][1].headers.get(CLIENT_HEADER), '1');
  assert.equal(seen[0][1].body, 'x');
  assert.equal(seen[1][1], undefined);
  assert.equal(seen[2][1].headers.get(CLIENT_HEADER), '1');
  assert.equal(seen[2][1].headers.get('Content-Type'), 'application/json');
  assert.equal(seen[3][1].headers, undefined);
});

test('installClientHeader compares parsed origins, not string prefixes', async () => {
  const seen = [];
  const target = {
    location: { origin: 'https://k.example', href: 'https://k.example/#/matches' },
    fetch: async (input, init) => { seen.push([String(input), init]); return {}; },
  };
  installClientHeader(target);
  await target.fetch('https://k.example.evil.example/steal', { method: 'POST' });   // prefix match, other origin
  await target.fetch('//evil.example/x', { method: 'POST' });                       // protocol-relative
  await target.fetch('https://k.example/api/x', { method: 'POST' });
  await target.fetch('api/relative', { method: 'POST' });
  assert.equal(seen[0][1].headers, undefined);
  assert.equal(seen[1][1].headers, undefined);
  assert.equal(seen[2][1].headers.get(CLIENT_HEADER), '1');
  assert.equal(seen[3][1].headers.get(CLIENT_HEADER), '1');
});

test('isCrossOrigin without a page origin (Node)', () => {
  assert.equal(isCrossOrigin('/api/x', ''), false);
  assert.equal(isCrossOrigin('https://a.example/x', ''), true);
  assert.equal(isCrossOrigin('//a.example/x', ''), true);
});

test('profile endpoints and the library profile filter', () => {
  assert.equal(endpoints.videos(), '/api/videos');
  assert.equal(endpoints.videos({}), '/api/videos');
  assert.equal(endpoints.videos({ profile: 'a b' }), '/api/videos?profile=a%20b');
  assert.equal(endpoints.profiles(), '/api/profiles');
  assert.equal(endpoints.matchProfile('m_1a2b'), '/api/matches/m_1a2b/profile');
});
