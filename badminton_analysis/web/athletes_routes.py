"""Athlete, squad and match-record routes for the Kestrel telemetry UI.

A Flask Blueprint over ``badminton_analysis.library.athletes``. It owns no state:
``app.py`` passes in getters (resolved on every request, so a test that
re-points ``ATHLETES_PATH`` is honoured), and the one lock that serialises every
``load_for_update -> mutate -> save`` sequence.

Error bodies are static bilingual strings (``中文 / English``). An exception
text can carry an absolute filesystem path, so nothing from an exception ever
reaches a response; it is printed server-side instead.
"""
from flask import Blueprint, g, jsonify, request

from badminton_analysis.library import athletes as libathletes

_SAVE_FAILED = {'error': '无法保存运动员数据，请重试 / could not save athlete data, please retry'}
_STORE_UNREADABLE = {
    'error': '运动员存储不可读，未被覆盖 / athlete store unreadable, not overwritten'}
_BAD_BODY = {'error': '请求内容无效 / invalid request body'}
_UNKNOWN_VIDEO = {'error': '未知的视频 / unknown video'}
_UNKNOWN_ATHLETE = {'error': '未知的运动员 / unknown athlete'}
_UNKNOWN_SQUAD = {'error': '未知的小组 / unknown squad'}

# ValueError text raised by the store (add_*/update_*) -> (status, static body)
_ATHLETE_ERRORS = {
    'invalid': (400, {'error': '运动员名称无效 / invalid athlete name'}),
    'duplicate': (409, {'error': '运动员名称已存在 / athlete name already exists'}),
    'unknown_squad': (400, _UNKNOWN_SQUAD),
}
_SQUAD_ERRORS = {
    'invalid': (400, {'error': '小组名称无效 / invalid squad name'}),
    'duplicate': (409, {'error': '小组名称已存在 / squad name already exists'}),
}
# validate_match error code -> static body (all 400)
_MATCH_ERRORS = {
    'invalid_record': {'error': '比赛记录无效 / invalid match record'},
    'invalid_date': {'error': '日期无效，应为 YYYY-MM-DD / invalid date, expected YYYY-MM-DD'},
    'invalid_side': {'error': '选手信息无效 / invalid player entry'},
    'invalid_result': {'error': '比分结果无效 / invalid result'},
    'invalid_scoring': {'error': '计分规则无效 / invalid scoring format'},
    'invalid_players': {'error': '双打选手信息无效 / invalid doubles players'},
    'unknown_athlete': _UNKNOWN_ATHLETE,
    # split matches: a video linked as a later part of another video's match
    'invalid_link': {'error': '无法关联到该比赛 / invalid match link'},
    'part_has_record': {'error': '该视频已有自己的比赛记录，请先清除 / '
                                 'this video has its own match record, clear it first'},
    'has_parts': {'error': '该比赛已关联其他视频，请先取消关联 / '
                           'this match has linked videos, unlink them first'},
}
_GENERIC_VALUE_ERROR = (400, _BAD_BODY)


def _error(status_body):
    status, body = status_body
    return jsonify(body), status


def _json_object():
    """The request body if it is a JSON object, else None (not ``{}``-defaulted:
    a missing body must never be mistaken for an empty record)."""
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


def _hide_unseen_athletes(node, visible_profile):
    """A copy of a match view with every side naming an athlete the caller cannot see replaced by None (a coach
    of one profile must not learn the ids of the sharer's other profiles from a shared match's record)."""
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            if (isinstance(value, dict) and isinstance(value.get('athlete_id'), str)
                    and not visible_profile(value['athlete_id'])):
                out[key] = None
            else:
                out[key] = _hide_unseen_athletes(value, visible_profile)
        return out
    if isinstance(node, list):
        return [_hide_unseen_athletes(item, visible_profile) for item in node]
    return node


def register(app, *, store_path, lock, safe_stem, visible_stem=None, visible_profile=None,
             squads_allowed=None, link_check=None, forget_profile=None):
    """Register the routes on ``app``.

    ``store_path()`` returns the store ``Path``, ``lock()`` the
    ``threading.Lock`` guarding it, ``safe_stem(name)`` the validated video stem
    or ``None``. All three are called per request.

    The optional getters make the routes per account (spec 5.1 and 7); ``None`` (the default, used by the
    blueprint's own unit tests) means no filtering, and ``app.py`` always passes all four
    (tests/test_auth_listings_wired.py asserts it): ``visible_stem(stem)`` / ``visible_profile(id)`` -> bool,
    ``squads_allowed()`` -> bool (squads are the owner's) and ``link_check(stem, primary)`` -> None when the
    writer may link the video as a part of ``primary``, ``'unknown'`` when ``primary`` is not theirs to write
    (404) or ``'profile'`` when the two matches belong to different profiles (400). ``forget_profile(id)``
    soft-deletes the account-database rows behind a deleted athlete (profile, grants, match assignments).
    """
    bp = Blueprint('athletes', __name__)

    class _Edit:
        """One read-modify-write on the store. Use inside ``lock()`` only.

        ``load()`` is the strict read for a user edit: a corrupt file is
        remembered (not yet touched) and the edit starts from an empty store;
        ``save()`` then backs the bad file up byte-for-byte before replacing it,
        so a request that is rejected after loading never leaves a stray
        backup. An unreadable file may hold data this request never saw, so it
        is never written: ``load()`` returns an error response instead.
        """

        def __init__(self):
            self.path = store_path()
            self.corrupt = False

        def load(self):
            try:
                return libathletes.load_for_update(self.path), None
            except libathletes.StoreCorrupt:
                if not _may_replace_corrupt():
                    # A pilot account's edit must never replace the owner's store with an empty one.
                    print('Athlete store corrupt; the edit was refused (only the owner may replace it)')
                    return None, (jsonify(_STORE_UNREADABLE), 500)
                self.corrupt = True
                return libathletes.empty(), None
            except libathletes.StoreUnreadable:
                print('Athlete store unreadable; the edit was refused and nothing was written')
                return None, (jsonify(_STORE_UNREADABLE), 500)

        def save(self, data):
            if self.corrupt:
                backup = libathletes.backup_corrupt(self.path)
                print(f'Athlete store was corrupt; backed up to {backup} '
                      'and replaced by this edit')
            libathletes.save(data, self.path)

    def _may_replace_corrupt():
        """A corrupt shared store may be backed up and replaced only by an admin (the owner), whose data it is;
        outside a signed-in request (the blueprint's own tests) the old rule stands."""
        account = getattr(g, 'account', None)
        return account is None or account.can_admin

    def _save_failed(exc):
        print(f'Could not save athlete data: {exc}')
        return jsonify(_SAVE_FAILED), 500

    def _value_error(exc, table):
        return _error(table.get(str(exc), _GENERIC_VALUE_ERROR))

    def _squads_ok():
        return squads_allowed is None or squads_allowed()

    def _among(data):
        """The athlete ids a new or renamed name must differ from: the ones this account sees (None: all)."""
        if visible_profile is None:
            return None
        return {athlete_id for athlete_id in data['athletes'] if visible_profile(athlete_id)}

    # ---------------------------------------------------------------- listing

    @bp.route('/api/athletes', methods=['GET'])
    def list_athletes():
        with lock():
            data = libathletes.load(store_path())
        shown = {athlete_id: athlete for athlete_id, athlete in data['athletes'].items()
                 if visible_profile is None or visible_profile(athlete_id)}
        match_counts = {}
        for stem, record in data['matches'].items():
            if visible_stem is not None and not visible_stem(stem):
                continue
            for athlete_id in libathletes.record_athlete_ids(record):   # once per match
                match_counts[athlete_id] = match_counts.get(athlete_id, 0) + 1
        member_counts = {}
        for athlete in shown.values():
            if athlete['squad_id'] is not None:
                member_counts[athlete['squad_id']] = member_counts.get(athlete['squad_id'], 0) + 1

        def by_name(item):
            return item['name'].casefold(), item['id']

        athletes = sorted(
            ({'id': aid, 'name': a['name'], 'squad_id': a['squad_id'] if _squads_ok() else None,
              'matches': match_counts.get(aid, 0)} for aid, a in shown.items()),
            key=by_name)
        squads = sorted(
            ({'id': sid, 'name': s['name'], 'athletes': member_counts.get(sid, 0)}
             for sid, s in (data['squads'].items() if _squads_ok() else ())),
            key=by_name)
        return jsonify({'athletes': athletes, 'squads': squads})

    # --------------------------------------------------------------- athletes

    @bp.route('/api/athletes', methods=['POST'])
    def create_athlete():
        body = _json_object()
        if body is None:
            return jsonify(_BAD_BODY), 400
        try:
            with lock():
                edit = _Edit()
                data, err = edit.load()
                if err:
                    return err
                try:
                    data, athlete_id = libathletes.add_athlete(
                        data, body.get('name'), body.get('squad_id'), among=_among(data))
                except ValueError as exc:
                    return _value_error(exc, _ATHLETE_ERRORS)
                edit.save(data)
        except OSError as exc:
            return _save_failed(exc)
        athlete = data['athletes'][athlete_id]
        return jsonify({'id': athlete_id, 'name': athlete['name'],
                        'squad_id': athlete['squad_id']}), 201

    @bp.route('/api/athletes/<athlete_id>', methods=['PUT'])
    def update_athlete(athlete_id):
        body = _json_object()
        if body is None:
            return jsonify(_BAD_BODY), 400
        fields = {key: body[key] for key in ('name', 'squad_id') if key in body}
        if 'squad_id' in fields and not _squads_ok():
            return jsonify(_UNKNOWN_SQUAD), 400       # squads are the owner's; nobody else sees one
        try:
            with lock():
                edit = _Edit()
                data, err = edit.load()
                if err:
                    return err
                try:
                    new = libathletes.update_athlete(data, athlete_id, among=_among(data), **fields)
                except KeyError:
                    return jsonify(_UNKNOWN_ATHLETE), 404
                except ValueError as exc:
                    return _value_error(exc, _ATHLETE_ERRORS)
                if new != data:            # an empty or unchanged PUT writes nothing
                    edit.save(new)
                data = new
        except OSError as exc:
            return _save_failed(exc)
        athlete = data['athletes'][athlete_id]
        return jsonify({'ok': True, 'id': athlete_id, 'name': athlete['name'],
                        'squad_id': athlete['squad_id']})

    @bp.route('/api/athletes/<athlete_id>', methods=['DELETE'])
    def delete_athlete(athlete_id):
        try:
            with lock():
                edit = _Edit()
                data, err = edit.load()
                if err:
                    return err
                existed = athlete_id in data['athletes']
                data, rewritten = libathletes.delete_athlete(data, athlete_id)
                # Existence, not the rewrite count: an athlete with no matches is
                # still removed. An unknown id is a no-op and never writes (so a
                # corrupt store is not backed up and replaced for nothing).
                if existed:
                    edit.save(data)
        except OSError as exc:
            return _save_failed(exc)
        if existed and forget_profile is not None:
            try:
                forget_profile(athlete_id)
            except Exception as exc:       # the athlete is gone either way; the stale rows hide behind no name
                print(f'Profile rows for deleted athlete {athlete_id} were not cleaned up ({type(exc).__name__})')
        return jsonify({'ok': True, 'rewritten': rewritten})

    # ----------------------------------------------------------------- squads

    @bp.route('/api/squads', methods=['POST'])
    def create_squad():
        body = _json_object()
        if body is None:
            return jsonify(_BAD_BODY), 400
        try:
            with lock():
                edit = _Edit()
                data, err = edit.load()
                if err:
                    return err
                try:
                    data, squad_id = libathletes.add_squad(data, body.get('name'))
                except ValueError as exc:
                    return _value_error(exc, _SQUAD_ERRORS)
                edit.save(data)
        except OSError as exc:
            return _save_failed(exc)
        return jsonify({'id': squad_id, 'name': data['squads'][squad_id]['name']}), 201

    @bp.route('/api/squads/<squad_id>', methods=['PUT'])
    def update_squad(squad_id):
        body = _json_object()
        if body is None:
            return jsonify(_BAD_BODY), 400
        fields = {'name': body['name']} if 'name' in body else {}
        try:
            with lock():
                edit = _Edit()
                data, err = edit.load()
                if err:
                    return err
                try:
                    new = libathletes.update_squad(data, squad_id, **fields)
                except KeyError:
                    return jsonify(_UNKNOWN_SQUAD), 404
                except ValueError as exc:
                    return _value_error(exc, _SQUAD_ERRORS)
                if new != data:            # an empty or unchanged PUT writes nothing
                    edit.save(new)
                data = new
        except OSError as exc:
            return _save_failed(exc)
        return jsonify({'ok': True, 'id': squad_id, 'name': data['squads'][squad_id]['name']})

    @bp.route('/api/squads/<squad_id>', methods=['DELETE'])
    def delete_squad(squad_id):
        try:
            with lock():
                edit = _Edit()
                data, err = edit.load()
                if err:
                    return err
                existed = squad_id in data['squads']
                data, cleared = libathletes.delete_squad(data, squad_id)
                if existed:                # an unknown id is a no-op: no write
                    edit.save(data)
        except OSError as exc:
            return _save_failed(exc)
        return jsonify({'ok': True, 'cleared': cleared})

    # ---------------------------------------------------------------- matches

    @bp.route('/api/matches/<stem>', methods=['GET'])
    def get_match(stem):
        clean_stem = safe_stem(stem)
        if clean_stem is None:
            return jsonify(_UNKNOWN_VIDEO), 404
        with lock():
            data = libathletes.load(store_path())
        # The effective record: a part reads as its primary's (with part_of and
        # sides_swapped), a primary with parts also lists them; any other record
        # is returned exactly as stored.
        view = libathletes.match_view(data, clean_stem)
        if visible_profile is not None:
            view = _hide_unseen_athletes(view, visible_profile)
        return jsonify(view)

    @bp.route('/api/matches/<stem>', methods=['PUT'])
    def put_match(stem):
        clean_stem = safe_stem(stem)
        if clean_stem is None:
            return jsonify(_UNKNOWN_VIDEO), 404
        record = _json_object()
        if record is None:
            # Absent / unparseable / non-object bodies are rejected, never read
            # as "{}": that would silently delete the record.
            return jsonify(_MATCH_ERRORS['invalid_record']), 400
        primary = record.get('part_of')
        if link_check is not None and isinstance(primary, str):
            # Before validate_match, so nothing tells a writer whether somebody else's match exists.
            verdict = link_check(clean_stem, primary)
            if verdict == 'unknown':
                return jsonify(_UNKNOWN_VIDEO), 404
            if verdict is not None:
                return jsonify(_MATCH_ERRORS['invalid_link']), 400
        try:
            with lock():
                edit = _Edit()
                data, err = edit.load()
                if err:
                    return err
                # The store is needed to check that a referenced athlete (or a
                # link's primary) exists, and what this video already holds.
                clean, code = libathletes.validate_match(record, data, clean_stem)
                if code:
                    return jsonify(_MATCH_ERRORS.get(code, _MATCH_ERRORS['invalid_record'])), 400
                if visible_profile is not None and not all(
                        visible_profile(athlete_id) for athlete_id in libathletes.record_athlete_ids(clean)):
                    return jsonify(_MATCH_ERRORS['unknown_athlete']), 400    # an athlete this writer cannot see
                data = libathletes.set_match(data, clean_stem, clean)
                edit.save(data)
        except OSError as exc:
            return _save_failed(exc)
        return jsonify({'ok': True, 'match': libathletes.match_view(data, clean_stem)})

    app.register_blueprint(bp)
