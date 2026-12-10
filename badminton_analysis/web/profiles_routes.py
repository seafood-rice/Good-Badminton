"""Profile routes: the account's profiles, creating one (with the age gate), assigning a match to one.

``GET/POST /api/profiles`` and ``PUT /api/matches/<match_id>/profile`` (spec 3 and 7). Who may call what
is decided by ``badminton_analysis/auth/policies.py``; the enforcer has already checked write access to the
match and to the profile named in the body, so these routes only validate the content.

A profile id is the ``athletes.json`` athlete id. A create inserts the SQLite rows first (profile, grant,
consent) and writes ``athletes.json`` second: an athlete with no profile row falls back to the legacy owner, so
the other order would show the owner a new account's name until the second step finished (or for good if it
failed). If the file write fails the rows are deleted again; a profile row without a name is harmless.

Error bodies are static bilingual strings (``中文 / English``); nothing from an exception reaches a response.
"""
from flask import Blueprint, g, jsonify, request

from badminton_analysis.auth import (accounts, access, deletion, mail, markets, matches, profiles, proposals,
                                     shares, tokens)
from badminton_analysis.auth.enforce import context
from badminton_analysis.library import athletes as libathletes

_BAD_BODY = {'error': '请求内容无效 / invalid request body'}
_BAD_FOR = {'error': '类型必须是 self 或 child / "for" must be "self" or "child"', 'reason': 'for'}
_BAD_NAME = {'error': '运动员名称无效 / invalid athlete name', 'reason': 'name'}
_DUPLICATE_NAME = {'error': '运动员名称已存在 / athlete name already exists', 'reason': 'duplicate'}
_BAD_YEAR = {'error': '出生年份无效 / invalid birth year', 'reason': 'birth_year'}
_SELF_MINOR = {'error': '未满 18 岁的人需要由监护人创建档案，请用“添加孩子” / under 18: a guardian creates '
                        'the profile (use "Add a child")', 'reason': 'minor'}
_CHILD_ADULT = {'error': '成年人请自行登录 / adults sign in themselves', 'reason': 'adult'}
_NEED_CONSENT = {'error': '需要监护人同意 / guardian consent is required', 'reason': 'guardian_consent'}
_HAVE_SELF = {'error': '你已有自己的档案 / you already have your own profile', 'reason': 'exists'}
_TOO_MANY = {'error': '档案数量已达上限 / profile limit reached', 'reason': 'limit'}
_SAVE_FAILED = {'error': '无法保存档案，请重试 / could not save the profile, please retry'}
_STORE_UNREADABLE = {'error': '运动员存储不可读，未被覆盖 / athlete store unreadable, not overwritten'}
_UNKNOWN_VIDEO = {'error': '未知的视频 / unknown video'}
_UNKNOWN_ATHLETE = {'error': '未知的运动员 / unknown athlete'}
_BAD_EMAIL = {'error': '邮箱地址无效 / invalid email address'}
_SELF_SHARE = {'error': '不能与自己分享 / you cannot share a profile with yourself', 'reason': 'self'}
_SHARE_RATE = {'error': '请求过于频繁，请稍后再试 / too many requests, try again later', 'reason': 'rate'}
_SHARE_DAILY = {'error': '今天的分享次数已用完，请明天再试 / you have reached the daily sharing limit, try again tomorrow',
                'reason': 'share_limit'}
_TOO_MANY_COACHES = {'error': '教练数量已达上限 / coach limit reached for this profile', 'reason': 'limit'}
_UNSAFE_MATCH = {'error': '该档案有一场比赛的编号无法安全删除，请联系管理员 / a match of this profile has an id that cannot be '
                          'deleted safely, ask the administrator', 'reason': 'unsafe'}
_UNKNOWN_PROFILE = {'error': '未知的档案 / unknown profile'}
_WRONG_CONFIRM = {'error': '请输入档案的完整名称以确认 / type the exact profile name to confirm', 'reason': 'confirm'}
_JOBS_ACTIVE = {'error': '该档案的比赛正在分析中，请先取消或等待完成 / an analysis of this profile is running or '
                         'queued, cancel it or wait', 'reason': 'jobs'}
_LINKED = {'error': '该比赛已关联其他视频，请先取消关联 / this match is linked to other videos, unlink them first',
           'reason': 'linked'}


def _kind(row):
    """What the switcher calls a profile: 'child' (guardian), 'shared' (coach) or 'me' (the account's own)."""
    return {'guardian': 'child', 'coach': 'shared'}.get(row['relation'], 'me')


def register(app, *, athletes_path, athletes_lock, deletion_hooks):
    """``athletes_path()`` / ``athletes_lock()`` as for the athletes routes (the accounts database is found
    through the enforcer's context). ``deletion_hooks()`` returns the ``auth.deletion.Hooks`` of the app (file
    removal, athlete removal, file counts, job check) for the delete-my-data routes."""
    bp = Blueprint('profiles', __name__)

    def _path():
        return context().path()

    def _row(row, store):
        athlete = store['athletes'].get(row['id']) or {}
        return {'id': row['id'], 'name': athlete.get('name') or '', 'relation': row['relation'],
                'kind': _kind(row), 'birth_year': row['birth_year'],
                'guardian_managed': row['guardian_managed']}

    @bp.route('/api/profiles', methods=['GET'])
    def list_profiles():
        with athletes_lock():
            store = libathletes.load(athletes_path())
        rows = profiles.list_for_account(_path(), g.account)
        return jsonify({'profiles': [_row(row, store) for row in rows]})

    @bp.route('/api/profiles', methods=['POST'])
    def create_profile():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(_BAD_BODY), 400
        account = g.account
        path = _path()
        who = body.get('for')
        if who not in ('self', 'child'):
            return jsonify(_BAD_FOR), 400
        name = libathletes.normalise_name(body.get('name'))
        if name is None:
            return jsonify(_BAD_NAME), 400
        birth_year = body.get('birth_year')
        if not markets.valid_birth_year(birth_year):
            return jsonify(_BAD_YEAR), 400
        minor = markets.is_minor(birth_year, account.country)
        if who == 'self' and minor:
            return jsonify(_SELF_MINOR), 400
        if who == 'child' and not minor:
            return jsonify(_CHILD_ADULT), 400
        consent = body.get('guardian_consent_version')
        if who == 'child' and consent != profiles.GUARDIAN_CONSENT_VERSION:
            return jsonify(_NEED_CONSENT), 400

        # The limits are checked again inside profiles.create's transaction (two requests racing); the legacy
        # owner (whose five athletes are profiles) has none.
        limits = {} if account.is_legacy_owner else {
            'max_profiles': proposals.MAX_PROFILES_PER_ACCOUNT, 'one_self': who == 'self'}

        try:
            with athletes_lock():
                corrupt = False
                try:
                    data = libathletes.load_for_update(athletes_path())
                except libathletes.StoreCorrupt:
                    if not account.can_admin:
                        # a pilot account must never replace the owner's store with an empty one
                        print('Athlete store corrupt; the profile was not created (only the owner may replace it)')
                        return jsonify(_STORE_UNREADABLE), 500
                    data, corrupt = libathletes.empty(), True
                except libathletes.StoreUnreadable:
                    print('Athlete store unreadable; the profile was not created')
                    return jsonify(_STORE_UNREADABLE), 500
                visible = access.visible_profile_ids(path, account, data['athletes'])
                among = {athlete_id for athlete_id in data['athletes'] if athlete_id in visible}
                try:
                    data, athlete_id = libathletes.add_athlete(data, name, None, among=among)
                except ValueError as exc:
                    return (jsonify(_DUPLICATE_NAME if str(exc) == 'duplicate' else _BAD_NAME),
                            409 if str(exc) == 'duplicate' else 400)
                # SQLite first: the rows exist before the name does (see the module docstring).
                try:
                    profiles.create(path, account, athlete_id, birth_year=birth_year, guardian_managed=minor,
                                    country=account.country, consent_version=consent if minor else None, **limits)
                except profiles.LimitReached:
                    return jsonify(_TOO_MANY), 409
                except profiles.HaveSelf:
                    return jsonify(_HAVE_SELF), 409
                except Exception as exc:
                    print(f'Profile rows were not written ({type(exc).__name__}); nothing was created')
                    return jsonify(_SAVE_FAILED), 500
                try:
                    if corrupt:
                        print(f'Athlete store was corrupt; backed up to {libathletes.backup_corrupt(athletes_path())}')
                    libathletes.save(data, athletes_path())
                except Exception as exc:
                    print(f'Could not save the athlete store ({type(exc).__name__}: {exc}); removing the new rows')
                    _drop_rows(athlete_id)
                    return jsonify(_SAVE_FAILED), 500
        except OSError as exc:
            print(f'Could not read the athlete store: {exc}')
            return jsonify(_SAVE_FAILED), 500
        row = {'id': athlete_id, 'relation': 'guardian' if minor else 'owner', 'birth_year': birth_year,
               'guardian_managed': minor}
        return jsonify(_row(row, data)), 201

    def _drop_rows(athlete_id):
        """Best effort: take the just-written profile rows back out when the file half failed."""
        try:
            profiles.remove(_path(), athlete_id)
        except Exception as exc:
            print(f'Profile rows for {athlete_id} left behind ({type(exc).__name__}); they list with no name '
                  'and only their creator can see them')

    @bp.route('/api/matches/<match_id>/profile', methods=['PUT'])
    def set_match_profile(match_id):
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or 'profile_id' not in body:
            return jsonify(_BAD_BODY), 400
        profile_id = body['profile_id']
        # only JSON null clears the assignment; an empty string is a malformed id, not "none"
        if profile_id is not None and (not isinstance(profile_id, str) or not profile_id):
            return jsonify(_BAD_BODY), 400
        stem = getattr(g, 'match_id', None) or match_id
        with athletes_lock():
            store = libathletes.load(athletes_path())
        if libathletes.is_link(store['matches'].get(stem)) or libathletes.has_parts(store, stem):
            return jsonify(_LINKED), 409
        canonical = getattr(g, 'profile_id', None) if profile_id is not None else None
        if canonical is not None and canonical not in store['athletes']:
            return jsonify(_UNKNOWN_ATHLETE), 404
        if not matches.set_profile(_path(), stem, canonical):
            return jsonify(_UNKNOWN_VIDEO), 404
        return jsonify({'ok': True, 'match_id': stem, 'profile_id': canonical})

    # ----------------------------------------------------------------- share with a coach (spec 8)

    def _profile_name(profile_id):
        with athletes_lock():
            store = libathletes.load(athletes_path())
        return (store['athletes'].get(profile_id) or {}).get('name') or ''

    def _canonical(profile_id):
        return getattr(g, 'profile_id', None) or profile_id

    @bp.route('/api/profiles/<profile_id>/shares', methods=['GET'])
    def list_shares(profile_id):
        return jsonify({'shares': shares.list_coaches(_path(), _canonical(profile_id))})

    @bp.route('/api/profiles/<profile_id>/shares', methods=['POST'])
    def add_share(profile_id):
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(_BAD_BODY), 400
        profile_id = _canonical(profile_id)
        ctx = context()
        path = ctx.path()
        try:
            email = accounts.normalize_email(body.get('email'))
        except accounts.InvalidEmail:
            return jsonify(_BAD_EMAIL), 400
        # The account's own share budget (not the sign-in per-address one: behind a tunnel everyone shares an
        # address), counted before anything is looked up, so a 429 says nothing about accounts either.
        if not tokens.allow_share_request(path, g.account.id, ctx.clock()):
            return jsonify(_SHARE_RATE), 429
        try:
            coach, _created, granted = shares.add_coach(path, profile_id, g.account, email)
        except shares.SelfShare:
            return jsonify(_SELF_SHARE), 400
        except shares.AlreadyHasAccess:
            # An account that already owns or guards the profile: answered like any other share that adds
            # nothing (no grant, no email), so the answer does not say whose account that is.
            return jsonify({'ok': True, 'email': email, 'already': True, 'emailed': False}), 200
        except shares.EmailUnavailable:
            # a deleted account's address: like any share that adds nothing (no grant, no email)
            return jsonify({'ok': True, 'email': email, 'already': True, 'emailed': False}), 200
        except shares.LimitReached:
            return jsonify(_TOO_MANY_COACHES), 409
        except shares.SharerLimit:
            return jsonify(_SHARE_DAILY), 429
        except shares.NoProfile:
            return jsonify(_UNKNOWN_PROFILE), 404
        emailed = granted and _email_coach(path, coach)
        # Same body and status whether the address was new or already had an account: no account id, no
        # `created`. (The list of shares, for the sharer's own profile, still names account ids for Revoke.)
        return jsonify({'ok': True, 'email': coach.email, 'already': not granted,
                        'emailed': bool(emailed)}), (201 if granted else 200)

    def _email_coach(path, coach):
        """Send the coach a sign-in link with the one-line share notice. The grant stands whatever happens here:
        a hit per-email limit (3 links per 15 minutes) or a mail problem only means ``emailed`` is False."""
        ctx = context()
        try:
            raw = tokens.issue_login_token(path, coach, request.remote_addr, ctx.clock())
        except tokens.RateLimited:
            print(f'auth: no share email sent ({tokens.EMAIL_LIMIT} sign-in links already sent to this address '
                  f'in {tokens.EMAIL_WINDOW // 60} minutes)', flush=True)
            return False
        try:
            subject, text = mail.share_message(raw, g.account.email)
            mail.deliver(ctx.mailer(), coach.email, subject, text,
                         on_failure=lambda: tokens.void_login_token(path, raw))
        except mail.MailConfigError as exc:
            print(f'auth: mail is not configured ({exc}); no share email was sent')
            tokens.void_login_token(path, raw)
            return False
        return True

    @bp.route('/api/profiles/<profile_id>/shares/<account_id>', methods=['DELETE'])
    def revoke_share(profile_id, account_id):
        if not shares.revoke(_path(), _canonical(profile_id), account_id):
            return jsonify(_UNKNOWN_PROFILE), 404
        return jsonify({'ok': True})

    # ---------------------------------------------------------------- delete my data (spec 9)

    @bp.route('/api/profiles/<profile_id>/delete-preview', methods=['GET'])
    def delete_preview(profile_id):
        profile_id = _canonical(profile_id)
        if profiles.get(_path(), profile_id) is None:
            return jsonify(_UNKNOWN_PROFILE), 404
        counts = deletion.preview(_path(), profile_id, deletion_hooks())
        name = _profile_name(profile_id)
        # Match records that are NOT this profile's own matches but name the athlete as a side (the legacy
        # owner's opponents, an athlete another account's record points at): they stay, with the side cleared.
        own = {stem.lower() for stem in deletion.profile_stems(_path(), profile_id)}
        with athletes_lock():
            store = libathletes.load(athletes_path())
        # Only records the caller can see are counted (the number must not tell how many of someone else's matches
        # name this athlete); the clearing itself still covers every record.
        visible = access.visible_match_ids(_path(), g.account, list(store['matches']))
        references = sum(1 for stem, record in store['matches'].items()
                         if stem.lower() not in own and stem in visible
                         and profile_id in libathletes.record_athlete_ids(record))
        # `confirm` is what the person must type: the name, or the id for a profile that has none
        return jsonify({'ok': True, 'profile_id': profile_id, 'name': name, 'confirm': name or profile_id,
                        'references': references, **counts})

    @bp.route('/api/profiles/<profile_id>/delete', methods=['POST'])
    def delete_profile(profile_id):
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(_BAD_BODY), 400
        profile_id = _canonical(profile_id)
        path = _path()
        if profiles.get(path, profile_id) is None:
            return jsonify(_UNKNOWN_PROFILE), 404
        # The gate: the exact profile name (the id when the profile has none). Nothing is touched before it.
        expected = _profile_name(profile_id) or profile_id
        if body.get('confirm') != expected:
            return jsonify(_WRONG_CONFIRM), 400
        hooks = deletion_hooks()
        try:
            log_id = deletion.begin(path, g.account, profile_id, hooks)
        except deletion.JobsActive as exc:
            return jsonify({**_JOBS_ACTIVE, 'matches': exc.stems}), 409
        except deletion.UnsafeStem:
            return jsonify(_UNSAFE_MATCH), 409
        except LookupError:
            return jsonify(_UNKNOWN_PROFILE), 404
        complete = deletion.finish(path, log_id, profile_id, hooks)
        return jsonify({'ok': True, 'complete': complete})

    app.register_blueprint(bp)
