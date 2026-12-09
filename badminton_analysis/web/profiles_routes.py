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

from badminton_analysis.auth import access, markets, matches, profiles, proposals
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
_LINKED = {'error': '该比赛已关联其他视频，请先取消关联 / this match is linked to other videos, unlink them first',
           'reason': 'linked'}


def _kind(row):
    """What the switcher calls a profile: 'child' (guardian), 'shared' (coach) or 'me' (the account's own)."""
    return {'guardian': 'child', 'coach': 'shared'}.get(row['relation'], 'me')


def register(app, *, athletes_path, athletes_lock):
    """``athletes_path()`` / ``athletes_lock()`` as for the athletes routes (the accounts database is found
    through the enforcer's context)."""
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

    app.register_blueprint(bp)
