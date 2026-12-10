"""Insights and jobs routes for the Kestrel telemetry UI.

A Flask Blueprint over ``badminton_analysis.insights`` (per-video sidecars and
the overview aggregation) plus a read-only view of the analysis jobs. It owns no
state: ``app.py`` passes in getters that are resolved on every request, so a test
that re-points ``VIDEOS`` / ``OUTPUTS`` / ``ATHLETES_PATH`` is honoured.

Error bodies are static bilingual strings (``中文 / English``). An exception
text can carry an absolute filesystem path, so nothing from an exception ever
reaches a response; the exception type is printed server-side instead.
"""
import datetime
import json
import math
import os
import re
import time
from pathlib import Path

from flask import Blueprint, jsonify, request

from badminton_analysis.insights import aggregate, sidecar
from badminton_analysis.library import athletes as libathletes
from badminton_analysis.strategy import shots

_UNKNOWN_VIDEO = {'error': '未知的视频 / unknown video'}
_UNKNOWN_ATHLETE = {'error': '未知的运动员 / unknown athlete'}
_UNKNOWN_SQUAD = {'error': '未知的小组 / unknown squad'}
_BAD_RANGE = {'error': '时间范围无效 / invalid range'}
_FAILED = {'error': '服务器内部错误 / internal server error'}

# A stem is a library run when its output directory holds any of these.
RUN_MARKERS = ('detections.jsonl', 'strokes.json', 'strokes.jsonl',
               'technique_summary.json', 'rally_segments.json')
VIDEO_EXTS = ('.mp4', '.mov', '.avi', '.mkv', '.webm')
ACTIVE_STATUSES = ('pending', 'running', 'reencoding', 'paused', 'resuming')
DETACHED_WINDOW_SEC = 600.0
FUTURE_SKEW_SEC = 60.0
_MESSAGE_MAX = 200


def _log_failure(what, exc):
    print(f'{what} failed ({type(exc).__name__})')


def _epoch(value):
    """An epoch-seconds float from a number or an ISO-8601 string, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value == value and abs(value) < 1e12 else None
    if isinstance(value, str):
        try:
            when = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
            if when.tzinfo is None:
                when = when.replace(tzinfo=datetime.timezone.utc)
            return when.timestamp()
        except (ValueError, OverflowError, OSError):
            return None
    return None


def _video_stem(name):
    """``clip.mp4`` -> ``clip``; a name without a video extension is unchanged."""
    name = str(name or '')
    return Path(name).stem if name.lower().endswith(VIDEO_EXTS) else name


_ERROR_PREFIX = re.compile(r'^分析失败 \(exit=\d+\)')
_ERROR_FALLBACK = '分析失败 / analysis failed'
_PATH_TOKEN = re.compile(r'[A-Za-z]:[\\/][^\s]*|(?:/[^\s/]+){2,}')


def _safe_message(text, status):
    """A job message that cannot leak a path.

    An error message carries a log tail that can hold absolute paths, so only
    its ``分析失败 (exit=N)`` prefix survives. Any other message is cut to its
    first line, drive-letter and POSIX path tokens are replaced, then it is
    length-capped.
    """
    text = str(text or '')
    if status == 'error':
        found = _ERROR_PREFIX.match(text)
        return found.group(0) if found else _ERROR_FALLBACK
    first = text.split('\n', 1)[0]
    return _PATH_TOKEN.sub('<path>', first)[:_MESSAGE_MAX]


def _report_message(text):
    """A strategy report job's message: static bilingual reasons only (no log tail), first line."""
    first = str(text or '').split('\n', 1)[0]
    return _PATH_TOKEN.sub('<path>', first)[:_MESSAGE_MAX]


def _int_pct(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value):
        return 0
    return max(0, min(100, int(value)))


def register(app, *, videos, outputs, athletes_path, athletes_lock, jobs, safe_stem,
             visible_stem=None, visible_profile=None, visible_job=None, squads_allowed=None,
             job_access=None):
    """Register the routes on ``app``.

    ``videos()`` / ``outputs()`` return the directories, ``athletes_path()`` the
    store path, ``athletes_lock()`` the lock guarding it, ``jobs()`` the live job
    dict and ``safe_stem(name)`` the validated stem or ``None``. All are called
    per request.

    The optional getters filter the listings to what the signed-in account may see (spec 5.1):
    ``visible_stem(stem)`` / ``visible_profile(id)`` -> bool, ``visible_job(job_id, job)`` -> bool and
    ``squads_allowed()`` -> bool (squads are the owner's). ``None`` (the default, used by the blueprint's
    own unit tests) means no filter; ``app.py`` always passes all four
    (tests/test_auth_listings_wired.py asserts it). ``job_access(job_id, job)`` -> ``'write'`` or ``'read'`` puts
    ``access`` on every job row (the caller's access to the job's match; ``job`` is None for a detached row) so the UI
    hides cancel / pause / resume for a coach's job.
    """
    bp = Blueprint('insights', __name__)

    # ---------------------------------------------------------------- library

    def _video_files():
        """``{stem: path}`` of the library videos (first one wins per stem)."""
        found = {}
        root = Path(videos())
        try:
            entries = sorted(root.iterdir(), key=lambda p: p.name)
        except OSError:
            return found
        for path in entries:
            if path.suffix.lower() in VIDEO_EXTS and path.is_file():
                found.setdefault(path.stem, path)
        return found

    def _run_stems():
        """Names of the output directories that hold a run, sorted."""
        root = Path(outputs())
        stems = []
        try:
            entries = list(root.iterdir())
        except OSError:
            return stems
        for path in entries:
            try:
                if path.name.startswith('.') or safe_stem(path.name) is None:
                    continue
                if visible_stem is not None and not visible_stem(path.name):
                    continue
                if path.is_dir() and any((path / m).is_file() for m in RUN_MARKERS):
                    stems.append(path.name)
            except OSError:
                continue
        return sorted(stems)

    def _compute(stem, video_files):
        return sidecar.compute_video(stem, str(Path(outputs()) / stem),
                                     video_files.get(stem))

    def _running_stems():
        running = set()
        for job_id, job in list((jobs() or {}).items()):
            if not isinstance(job, dict) or job.get('status') not in ACTIVE_STATUSES:
                continue
            name = _video_stem(job.get('video_name'))
            if name:
                running.add(name)
            elif isinstance(job_id, str):
                running.add(job_id[len('posture_'):] if job_id.startswith('posture_')
                            else job_id)
        return frozenset(running)

    def _visible_store(store):
        """The athlete store reduced to what this account sees: its visible profiles and matches (and the
        squads only when the account may see them), so an unseen athlete or squad is unknown to the overview."""
        if visible_profile is None and visible_stem is None:
            return store
        keep_squads = squads_allowed is None or squads_allowed()
        athletes = {}
        for athlete_id, athlete in (store.get('athletes') or {}).items():
            if visible_profile is None or visible_profile(athlete_id):
                athletes[athlete_id] = athlete if keep_squads else {**athlete, 'squad_id': None}
        matches = {stem: record for stem, record in (store.get('matches') or {}).items()
                   if visible_stem is None or visible_stem(stem)}
        return {'squads': dict(store.get('squads') or {}) if keep_squads else {},
                'athletes': athletes, 'matches': matches}

    # --------------------------------------------------------------- insights

    @bp.route('/api/insights/overview', methods=['GET'])
    def insights_overview():
        athlete = request.args.get('athlete') or None
        squad = request.args.get('squad') or None
        range_ = request.args.get('range') or '30d'
        if range_ not in aggregate.RANGES:
            return jsonify(_BAD_RANGE), 400
        try:
            with athletes_lock():
                store = _visible_store(libathletes.load(athletes_path()))
            video_files = _video_files()
            units_source = []
            for stem in _run_stems():
                try:
                    insights = _compute(stem, video_files)
                except Exception as exc:  # compute_video never raises; belt and braces
                    _log_failure('insights for one video', exc)
                    continue
                units_source.append({'stem': stem, 'insights': insights})
            result = aggregate.overview(units_source, store, athlete=athlete,
                                        squad=squad, range_=range_,
                                        running_stems=_running_stems())
        except Exception as exc:
            # aggregate.overview signals its three expected failures by text.
            code = str(exc.args[0]) if exc.args else ''
            if isinstance(exc, LookupError) and code == 'athlete':
                return jsonify(_UNKNOWN_ATHLETE), 404
            if isinstance(exc, LookupError) and code == 'squad':
                return jsonify(_UNKNOWN_SQUAD), 404
            if isinstance(exc, ValueError) and code == 'range':
                return jsonify(_BAD_RANGE), 400
            _log_failure('overview', exc)
            return jsonify(_FAILED), 500
        return jsonify(result)

    @bp.route('/api/insights/video/<stem>', methods=['GET'])
    def insights_video(stem):
        clean = safe_stem(stem)
        if clean is None:
            return jsonify(_UNKNOWN_VIDEO), 404
        try:
            doc = _compute(clean, _video_files())
        except Exception as exc:
            _log_failure('video insights', exc)
            return jsonify(_FAILED), 500
        return jsonify(doc)

    @bp.route('/api/insights/video/<stem>/landings', methods=['GET'])
    def insights_landings(stem):
        clean = safe_stem(stem)
        out_dir = Path(outputs()) / clean if clean is not None else None
        if out_dir is None or not any((out_dir / m).is_file() for m in RUN_MARKERS):
            return jsonify(_UNKNOWN_VIDEO), 404
        try:
            doc = shots.landings_payload(str(out_dir))
            meta = shots.read_json(str(out_dir / 'metadata.json')) or {}
            fmt = 'doubles' if meta.get('match_format') == 'doubles' else 'singles'
        except Exception as exc:
            _log_failure('landings', exc)
            return jsonify(_FAILED), 500
        return jsonify({'stem': clean, 'match_format': fmt, **doc})

    # ------------------------------------------------------------------- jobs

    def _progress_file(save_dir):
        """``(doc|None, mtime|None)`` of ``<save_dir>/progress.json``."""
        path = os.path.join(str(save_dir), 'progress.json')
        try:
            mtime = os.path.getmtime(path)
            with open(path, encoding='utf-8') as fh:
                doc = json.load(fh)
        except (OSError, ValueError, RecursionError):
            try:
                return None, os.path.getmtime(path)
            except OSError:
                return None, None
        return (doc if isinstance(doc, dict) else None), mtime

    def _kind(job_id, stage):
        if str(job_id).startswith('strategy_'):
            return 'strategy'
        if str(job_id) in ('train_strokes', 'relabel_strokes', 'train_rally', 'resegment_rallies'):
            return 'training'
        if str(job_id).startswith('posture_') or 'posture' in str(stage or '').lower():
            return 'posture'
        return 'match'

    def _reason_field(kind, job):
        """A training job's ``reason_code`` ({code, numbers}) for the UI to localise, scalars only.

        A missing number stays ``None`` (JSON null): the UI shows it as "?" instead of a wrong sentence.
        """
        reason = job.get('reason_code') if kind == 'training' else None
        if not isinstance(reason, dict) or not isinstance(reason.get('code'), str):
            return {}
        return {'reason_code': {k: (v[:200] if isinstance(v, str) else v) for k, v in reason.items()
                                if isinstance(k, str) and (v is None or isinstance(v, (str, int, float, bool)))}}

    def _memory_row(order, job_id, job, now):
        video = _video_stem(job.get('video_name') or job_id)
        status = job.get('status')
        stage = job.get('stage')
        kind = _kind(job_id, stage)
        updated = _epoch(job.get('updated'))
        sort_ts = updated
        if sort_ts is None and job.get('save_dir'):
            doc, mtime = _progress_file(job['save_dir'])
            sort_ts = _epoch((doc or {}).get('updated'))
            if sort_ts is None:
                sort_ts = mtime
        if sort_ts is None:
            # No timestamp: a live job is current, a finished one is old.
            sort_ts = now if status in ACTIVE_STATUSES else 0.0
        return (sort_ts, order, {
            'id': str(job_id), 'video': video, 'kind': kind,
            'status': status if isinstance(status, str) else None,
            'stage': stage if isinstance(stage, str) else None,
            'progress': _int_pct(job.get('progress', 0)),
            'message': (_report_message(job.get('message')) if kind in ('strategy', 'training') else
                        _safe_message(job.get('message'),
                                      status if isinstance(status, str) else None)),
            'updated': updated,
            **_reason_field(kind, job),
        })

    def _detached_row(order, path, now):
        doc, mtime = _progress_file(path)
        if doc is None and mtime is None:
            return None
        updated = _epoch((doc or {}).get('updated'))
        if updated is None:
            updated = mtime
        if updated is None or now - updated > DETACHED_WINDOW_SEC \
                or updated - now > FUTURE_SKEW_SEC:
            return None
        doc = doc or {}
        stage = doc.get('stage')
        return (updated, order, {
            'id': path.name, 'video': path.name, 'kind': _kind(path.name, stage),
            'status': 'detached',
            'stage': stage if isinstance(stage, str) else None,
            'progress': _int_pct(doc.get('pct', 0)),
            'message': '', 'updated': updated,
        })

    @bp.route('/api/jobs', methods=['GET'])
    def list_jobs():
        now = time.time()
        rows = []  # (sort_ts, order, row)
        known = set()
        try:
            snapshot = list((jobs() or {}).items())
            root = Path(outputs())
            try:
                entries = sorted(root.iterdir(), key=lambda p: p.name)
            except OSError:
                entries = []
        except Exception as exc:
            _log_failure('job listing', exc)
            return jsonify(_FAILED), 500
        # One bad row degrades only itself, never the whole listing.
        for order, (job_id, job) in enumerate(snapshot):
            if not isinstance(job, dict):
                continue
            known.add(str(job_id))
            known.add(_video_stem(job.get('video_name') or job_id))
            if visible_job is not None and not visible_job(job_id, job):
                continue
            try:
                row = _memory_row(order, job_id, job, now)
                if job_access is not None:
                    row[2]['access'] = job_access(job_id, job)
                rows.append(row)
            except Exception as exc:
                _log_failure('one job row', exc)
        base = len(snapshot)
        for offset, path in enumerate(entries):
            if (path.name in known or 'posture_' + path.name in known
                    or 'strategy_' + path.name in known):
                continue
            try:
                if not path.is_dir():
                    continue
                if visible_stem is not None and not visible_stem(path.name):
                    continue
                row = _detached_row(base + offset, path, now)
            except Exception as exc:
                _log_failure('one detached row', exc)
                continue
            if row is not None:
                if job_access is not None:
                    row[2]['access'] = job_access(path.name, None)
                rows.append(row)
        rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
        return jsonify([r[2] for r in rows])

    app.register_blueprint(bp)
