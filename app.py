#!/usr/bin/env python3
"""Good-Badminton Web 前端"""

import os, sys, json, time, subprocess, glob, shutil, threading
from pathlib import Path
from urllib.parse import quote
from flask import Flask, request, jsonify, send_file, g
from badminton_analysis.data.writer import write_json
from badminton_analysis.training.plan_generator import generate_plan
from badminton_analysis.library import tags as libtags
from badminton_analysis.library import athletes as libathletes
from badminton_analysis.insights.rally import summarise_rally_payload
from badminton_analysis.auth import access as auth_access
from badminton_analysis.auth import profiles as auth_profiles
from badminton_analysis.auth import accounts as auth_accounts
from badminton_analysis.auth import config as auth_config
from badminton_analysis.auth import db as auth_db
from badminton_analysis.auth import deletion as auth_deletion
from badminton_analysis.auth import enforce as auth_enforce
from badminton_analysis.auth import flags as auth_flags
from badminton_analysis.auth import logfilter as auth_logfilter
from badminton_analysis.auth import matches as auth_matches
from badminton_analysis.web import (athletes_routes, auth_routes, insights_routes, job_slots, proc_control,
                                    profiles_routes, rally_labels_routes, rally_model_routes,
                                    stroke_labels_routes, stroke_model_routes, strategy_routes)
from badminton_analysis.strategy import config as strategy_config
from badminton_analysis.strategy import report as strategy_report
from badminton_analysis.storage import preflight as state_preflight
from badminton_analysis.storage import state as state_roots

PROJECT_ROOT = Path(__file__).resolve().parent
# videos/, outputs/ and data/ live under GB_STATE_DIR (default: this checkout); see
# badminton_analysis/storage/state.py and docs/runbooks/nas-storage.md.
STATE_ROOT = state_roots.state_root()
VIDEOS = state_roots.videos_dir()
OUTPUTS = state_roots.outputs_dir()
DATA = state_roots.data_dir()
# Library tags live outside outputs/: /api/delete scope "all" removes
# outputs/<stem> whole, and clearing analysis results must not clear a
# video's labels. data/ is already gitignored.
TAGS_PATH = DATA / 'library_tags.json'
# Flask serves requests on multiple threads; without this lock, two concurrent
# tag writes race load -> mutate -> save and one can silently clobber the
# other. One global lock rather than per-video: rename/delete touch the whole
# file, so a per-stem lock would not prevent the cross-video race.
_TAGS_LOCK = threading.Lock()
# Athletes, squads and match records: the same reasoning as the tags (outside
# outputs/, gitignored), and one lock over every read-modify-write.
ATHLETES_PATH = DATA / 'athletes.json'
_ATHLETES_LOCK = threading.Lock()
# Accounts, sessions and access grants (badminton_analysis/auth/): one SQLite file next to the other
# state. Read through a getter at request time; the schema is created lazily on first use and in
# __main__ after the state preflight, so importing this module never needs the state root.
AUTH_DB_PATH = DATA / 'kestrel.db'
# Owner rally labels (data/rally_labels/<stem>.json): outside outputs/ so a
# re-analysis keeps them; every read-modify-write holds _RALLY_LABELS_LOCK.
RALLY_LABELS_DIR = DATA / 'rally_labels'
_RALLY_LABELS_LOCK = threading.Lock()
# Owner stroke labels (data/stroke_labels/<stem>.json): the same reasoning and locking.
STROKE_LABELS_DIR = DATA / 'stroke_labels'
_STROKE_LABELS_LOCK = threading.Lock()
TEMPLATES = PROJECT_ROOT / 'templates'
WEIGHTS = PROJECT_ROOT / 'weights'

# Best effort only: a dangling junction or an unmounted GB_STATE_DIR must not crash the
# import (tests import app); `python app.py` runs the real check in __main__.
for _state_dir in (VIDEOS, OUTPUTS):
    if not os.path.lexists(_state_dir):
        try:
            _state_dir.mkdir()
        except OSError:
            pass
TEMPLATES.mkdir(exist_ok=True)

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 1024 * 1024 * 1024
auth_routes.register(app)
auth_logfilter.install()   # no live sign-in token in the access log
# Getters, not values: read at request time so a re-pointed ATHLETES_PATH is honoured.
# The listing getters filter what each account sees (spec 5.1); every blueprint that lists or edits per-account
# data gets all of them (tests/test_auth_listings_wired.py). The helpers they call are defined below.
athletes_routes.register(app, store_path=lambda: ATHLETES_PATH,
                         lock=lambda: _ATHLETES_LOCK,
                         safe_stem=lambda name: _safe_stem(name),
                         visible_stem=lambda stem: _stem_visible(stem),
                         visible_profile=lambda profile_id: _profile_visible(profile_id),
                         squads_allowed=lambda: _squads_allowed(),
                         link_check=lambda stem, primary: _link_check(stem, primary),
                         forget_profile=lambda athlete_id: auth_profiles.forget(auth_context.path(), athlete_id))
profiles_routes.register(app, athletes_path=lambda: ATHLETES_PATH,
                         athletes_lock=lambda: _ATHLETES_LOCK,
                         deletion_hooks=lambda: _deletion_hooks())
insights_routes.register(app, videos=lambda: VIDEOS, outputs=lambda: OUTPUTS,
                         athletes_path=lambda: ATHLETES_PATH,
                         athletes_lock=lambda: _ATHLETES_LOCK,
                         jobs=lambda: jobs,
                         safe_stem=lambda name: _safe_stem(name),
                         visible_stem=lambda stem: _stem_visible(stem),
                         visible_profile=lambda profile_id: _profile_visible(profile_id),
                         visible_job=lambda job_id, job: _job_visible(job_id, job),
                         job_access=lambda job_id, job: _job_access(job_id, job),
                         squads_allowed=lambda: _squads_allowed())
rally_labels_routes.register(app, labels_dir=lambda: RALLY_LABELS_DIR,
                             athletes_path=lambda: ATHLETES_PATH, outputs=lambda: OUTPUTS,
                             lock=lambda: _RALLY_LABELS_LOCK,
                             safe_stem=lambda name: _safe_stem(name),
                             job_active=lambda stem: _rally_rebuild_blocked(stem))
stroke_labels_routes.register(app, labels_dir=lambda: STROKE_LABELS_DIR, outputs=lambda: OUTPUTS,
                              lock=lambda: _STROKE_LABELS_LOCK,
                              safe_stem=lambda name: _safe_stem(name),
                              job_active=lambda stem: _stroke_apply_blocked(stem),
                              split_locked=lambda stem: _stroke_split_locked(stem))
strategy_routes.register(app, outputs=lambda: OUTPUTS, athletes_path=lambda: ATHLETES_PATH,
                         athletes_lock=lambda: _ATHLETES_LOCK, jobs=lambda: jobs,
                         queue=lambda stem, focus=None: queue_strategy_job(stem, focus),
                         safe_stem=lambda name: _safe_stem(name),
                         settings_path=lambda: _strategy_settings_path(),
                         position=lambda job_id, job: _queue_position(job_id, job),
                         plan_allowed=lambda: _strategy_plan_allowed())
stroke_model_routes.register(app, status=lambda: _stroke_model_status(),
                             active_job=lambda: _training_job_view(),
                             queue_retrain=lambda: queue_train_strokes(),
                             rollback=lambda: _rollback_stroke_model(),
                             can_rollback=lambda: _can_rollback_stroke_model())
rally_model_routes.register(app, status=lambda: _rally_model_status(),
                            active_job=lambda: _training_job_view(),
                            queue_retrain=lambda: queue_train_rally(),
                            rollback=lambda: _rollback_rally_model())

# ── Who sees what (badminton_analysis/auth/access.py) ─────────────────────
# Per request, cached on ``g``. ``g.account`` is set by the enforcer; without it nothing is visible
# (fail closed). The disk stems are what the legacy-owner fallback may claim: a stem with no row in
# kestrel.db at all (hand-run CLI output) belongs to the owner alone.

def _disk_match_stems():
    stems = set()
    if VIDEOS.is_dir():
        stems.update(p.stem for p in VIDEOS.iterdir()
                     if p.is_file() and p.suffix.lower() in VIDEO_EXTS and not p.name.startswith('.'))
    if OUTPUTS.is_dir():
        stems.update(p.name for p in OUTPUTS.iterdir() if p.is_dir() and not p.name.startswith('.'))
    return stems


def _visible_matches():
    cached = getattr(g, '_visible_matches', None)
    if cached is None:
        account = getattr(g, 'account', None)
        stems = _disk_match_stems() if account is not None and account.is_legacy_owner else set()
        if account is not None and account.is_legacy_owner:
            # No _ATHLETES_LOCK: the route that called us may already hold it (a plain lock), and the store is
            # replaced atomically, so a lock-free read sees a whole file.
            stems |= set(libathletes.load(ATHLETES_PATH)['matches'])
        cached = auth_access.visible_match_ids(auth_context.path(), account, stems)
        g._visible_matches = cached
    return cached


def _visible_profiles():
    cached = getattr(g, '_visible_profiles', None)
    if cached is None:
        account = getattr(g, 'account', None)
        ids = ()
        if account is not None and account.is_legacy_owner:
            ids = list(libathletes.load(ATHLETES_PATH)['athletes'])      # lock-free, see _visible_matches
        cached = auth_access.visible_profile_ids(auth_context.path(), account, ids)
        g._visible_profiles = cached
    return cached


def _stem_visible(stem):
    return _visible_matches().access(stem) is not None


def _profile_visible(profile_id):
    return _visible_profiles().access(profile_id) is not None


def _squads_allowed():
    """Squads are the owner's (admin routes); every other account sees none."""
    account = getattr(g, 'account', None)
    return account is not None and account.can_admin


def _job_visible(job_id, job):
    """A job row or slot is shown to the account that may see its match; training jobs to the admin."""
    account = getattr(g, 'account', None)
    if account is None:
        return False
    if job_id in _TRAINING_JOB_IDS:
        return account.can_admin
    stem = job.get('match_stem') if isinstance(job, dict) else None
    if stem:
        return _stem_visible(stem)
    return account.is_legacy_owner       # a job no route tagged with a match: the owner's, as before


def _job_access(job_id, job):
    """``'write'`` or ``'read'``: what the caller may do to this job (cancel, pause, resume). ``job`` is None for a
    detached row, whose id is the match stem. Only rows the caller already sees are asked."""
    account = getattr(g, 'account', None)
    if account is None:
        return 'read'
    if job_id in _TRAINING_JOB_IDS:
        return 'write' if account.can_admin else 'read'
    stem = job.get('match_stem') if isinstance(job, dict) else (job_id if job is None else None)
    if stem:
        return 'read' if _visible_matches().access(stem) == auth_access.READ else 'write'
    return 'write' if account.is_legacy_owner else 'read'


def _job_match(job_id):
    """The match stem recorded on a job when it was queued (None: unknown job or a training job)."""
    job = jobs.get(job_id)
    stem = job.get('match_stem') if isinstance(job, dict) else None
    return stem if isinstance(stem, str) and stem else None


def _link_check(stem, primary):
    """May this writer link ``stem`` as a part of ``primary``? None, 'unknown' (404) or 'profile' (400)."""
    path = auth_context.path()
    if auth_access.match_access(path, g.account, primary) != auth_access.WRITE:
        return 'unknown'
    if auth_access.match_profile(path, stem) != auth_access.match_profile(path, primary):
        return 'profile'
    return None


def _strategy_plan_allowed():
    """May the signed-in account's plan write a strategy report (the paid-only ``strategy_report`` flag)?"""
    try:
        return auth_flags.is_enabled(auth_context.path(), 'strategy_report', getattr(g, 'account', None))
    except Exception as exc:
        print(f'strategy plan check failed ({type(exc).__name__}); refused')
        return False


def _uploader_may_have_strategy(stem):
    """The strategy report of a finished analysis is written only when its uploader's plan allows it
    (an unregistered stem belongs to the legacy owner). Fails closed."""
    try:
        path = auth_context.path()
        uploader = auth_matches.uploader_id(path, stem)
        account = auth_accounts.get(path, uploader) if uploader else auth_accounts.legacy_owner(path)
        return auth_flags.is_enabled(path, 'strategy_report', account)
    except Exception as exc:
        print(f'strategy plan check for {stem} failed ({type(exc).__name__}); no report queued')
        return False


# ── Job store ────────────────────────────────────────────────────────────
jobs = {}
# Guards check-then-register of a job id (two clicks on the same video must not
# both pass the busy check and start two runs writing the same output folder),
# and every move of a job out of 'pending', so a queue-message update can never
# land on a job that has just started or been cancelled.
_JOBS_LOCK = threading.Lock()
# 'paused': frozen in place, holding no slot. 'resuming': paused and waiting for a slot.
_PAUSED_JOB_STATUSES = ('paused', 'resuming')
_ACTIVE_JOB_STATUSES = ('pending', 'running', 'reencoding') + _PAUSED_JOB_STATUSES
_MODELS_UPDATING = {'error': '模型更新中，该视频的结果正在重新处理，请稍后再试 / the models are updating and this '
                             "video's results are being rewritten; try again when it ends",
                    'reason': 'models_updating'}
_JOB_BUSY = {'error': '该视频已在分析或排队中 / this video is already being analysed or queued'}


def _queue_changed(order):
    """Keep each queued job's message on its current place in line."""
    with _JOBS_LOCK:
        for index, job_id in enumerate(order):
            job = jobs.get(job_id)
            if job is None:
                continue
            if job.get('status') == 'pending':
                job['message'] = f'排队中，第 {index + 1} 位 / queued, #{index + 1} in line'
            elif job.get('status') == 'resuming':
                job['message'] = (f'等待空闲分析位以继续，第 {index + 1} 位 / '
                                  f'waiting for a free slot to resume, #{index + 1} in line')


# At most this many analyses (match or posture) run at once; the rest queue.
_MAX_JOBS, _MAX_JOBS_SOURCE = job_slots.resolve_max_jobs()
_job_slots = job_slots.JobSlots(_MAX_JOBS, on_queue_change=_queue_changed)
print(f'Analysis jobs: up to {_MAX_JOBS} at once ({_MAX_JOBS_SOURCE})')


def _register_job(job_id, job):
    """Store *job* under *job_id* unless a job with that id is still in flight."""
    with _JOBS_LOCK:
        current = jobs.get(job_id)
        if current is not None and current.get('status') in _ACTIVE_JOB_STATUSES:
            return False
        jobs[job_id] = job
        return True


def _fail_job(job, message):
    with _JOBS_LOCK:
        job['status'] = 'error'
        job['stage'] = 'error'
        job['message'] = message


def _mark_running(job, message):
    with _JOBS_LOCK:
        job['status'] = 'running'
        job['message'] = message
        job['updated'] = time.time()


def _start_tracker(job_id, job, track, proc, log_fh, release):
    """Run ``track(proc, log_fh)`` on a thread; the job's slot is freed however it ends.

    The slot is the one in ``job['release']``: a pause frees it early and a resume
    stores the slot it was given, so the tracker frees whichever the job holds last.
    """
    job['release'] = release

    def run():
        try:
            track(proc, log_fh)
        except Exception as exc:
            print(f'job {job_id} tracker failed ({type(exc).__name__})')
            if job.get('status') in _ACTIVE_JOB_STATUSES:
                _fail_job(job, '分析失败 / analysis failed')
        finally:
            # Under the lock, so a resume start either sees the job ended or hands
            # its new slot over before this reads it (no slot is ever leaked).
            with _JOBS_LOCK:
                job['ended'] = True
                last_release = job.get('release', release)
                queued_resume = job.pop('resume_start', None)
                # A frozen job killed from outside: never leave it looking paused.
                if job.get('status') in _PAUSED_JOB_STATUSES:
                    job['status'] = 'error'
                    job['stage'] = 'error'
                    job['message'] = '分析在暂停时中止 / analysis ended while paused'
            if queued_resume is not None:
                # A frozen job killed from outside while waiting to resume.
                _job_slots.cancel(job_id, start=queued_resume)
            last_release()

    try:
        threading.Thread(target=run, daemon=True).start()
    except Exception:
        # Nothing would ever watch the process or free its slot: stop it now.
        try:
            proc.kill()
        except Exception:
            pass
        if log_fh is not None:
            log_fh.close()
        _fail_job(job, '分析无法启动 / analysis could not start')
        raise


def _queue_position(job_id, job):
    return _job_slots.position(job_id) if job.get('status') in ('pending', 'resuming') else None
def _find_venv_python():
    candidates = [
        PROJECT_ROOT / '.venv' / 'Scripts' / 'python.exe',  # Windows
        PROJECT_ROOT / '.venv' / 'bin' / 'python3',          # macOS/Linux
        PROJECT_ROOT / '.venv' / 'bin' / 'python',
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return sys.executable

_venv_python = _find_venv_python()


def _strategy_settings_path():
    """``data/settings.json``, the sibling of the athletes store (optional file)."""
    return Path(ATHLETES_PATH).parent / 'settings.json'


_STRATEGY_FAILURES = {
    'llm_unreachable': '无法连接 LLM 服务 / LLM endpoint unreachable',
    'timeout': 'LLM 超时 / LLM timed out',
}


def _strategy_failure_message(save_dir):
    """The job message for a failed report run, from the reason code it wrote."""
    doc = strategy_report.read_report(save_dir) or {}
    reason = doc.get('reason') if isinstance(doc.get('reason'), dict) else {}
    code = reason.get('code')
    if code == 'model_missing':
        params = reason.get('params') if isinstance(reason.get('params'), dict) else {}
        return f"模型未安装 / model not installed: {params.get('model') or doc.get('model') or ''}".rstrip()
    return _STRATEGY_FAILURES.get(code, '策略报告失败 / strategy report failed')


def queue_strategy_job(stem, focus=None):
    """Queue the strategy report for ``stem``: ``(ok, job_id, queued)``.

    ``ok`` is False when a report job for the stem is already active or its match
    analysis is (the files would be half written). The match job is never touched.
    """
    job_id = 'strategy_' + stem
    save_dir = OUTPUTS / stem
    job = {'status': 'pending', 'progress': 0,
           'message': '等待生成策略报告 / waiting to write the strategy report',
           'video_name': stem, 'match_stem': stem, 'save_dir': str(save_dir), 'stage': 'strategy',
           'kind': 'strategy', 'updated': time.time()}
    with _JOBS_LOCK:  # one check-and-register, so a match run cannot start in between
        current = jobs.get(job_id)
        if ((jobs.get(stem) or {}).get('status') in _ACTIVE_JOB_STATUSES
                or (current or {}).get('status') in _ACTIVE_JOB_STATUSES):
            return False, job_id, False
        jobs[job_id] = job
    cmd = [_venv_python, 'main_strategy.py', str(save_dir), '--athletes', str(ATHLETES_PATH),
           '--settings', str(_strategy_settings_path())]
    if focus:
        cmd += ['--focus', focus]

    def start(release):
        with _JOBS_LOCK:
            match_active = (jobs.get(stem) or {}).get('status') in _ACTIVE_JOB_STATUSES
            if match_active:  # re-analysis began while this report waited: files are changing
                job['status'] = job['stage'] = 'cancelled'
                job['message'] = '分析进行中，策略报告已取消 / analysis running, strategy report cancelled'
                job['updated'] = time.time()
        if match_active:
            release()
            return
        log_fh = None
        try:
            log_fh = open(os.path.join(str(save_dir), 'strategy.log'), 'w', encoding='utf-8')
            proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT, text=True,
                                    cwd=str(PROJECT_ROOT), env=os.environ.copy())
        except Exception:
            if log_fh is not None:
                log_fh.close()
            _fail_job(job, '策略报告无法启动 / strategy report could not start')
            raise
        job['proc'] = proc
        _mark_running(job, '正在生成策略报告... / writing the strategy report...')
        _start_tracker(job_id, job, track, proc, log_fh, release)

    def track(proc, log_fh):
        proc.wait()
        try:
            log_fh.close()
        except Exception:
            pass
        with _JOBS_LOCK:
            if proc.returncode == 0:
                job['status'], job['stage'], job['progress'] = 'completed', 'done', 100
                job['message'] = '策略报告已生成 / strategy report ready'
            else:
                job['status'], job['stage'] = 'error', 'error'
                job['message'] = _strategy_failure_message(save_dir)
            job['updated'] = time.time()
            rerun = job.get('rerun')
        if rerun:  # the match was re-analysed while this report ran: write a fresh one
            queue_strategy_job(stem)

    queued = not _job_slots.submit(job_id, start)
    return True, job_id, queued


def _after_match_completed(stem):
    """Apply the owner's stroke labels, then queue the strategy report. Never raises."""
    _apply_stroke_labels_to(stem)
    try:
        if (strategy_config.load_config(_strategy_settings_path()).enabled
                and _uploader_may_have_strategy(stem)):
            job_id = 'strategy_' + stem
            current = jobs.get(job_id) or {}
            if current.get('status') == 'pending' and _job_slots.cancel(job_id):
                with _JOBS_LOCK:
                    current['status'] = current['stage'] = 'cancelled'
                    current['message'] = ''
                    current['updated'] = time.time()
            elif current.get('status') in ('pending', 'running'):
                current['rerun'] = True          # its tracker queues a fresh one at the end
                return
            queue_strategy_job(stem)
    except Exception as exc:
        print(f'strategy report not queued for {stem} ({type(exc).__name__})')


# ── Stroke model: retrain / relabel jobs (spec 2026-10-28 section 6) ─────────
# One training job at a time across all four ids. The relabel-like ones rewrite results in place:
# label saves wait for them (see ``_settle_relabel``). The promote-like ones swap model files.
_TRAINING_JOB_IDS = ('train_strokes', 'relabel_strokes', 'train_rally', 'resegment_rallies')
_RELABEL_JOB_IDS = ('relabel_strokes', 'resegment_rallies')
_PROMOTE_JOB_IDS = ('train_strokes', 'train_rally')
_STROKE_MODEL_LOCK = threading.Lock()
_stroke_model_cache = {'key': None, 'value': None}
_RALLY_MODEL_LOCK = threading.Lock()
_rally_model_cache = {'key': None, 'value': None}


def _stroke_split_locked(stem):
    """The train/test split is frozen once a run used the video, and while a training run is going."""
    from badminton_analysis.stroke import model_eval
    if (jobs.get('train_strokes') or {}).get('status') in _ACTIVE_JOB_STATUSES:
        return True
    return model_eval.split_locked(stem, WEIGHTS)


def _relabel_job_active():
    return any((jobs.get(i) or {}).get('status') in _ACTIVE_JOB_STATUSES for i in _RELABEL_JOB_IDS)


def _resegment_job_active():
    return (jobs.get('resegment_rallies') or {}).get('status') in _ACTIVE_JOB_STATUSES


# Stems whose rally-label save skipped its outcomes rebuild because a re-segment job was active (guarded
# by ``_RALLY_LABELS_LOCK``); the job rebuilds exactly these when it ends or is cancelled.
_skipped_rally_stems = set()


def _rally_rebuild_blocked(stem):
    """True when a rally-label save must not rebuild outcomes now (caller holds ``_RALLY_LABELS_LOCK``)."""
    if _match_job_active(stem):
        return True
    if _resegment_job_active():
        _skipped_rally_stems.add(stem)
        return True
    return False


def _rebuild_skipped_rally_outcomes():
    """Rebuild the outcomes of the label saves that waited for the re-segment job (caller holds ``_RALLY_LABELS_LOCK``)."""
    from badminton_analysis.outcomes import build as outcomes_build
    stems = sorted(_skipped_rally_stems)
    _skipped_rally_stems.clear()
    for stem in stems:
        if _match_job_active(stem):
            continue
        try:
            outcomes_build.rebuild_match(OUTPUTS, stem, RALLY_LABELS_DIR, ATHLETES_PATH)
        except Exception as exc:
            print(f'rally outcomes not rebuilt for {stem} ({type(exc).__name__})')


def _apply_stroke_labels_to(stem):
    """Apply the owner's labels to ``outputs/<stem>`` and re-score its posture reports. Never raises."""
    try:
        from badminton_analysis.stroke import owner_labels, relabel
        with _STROKE_LABELS_LOCK:
            if owner_labels.apply_to_result(OUTPUTS / stem, STROKE_LABELS_DIR, stem)['applied']:
                relabel.rescore_reports(OUTPUTS / stem)
    except Exception as exc:
        print(f'owner stroke labels not applied for {stem} ({type(exc).__name__})')


# Stems whose label save skipped its apply because a relabel job was active (guarded by
# ``_STROKE_LABELS_LOCK``); the job re-applies exactly these when it ends or is cancelled.
_skipped_stroke_stems = set()
# Stems of the result dirs the running relabel child was given (guarded by ``_STROKE_LABELS_LOCK``);
# a cancelled or failed child may have written the model-only strokes.json and died before applying.
_relabel_job_stems = set()
# The next re-segment job must rebuild every result's outcomes (the decoder changed, or a model was rolled back):
# set when it is asked for, handed to the child by ``_resegment_command`` and given back if the child did
# not finish. ``_resegment_cmd_rebuild_all`` is what the running child was given (``_STROKE_LABELS_LOCK``).
_resegment_rebuild_all = False
_resegment_cmd_rebuild_all = False
_REBUILD_PENDING_NAME = '.rally-rebuild-pending'   # in ``weights/``: a restart still honours a rebuild-all wish
_rebuild_auto_retried = False                      # the last re-queue after a failed child (no endless retry)


def _persist_rebuild_pending(on):
    path = Path(WEIGHTS) / _REBUILD_PENDING_NAME
    try:
        if on:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('', encoding='utf-8')
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def _requeue_pending_rebuild(failed=False):
    """Queue a rebuild-all that an interrupted child left unfinished, when no training job is active.

    After a failed child it is queued once; if that one fails too the wish stays on disk and in memory
    for the next job or restart. A cancel never calls this: the owner stopped it.
    """
    global _rebuild_auto_retried
    with _STROKE_LABELS_LOCK:
        if not _resegment_rebuild_all or (failed and _rebuild_auto_retried):
            return
    ok = queue_resegment_rallies(rebuild_all=True)[0]
    if ok and failed:
        _rebuild_auto_retried = True


def _recover_resegment_at_startup():
    """Repair the results a killed re-segment left half written, then re-queue a pending rebuild-all."""
    global _resegment_rebuild_all
    try:
        stems = [p.name for p in Path(OUTPUTS).iterdir()
                 if p.is_dir() and (p / '.resegment-pending.json').is_file()]
    except OSError:
        stems = []
    if stems:
        with _STROKE_LABELS_LOCK:
            with _RALLY_LABELS_LOCK:
                _repair_resegmented(set(stems))
    if (Path(WEIGHTS) / _REBUILD_PENDING_NAME).is_file():
        with _STROKE_LABELS_LOCK:
            _resegment_rebuild_all = True
        _requeue_pending_rebuild()


def _models_updating(stem):
    """True while a relabel / re-segment child is rewriting this result (caller holds ``_STROKE_LABELS_LOCK``)."""
    return stem in _relabel_job_stems and _relabel_job_active()


def _restore_rebuild_all():
    """An interrupted re-segment child did not rebuild everything: ask for it again (caller holds the lock)."""
    global _resegment_rebuild_all
    if _resegment_cmd_rebuild_all:
        _resegment_rebuild_all = True
        _persist_rebuild_pending(True)


def _repair_resegmented(stems):
    """Make the results a cancelled or failed re-segment child was given consistent (caller holds the locks).

    The child writes ``rally_segments.json`` then ``hits.json`` per result and may die between them or
    before rebuilding the outcomes: hit ids are recomputed from the segments on disk, outcomes rebuilt,
    stroke labels re-applied. Results with an active match analysis are left to it. Never raises.
    """
    dirs = [OUTPUTS / stem for stem in sorted(stems) if not _match_job_active(stem)]
    if not dirs:
        return
    try:
        from badminton_analysis.outcomes import resegment
        out = resegment.repair(dirs, WEIGHTS, RALLY_LABELS_DIR, STROKE_LABELS_DIR, ATHLETES_PATH)
        for failure in out['failed']:
            print(f"re-segment repair failed for {failure['stem']}: {failure['error']}")
    except Exception as exc:
        print(f're-segment repair failed ({type(exc).__name__})')


def _stroke_apply_blocked(stem):
    """True when a label save must not apply now (caller holds ``_STROKE_LABELS_LOCK``)."""
    if _match_job_active(stem):
        return True
    if _relabel_job_active():
        _skipped_stroke_stems.add(stem)
        return True
    return False


def _reapply_owner_stroke_labels(include_job_stems=False):
    """Re-apply the labels whose save was skipped during the relabel job (caller holds ``_STROKE_LABELS_LOCK``).

    With ``include_job_stems`` (the job was cancelled or failed) every result dir the child was given
    is re-applied too: applying is idempotent. Results with an active match analysis are left to it.
    """
    from badminton_analysis.stroke import owner_labels, relabel
    stems = set(_skipped_stroke_stems)
    if include_job_stems:
        stems |= _relabel_job_stems
    stems = sorted(stems)
    _skipped_stroke_stems.clear()
    _relabel_job_stems.clear()
    for stem in stems:
        if _match_job_active(stem):
            continue
        try:
            if owner_labels.apply_to_result(OUTPUTS / stem, STROKE_LABELS_DIR, stem)['applied']:
                relabel.rescore_reports(OUTPUTS / stem)
        except Exception as exc:
            print(f'owner stroke labels not re-applied for {stem} ({type(exc).__name__})')


def _log_has_line(path, text):
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            return any(line.strip() == text for line in fh)
    except (OSError, TypeError):
        return False


def _delete_partial_candidates(pattern='stroke-classifier-*'):
    for path in Path(WEIGHTS, 'candidates').glob(pattern):
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass


def _settle_relabel(set_status, interrupted=False, resegment=False):
    """End a relabel or re-segment job: re-apply the labels saved during it, then flip its status.

    The flip happens inside the same lock hold (LABELS then JOBS), so a save either lands before
    this (and is applied here) or sees the job finished (and applies itself). An ``interrupted`` job
    (cancelled, or the child exited non-zero) may have died between writing a model-only
    strokes.json and applying the labels, so every result it was given is re-applied. An interrupted
    re-segment job also gets its results repaired first (hit ids, outcomes; see ``_repair_resegmented``).
    """
    with _STROKE_LABELS_LOCK:
        if interrupted and resegment:
            _restore_rebuild_all()
            with _RALLY_LABELS_LOCK:
                _repair_resegmented(set(_relabel_job_stems))
        _reapply_owner_stroke_labels(include_job_stems=interrupted)
        with _RALLY_LABELS_LOCK:
            _rebuild_skipped_rally_outcomes()
            with _JOBS_LOCK:
                set_status()


def _training_cancelled(job_id, job):
    """Finish a training job that was cancelled while running: no decision, no relabel, no leftovers."""
    def flip():
        job['status'], job['stage'], job['progress'] = 'cancelled', 'cancelled', 0
        job['message'] = ''
        job['updated'] = time.time()
        job.pop('rerun', None)

    if job_id in _RELABEL_JOB_IDS:
        _settle_relabel(flip, interrupted=True, resegment=job_id == 'resegment_rallies')   # labels saved while it ran are applied before it counts as over
    else:
        with _JOBS_LOCK:
            flip()
    if job_id in _PROMOTE_JOB_IDS:
        _delete_partial_candidates('stroke-classifier-*' if job_id == 'train_strokes' else 'rally-*')
    _invalidate_stroke_model()
    _invalidate_rally_model()


def _cancel_running_training(job_id, job):
    """Stop a running train / relabel job's process tree (spec 2026-10-28 section 6)."""
    from badminton_analysis.stroke import retrain
    with _JOBS_LOCK:
        proc = job.get('proc')
        if job.get('status') != 'running' or proc is None or proc.poll() is not None:
            return jsonify({'error': '任务不在运行中 / job is not running'}), 409
        if job.get('cancel_requested'):
            return jsonify({'ok': True})
        # once the new model is being swapped in, a kill could land between the two os.replace calls
        if job_id in _PROMOTE_JOB_IDS and _log_has_line(job.get('log_path'), retrain.PROMOTE_PHASE):
            return jsonify({'error': '正在保存新模型，现在不能取消 / the new model is being saved; '
                                     'it cannot be cancelled now', 'reason': 'promoting'}), 409
        job['cancel_requested'] = True
        job['message'] = '正在取消 / cancelling'
        pid = proc.pid
        log_path = job.get('log_path')

    def promoting():
        return job_id in _PROMOTE_JOB_IDS and _log_has_line(log_path, retrain.PROMOTE_PHASE)

    killed = True
    try:
        killed = proc_control.kill_tree(pid, should_abort=promoting)
    except Exception as exc:
        print(f'job {job_id} could not be killed ({type(exc).__name__})')
    if killed is False:      # the swap began after the first check: let it finish
        with _JOBS_LOCK:
            job.pop('cancel_requested', None)
            job['message'] = '训练中 / training'
        return jsonify({'error': '正在保存新模型，现在不能取消 / the new model is being saved; '
                                 'it cannot be cancelled now', 'reason': 'promoting'}), 409
    return jsonify({'ok': True})


def _mtime_size(path):
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _stroke_model_key():
    """What the card depends on: live weights (mtime+size), history file mtime, newest label file."""
    labels = [m for m in (_mtime_size(p) for p in Path(STROKE_LABELS_DIR).glob('*.json')) if m]
    return (_mtime_size(Path(WEIGHTS) / 'stroke-classifier.pt'),
            _mtime_size(Path(WEIGHTS) / 'stroke-model-history.json'),
            max((m[0] for m in labels), default=None), len(labels))


def _training_job_active():
    return any((jobs.get(i) or {}).get('status') in _ACTIVE_JOB_STATUSES for i in _TRAINING_JOB_IDS)


def _training_job_view():
    """The active training/relabel job as ``{id, status, message, progress}``, else None."""
    for job_id in _TRAINING_JOB_IDS:
        job = jobs.get(job_id) or {}
        if job.get('status') in _ACTIVE_JOB_STATUSES:
            return {'id': job_id, 'status': job.get('status'), 'message': job.get('message', ''),
                    'progress': job.get('progress', 0), 'reason_code': job.get('reason_code')}
    return None


def _invalidate_stroke_model():
    with _STROKE_MODEL_LOCK:
        _stroke_model_cache['key'] = None


def _stroke_model_status():
    """``model_eval.status`` (scores the live model with torch), recomputed only when its key changed.

    While a training job runs nothing is computed: the cached value (or a history-only stub).
    """
    from badminton_analysis.stroke import model_eval
    with _STROKE_MODEL_LOCK:
        if _training_job_active():
            if _stroke_model_cache['value'] is not None:
                return _stroke_model_cache['value']
            return {'live': None, 'counts': None, 'can_retrain': False, 'missing': [],
                    'history': model_eval.history(WEIGHTS), 'pending': True}
        key = _stroke_model_key()
        if _stroke_model_cache['key'] != key or _stroke_model_cache['value'] is None:
            _stroke_model_cache['value'] = model_eval.status(STROKE_LABELS_DIR, OUTPUTS, WEIGHTS)
            _stroke_model_cache['key'] = key
        return _stroke_model_cache['value']


def _queue_training_job(job_id, message, cmd, log_path, finish, video_name='stroke-classifier', stage='training'):
    """Register and queue one child-process job of kind ``training``: ``(ok, job_id, queued)``.

    ``finish(job, returncode)`` runs after the child exits (job lock not held) and sets
    the final message/status; ``cmd`` may be a callable returning the command at start time
    (None = nothing to do). Only one training/relabel job is active at a time; asking for a
    relabel or re-segment while one is waiting or running makes it run once more when it ends.
    """
    job = {'status': 'pending', 'progress': 0, 'message': message, 'video_name': video_name,
           'stage': stage, 'kind': 'training', 'log_path': str(log_path), 'updated': time.time()}
    with _JOBS_LOCK:
        if _training_job_active():
            current = jobs.get(job_id) or {}
            if current.get('status') in ('pending', 'running'):
                current['rerun'] = True
            return False, job_id, False
        jobs[job_id] = job

    def start(release):
        try:
            argv = cmd() if callable(cmd) else cmd
            if argv is None:
                def done():
                    job['status'], job['stage'], job['progress'] = 'completed', 'done', 100
                    job['message'] = ('无需重新分段 / nothing to re-segment' if job_id == 'resegment_rallies'
                                      else '无需重新标注 / nothing to relabel')
                    job['updated'] = time.time()
                    job['ended'] = True

                if job_id in _RELABEL_JOB_IDS:
                    _settle_relabel(done)       # a save while it was queued skipped its apply
                else:
                    with _JOBS_LOCK:
                        done()
                release()
                return
            os.makedirs(os.path.dirname(str(log_path)), exist_ok=True)
            log_fh = open(str(log_path), 'w', encoding='utf-8')
            try:
                proc = subprocess.Popen(argv, stdout=log_fh, stderr=subprocess.STDOUT, text=True,
                                        cwd=str(PROJECT_ROOT), env=os.environ.copy())
            except Exception:
                log_fh.close()
                raise
        except Exception:
            _fail_job(job, '任务无法启动 / job could not start')
            release()
            raise
        job['proc'] = proc
        _mark_running(job, message)
        _start_tracker(job_id, job, track, proc, log_fh, release)

    def track(proc, log_fh):
        proc.wait()
        try:
            log_fh.close()
        except Exception:
            pass
        if job.get('cancel_requested') and job_id in _PROMOTE_JOB_IDS:
            from badminton_analysis.stroke import retrain
            if _log_has_line(log_path, retrain.PROMOTE_PHASE):
                # the child reached the swap and exited before the cancel could be withdrawn: it is not a cancel
                with _JOBS_LOCK:
                    job.pop('cancel_requested', None)
        if job.get('cancel_requested'):
            _training_cancelled(job_id, job)
            return
        try:
            finish(job, proc.returncode)
        finally:
            with _JOBS_LOCK:
                job['updated'] = time.time()
        if job.get('rerun') and job_id == 'relabel_strokes':
            queue_relabel_strokes()
        elif job.get('rerun') and job_id == 'resegment_rallies':
            queue_resegment_rallies()
        _requeue_pending_rebuild(failed=job_id == 'resegment_rallies' and proc.returncode != 0)

    queued = not _job_slots.submit(job_id, start)
    return True, job_id, queued


def _last_json_line(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            lines = [ln.strip() for ln in fh if ln.strip().startswith('{')]
        return json.loads(lines[-1]) if lines else None
    except (OSError, ValueError):
        return None


def queue_train_strokes():
    """Queue the stroke-classifier retrain: ``(ok, job_id, queued)``."""
    log_path = Path(WEIGHTS) / 'candidates' / 'train.log'
    cmd = [_venv_python, '-m', 'badminton_analysis.stroke.retrain',
           '--labels-dir', str(STROKE_LABELS_DIR), '--results-dir', str(OUTPUTS),
           '--weights-dir', str(WEIGHTS), '--project-root', str(PROJECT_ROOT)]

    def finish(job, code):
        from badminton_analysis.stroke import model_eval
        result = _last_json_line(log_path)
        _invalidate_stroke_model()
        reason = result.get('reason') if isinstance(result, dict) else None
        coded = isinstance(reason, dict) and isinstance(reason.get('code'), str)
        # a coded reason is rendered by the UI in its own language; plain text keeps the English why
        why = '' if coded or not reason else model_eval.describe(reason)[:120]
        with _JOBS_LOCK:
            if coded:
                job['reason_code'] = reason
            if not isinstance(result, dict):
                job['status'], job['stage'] = 'error', 'error'
                job['message'] = ('训练失败 / training failed' if code != 0
                                  else '训练结果不可读 / training result unreadable')
            elif code != 0 and not result.get('kept'):
                job['status'], job['stage'] = 'error', 'error'
                job['message'] = '训练失败 / training failed' + (': ' + why if why else '')
            else:
                job['status'], job['stage'], job['progress'] = 'completed', 'done', 100
                if result.get('kept'):
                    job['message'] = '新模型已采用 / new stroke model kept'
                else:
                    job['message'] = '新模型未采用 / candidate rejected' + (': ' + why if why else '')
        if isinstance(result, dict) and result.get('kept'):
            queue_relabel_strokes()

    return _queue_training_job('train_strokes', '等待训练笔画模型 / waiting to train the stroke model',
                               cmd, log_path, finish)


def _relabel_command():
    dirs = []
    try:
        entries = sorted(Path(OUTPUTS).iterdir(), key=lambda p: p.name)
    except OSError:
        entries = []
    for path in entries:
        if path.is_dir() and (path / 'strokes.json').is_file() and not _match_job_active(path.name):
            dirs.append(str(path))
    with _STROKE_LABELS_LOCK:
        _relabel_job_stems.clear()
        _relabel_job_stems.update(Path(d).name for d in dirs)
    if not dirs:
        return None
    return [_venv_python, '-m', 'badminton_analysis.stroke.relabel',
            '--weights', str(Path(WEIGHTS) / 'stroke-classifier.pt'),
            '--labels-dir', str(STROKE_LABELS_DIR)] + dirs


def queue_relabel_strokes():
    """Queue relabel + apply over every result with strokes.json (skips active matches)."""
    def finish(job, code):
        # Labels saved while the child ran skipped their own apply (the child may already have passed
        # that result): apply those again, then flip the status (see _settle_relabel).
        def flip():
            if code == 0:
                job['status'], job['stage'], job['progress'] = 'completed', 'done', 100
                job['message'] = '已重新标注 / results relabelled'
            else:
                job['status'], job['stage'] = 'error', 'error'
                job['message'] = '重新标注失败 / relabel failed'

        _settle_relabel(flip, interrupted=code != 0)

    return _queue_training_job('relabel_strokes', '等待重新标注 / waiting to relabel',
                               _relabel_command, Path(WEIGHTS) / 'candidates' / 'relabel.log', finish)


# -- Rally models: retrain / re-segment jobs (rally-winner-learning spec section 7) ----------

def _rally_model_key():
    """What the card depends on: live model files and history (mtime+size), the label files, the result dirs."""
    labels = [m for m in (_mtime_size(p) for p in Path(RALLY_LABELS_DIR).glob('*.json')) if m]
    hits = [_mtime_size(Path(OUTPUTS) / p.stem / 'hits.json') for p in Path(RALLY_LABELS_DIR).glob('*.json')]
    return (_mtime_size(Path(WEIGHTS) / 'rally-segmenter.json'), _mtime_size(Path(WEIGHTS) / 'rally-decoder.json'),
            _mtime_size(Path(WEIGHTS) / 'rally-model-history.json'),
            max((m[0] for m in labels), default=None), len(labels), tuple(hits),
            _mtime_size(ATHLETES_PATH))


def _invalidate_rally_model():
    with _RALLY_MODEL_LOCK:
        _rally_model_cache['key'] = None


def _rally_model_status():
    """``outcomes.model_eval.status``, recomputed only when its key changed; a stub while a training job runs."""
    from badminton_analysis.outcomes import model_eval as rally_eval
    with _RALLY_MODEL_LOCK:
        if _training_job_active():
            if _rally_model_cache['value'] is not None:
                return _rally_model_cache['value']
            return {'live': None, 'counts': None, 'can_retrain': False, 'missing': [],
                    'history': rally_eval.history(WEIGHTS), 'pending': True}
        key = _rally_model_key()
        if _rally_model_cache['key'] != key or _rally_model_cache['value'] is None:
            _rally_model_cache['value'] = rally_eval.status(RALLY_LABELS_DIR, OUTPUTS, WEIGHTS, athletes_path=ATHLETES_PATH)
            _rally_model_cache['key'] = key
        return _rally_model_cache['value']


def queue_train_rally():
    """Queue the rally-model retrain (measure leave-one-match-out, keep or reject): ``(ok, job_id, queued)``."""
    log_path = Path(WEIGHTS) / 'candidates' / 'train-rally.log'
    cmd = [_venv_python, '-m', 'badminton_analysis.outcomes.retrain',
           '--labels-dir', str(RALLY_LABELS_DIR), '--results-dir', str(OUTPUTS),
           '--athletes', str(ATHLETES_PATH), '--weights-dir', str(WEIGHTS)]

    def finish(job, code):
        result = _last_json_line(log_path)
        _invalidate_rally_model()
        models = {name: result.get(name) for name in ('segmenter', 'decoder')} if isinstance(result, dict) else {}
        models = {n: m for n, m in models.items() if isinstance(m, dict)}
        kept = [n for n, m in models.items() if m.get('kept')]
        rejected = [n for n, m in models.items() if not m.get('kept')]
        reason = models[rejected[0]].get('reason') if rejected else None
        coded = isinstance(reason, dict) and isinstance(reason.get('code'), str)
        with _JOBS_LOCK:
            if coded:
                job['reason_code'] = dict(reason, model=rejected[0])
            if not models:
                job['status'], job['stage'] = 'error', 'error'
                job['message'] = ('训练失败 / training failed' if code != 0
                                  else '训练结果不可读 / training result unreadable')
            elif code != 0 and not kept:
                job['status'], job['stage'] = 'error', 'error'
                job['message'] = '训练失败 / training failed'
            else:
                job['status'], job['stage'], job['progress'] = 'completed', 'done', 100
                if len(kept) == len(models):
                    job['message'] = '新回合模型已采用 / new rally models kept'
                elif kept:
                    job['message'] = '已采用一个回合模型 / one rally model kept'
                else:
                    job['message'] = '回合模型未采用 / rally models not kept'
        if kept:
            # a kept decoder alone changes no segment, yet every outcome must be rebuilt with it
            queue_resegment_rallies(rebuild_all='decoder' in kept)

    return _queue_training_job('train_rally', '等待训练回合模型 / waiting to train the rally models',
                               cmd, log_path, finish, video_name='rally-models', stage='rally_training')


def _resegment_command():
    try:
        entries = sorted(Path(OUTPUTS).iterdir(), key=lambda p: p.name)
    except OSError:
        entries = []
    candidates = [path for path in entries
                  if path.is_dir() and (path / 'hits.json').is_file() and (path / 'detections.jsonl').is_file()]
    global _resegment_rebuild_all, _resegment_cmd_rebuild_all
    with _STROKE_LABELS_LOCK:          # the filter and the publish are one step next to /api/analyze's register
        dirs = [str(path) for path in candidates if not _match_job_active(path.name)]
        _relabel_job_stems.clear()
        _relabel_job_stems.update(Path(d).name for d in dirs)
        _resegment_cmd_rebuild_all, _resegment_rebuild_all = _resegment_rebuild_all, False
        rebuild_all = _resegment_cmd_rebuild_all
    if not dirs:
        _resegment_cmd_rebuild_all = False
        if rebuild_all:
            _persist_rebuild_pending(False)      # nothing to rebuild
        return None
    return ([_venv_python, '-m', 'badminton_analysis.outcomes.resegment',
             '--weights-dir', str(WEIGHTS), '--labels-dir', str(RALLY_LABELS_DIR),
             '--stroke-labels-dir', str(STROKE_LABELS_DIR), '--athletes', str(ATHLETES_PATH)]
            + (['--rebuild-all'] if rebuild_all else []) + dirs)


def queue_resegment_rallies(rebuild_all=False):
    """Queue the re-segmenting of every result with hits + detections (skips active matches).

    ``rebuild_all``: also rebuild the outcomes of results whose segments do not change (the decoder
    changed). The wish survives a busy answer, a rerun and an interrupted child."""
    global _resegment_rebuild_all
    if rebuild_all:
        with _STROKE_LABELS_LOCK:
            _resegment_rebuild_all = True
        _persist_rebuild_pending(True)

    def finish(job, code):
        # Label saves that waited for the child are applied / rebuilt now, then the status flips
        # (see _settle_relabel); a failed child may have died between two files of one result.
        def flip():
            if code == 0:
                job['status'], job['stage'], job['progress'] = 'completed', 'done', 100
                job['message'] = '已重新分段 / rallies re-segmented'
            else:
                job['status'], job['stage'] = 'error', 'error'
                job['message'] = '重新分段失败 / re-segmenting failed'

        global _rebuild_auto_retried
        _invalidate_rally_model()
        _settle_relabel(flip, interrupted=code != 0, resegment=True)
        if code == 0:
            _rebuild_auto_retried = False
            with _STROKE_LABELS_LOCK:
                if not _resegment_rebuild_all:
                    _persist_rebuild_pending(False)      # every outcome was rebuilt

    return _queue_training_job('resegment_rallies', '等待重新分段 / waiting to re-segment',
                               _resegment_command, Path(WEIGHTS) / 'candidates' / 'resegment.log', finish,
                               video_name='rally-models', stage='rally_resegment')


def _rollback_rally_model():
    """``'busy' | 'none' | 'ok'``; on ok the re-segment job is queued."""
    from badminton_analysis.outcomes import model_eval as rally_eval
    with _RALLY_MODEL_LOCK:
        if _training_job_active():
            return 'busy'
        points = sum(n for _s, _d, n in rally_eval.scan(RALLY_LABELS_DIR, OUTPUTS)[0])
        try:
            done = rally_eval.rollback(WEIGHTS, points=points)
        except rally_eval.store.SwapInProgress:      # another process (an orphaned retrain) is swapping
            return 'busy'
        _rally_model_cache['key'] = None
    if not done:
        return 'none'
    queue_resegment_rallies(rebuild_all=True)        # which of the two files rolled back is not known here
    return 'ok'


def _can_rollback_stroke_model():
    from badminton_analysis.stroke import model_eval
    return model_eval.can_rollback(WEIGHTS)


def _rollback_stroke_model():
    """``'busy' | 'none' | 'ok'``; on ok the relabel job is queued."""
    from badminton_analysis.stroke import model_eval
    with _STROKE_MODEL_LOCK:
        if _training_job_active():
            return 'busy'
        try:
            done = model_eval.rollback(WEIGHTS, train_labels=model_eval.train_count(STROKE_LABELS_DIR))
        except model_eval.SwapInProgress:      # another process (an orphaned retrain) is swapping
            return 'busy'
        _stroke_model_cache['key'] = None
    if not done:
        return 'none'
    queue_relabel_strokes()
    return 'ok'


def _parse_progress_line(line):
    """Parse 'PROGRESS <pct> <stage>' emitted by a worker. None if not a progress line."""
    parts = line.strip().split()
    if len(parts) == 3 and parts[0] == "PROGRESS":
        try:
            return int(parts[1]), parts[2]
        except ValueError:
            return None
    return None


def _rep_clip_window(contact_frame, fps, padding=1.5):
    """Seconds window (start, duration) around a rep's contact frame, start clamped to 0."""
    if not fps or fps <= 0:
        fps = 30.0
    center = (contact_frame or 0) / fps
    start = max(0.0, center - padding)
    return round(start, 3), round(padding * 2, 3)


_DELETE_SCOPES = ('match', 'posture', 'clips', 'reports', 'all')


def _safe_stem(video_name):
    """Validated video stem for delete operations. None if malformed or unknown."""
    if not video_name or not isinstance(video_name, str):
        return None
    if '/' in video_name or '\\' in video_name or '..' in video_name:
        return None
    if video_name != video_name.strip():
        return None
    if Path(video_name).name != video_name:
        return None
    if (OUTPUTS / video_name).is_dir():
        return video_name
    if VIDEOS.exists() and any(p.is_file() and p.stem == video_name for p in VIDEOS.iterdir()):
        return video_name
    return None


def _same_name(a, b, ci):
    return a.lower() == b.lower() if ci else a == b


def _delete_groups(stem, scope, ci=False):
    """Disjoint (key, [paths]) groups a delete scope removes. Paths are files or dirs.

    ``ci=True`` (delete my data) matches the video, the template and the outputs folder ignoring case, since a
    match id is unique ignoring case (schema v4) and a file may carry another spelling of it; ``/api/delete``
    keeps the exact match."""
    out = OUTPUTS / stem
    if ci and OUTPUTS.is_dir() and not out.is_dir():
        for cand in OUTPUTS.iterdir():
            if cand.is_dir() and cand.name.lower() == stem.lower():
                out = cand
                break
    posture = out / 'posture'

    def match_paths():
        if not out.is_dir():
            return []
        return [p for p in out.iterdir() if p.name not in ('posture', 'thumb.jpg')]

    def source_paths():
        files = []
        if VIDEOS.exists():
            files += [p for p in VIDEOS.iterdir() if p.is_file() and _same_name(p.stem, stem, ci)]
        if TEMPLATES.exists():
            files += [p for p in TEMPLATES.iterdir()
                      if p.is_file() and _same_name(p.stem, '_auto_' + stem, ci)]
        return files

    if scope == 'match':
        return [('match', match_paths())]
    if scope == 'posture':
        return [('posture', [posture] if posture.is_dir() else [])]
    if scope == 'clips':
        rally = out / 'clips'
        rep = posture / 'rep_clips'
        return [('clips_rally', [rally] if rally.is_dir() else []),
                ('clips_rep', [rep] if rep.is_dir() else [])]
    if scope == 'reports':
        reports = ([p for p in posture.iterdir() if p.name.startswith('coach_report_')]
                   if posture.is_dir() else [])
        return [('reports', reports)]
    if scope == 'all':
        thumb = out / 'thumb.jpg'
        return [('source', source_paths()),
                ('match', match_paths()),
                ('posture', [posture] if posture.is_dir() else []),
                ('thumb', [thumb] if thumb.is_file() else [])]
    return []


def _paths_stats(paths):
    """(file count, size MB rounded 1dp) for files and recursive dir contents."""
    files = 0
    size = 0
    for p in paths:
        if p.is_dir():
            for f in p.rglob('*'):
                if f.is_file():
                    files += 1
                    size += f.stat().st_size
        elif p.is_file():
            files += 1
            size += p.stat().st_size
    return files, round(size / 1024 / 1024, 1)


def _match_job_active(stem):
    """True while this video's match analysis job (id = stem) is queued, running or paused.

    A posture job never writes rally_outcomes.json, so it must not hold back a rebuild.
    """
    job = jobs.get(stem)
    return isinstance(job, dict) and job.get('status') in _ACTIVE_JOB_STATUSES


def _running_job_for(stem):
    """Id of any non-terminal analysis job working on this video, else None."""
    for job_id, job in list(jobs.items()):
        if job.get('status') not in _ACTIVE_JOB_STATUSES:
            continue
        jv = str(job.get('video_name') or '')
        if (job_id == stem or job_id == 'posture_' + stem
                or jv == stem or jv.rsplit('.', 1)[0] == stem):
            return job_id
    return None


def _rally_summary(save_dir):
    """What ``rally_segments.json`` in *save_dir* may honestly claim.

    One reading shared by the job result, the library totals and (via the same
    rules) the Kestrel results panel. Returns ``{"count", "suppressed",
    "label", "signal", "degraded"}``:

    * ``shuttle`` / ``courtview`` -> the count is shown, label "rallies";
    * ``swing`` -> suppressed, label "segments" (the swing signal inflates
      rally COUNT by +36% and total rally time by +41%, design spec §0.17);
    * degraded or ``none`` -> suppressed, label "windows" (coarse windows are
      not rallies, §12a-C);
    * ``error``, a missing or unreadable file -> count 0, not suppressed,
      ``signal`` None: unknown, treated like a run with no data today
      (``failed`` marks the ``error`` and unreadable cases);
    * an older file with no ``detection`` block -> count shown, "rallies".

    "suppressed" means the count must not be presented (or summed) as a rally
    count; ``count`` itself is still the number of segments in the file.
    ``failed`` is True for a ``signal: "error"`` file and for an unreadable or
    malformed one: such a run is not a reliable rally count either, and
    /api/stats must not treat it as one.

    The ``shuttle`` path is unvalidated: no shuttle-based segmentation has been
    measured on any footage (§0.16 measured the swing path only). It is not
    known to be bad, so it is still counted; Kestrel hedges its wording.
    """
    path = os.path.join(str(save_dir), 'rally_segments.json')
    if not os.path.exists(path):
        return summarise_rally_payload(None)
    try:
        with open(path, encoding='utf-8') as f:
            payload = json.load(f)
    except Exception as exc:
        print(f'Could not read {path}: {exc!r}; treating the rally count as unknown')
        return summarise_rally_payload([])      # a non-dict payload is the helper's "malformed -> failed" path
    # a JSON ``null`` is malformed, not "no file" (None means "file absent" to the helper)
    return summarise_rally_payload([] if payload is None else payload)


def _racket_weights(base=None):
    """Path to trained racket-detector weights when installed, else None."""
    base = Path(base) if base is not None else (PROJECT_ROOT / 'weights')
    for name in ('yolo11n-racket.pt', 'yolo11s-racket.pt'):
        p = base / name
        if p.is_file():
            return str(p)
    return None


def _quality_weights(base=None):
    """Path to trained AI form-score weights when installed, else None."""
    base = Path(base) if base is not None else (PROJECT_ROOT / 'weights')
    p = base / 'quality-high_clear.pt'
    return str(p) if p.is_file() else None


def _lift_weights(base=None):
    """Path to the MotionBERT 3D pose-lift checkpoint when installed, else None.

    Server-resolved on purpose: the path is fed to a ``torch.load`` that must
    unpickle (official checkpoints bundle non-tensor training state), so it must
    never come from request data. See docs/motionbert-weights.md.
    """
    base = Path(base) if base is not None else (PROJECT_ROOT / 'weights')
    p = base / 'motionbert.pt'
    return str(p) if p.is_file() else None


def _stroke_weights(base=None):
    """Path to the stroke classifier weights when both they and their .json sidecar are installed, else None."""
    base = Path(base) if base is not None else (PROJECT_ROOT / 'weights')
    p = base / 'stroke-classifier.pt'
    return str(p) if p.is_file() and p.with_suffix('.json').is_file() else None


def _tracknet_weights(base=None):
    """Path to the TrackNetV3 tracking model when installed, else None."""
    base = Path(base) if base is not None else (PROJECT_ROOT / 'weights')
    p = base / 'tracknet.pt'
    return str(p) if p.is_file() else None


def _inpaintnet_weights(base=None):
    """Path to the TrackNetV3 InpaintNet rectifier when installed, else None."""
    base = Path(base) if base is not None else (PROJECT_ROOT / 'weights')
    p = base / 'inpaintnet.pt'
    return str(p) if p.is_file() else None


def _hit_model_weights(base=None):
    """Path to the learned hit detector when installed (weights + sidecar), else None."""
    base = Path(base) if base is not None else (PROJECT_ROOT / 'weights')
    p = base / 'hit-detector.pt'
    return str(p) if p.is_file() and (base / 'hit-detector.json').is_file() else None


def _read_progress_file(save_dir):
    """Read <save_dir>/progress.json written by the analysis subprocess, or None."""
    p = os.path.join(str(save_dir), 'progress.json')
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


# Steps inside a long stage, written as progress.json "substage" (bilingual message).
_PROGRESS_SUBSTAGES = {
    'doubles_identity': ('识别球员身份', 'Identifying players'),
    'doubles_heatmaps': ('生成球员热图', 'Drawing player heatmaps'),
    'doubles_video': ('渲染球员视频', 'Rendering the players video'),
}


def _progress_message(prog):
    """Job message for a progress.json payload: frame counts, plus the sub-stage if known."""
    done, total = prog.get('current_frame', 0), prog.get('total_frames', 0)
    sub = _PROGRESS_SUBSTAGES.get(prog.get('substage'))
    if sub is None and prog.get('stage') == 'tracking_shuttle':
        # First of two full passes over the frames; the second ("analyzing") counts from 0 again.
        return f"追踪羽毛球（第 1/2 遍）... {done}/{total} 帧 / Tracking the shuttle (pass 1 of 2)..."
    if sub is None:
        return f"分析中... {done}/{total} 帧"
    msg = f'{sub[0]}... / {sub[1]}...'
    if done:
        msg += f' {done}/{total} 帧'
    return msg


def _reset_progress_file(save_dir):
    """Remove a stale progress.json before a (re-)run so the UI starts clean."""
    try:
        p = os.path.join(str(save_dir), 'progress.json')
        if os.path.isfile(p):
            os.remove(p)
    except OSError:
        pass


def _log_tail(path, n=40):
    """Return the last n lines of a log file, or '' if unreadable."""
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            return ''.join(fh.readlines()[-n:])
    except OSError:
        return ''


# ═══════════════════════════════════════════════════════════════════════════
# API Routes
# ═══════════════════════════════════════════════════════════════════════════

REENCODE_MIN_TIMEOUT_SEC = 900.0
"""Floor for the browser-compat transcode budget.

Even a short clip can encode slowly on a cold or busy machine, so the budget
never drops below this regardless of duration.
"""

REENCODE_TIMEOUT_FACTOR = 6.0
"""Transcode budget as a multiple of video duration.

Measured on the 3840x2160 59.94 fps match that exposed this defect: ffmpeg
-preset fast -crf 23 encoded 20 s of video in 12.5 s, so the full 679 s needed
~425 s. The previous fixed 300 s budget killed it mid-write, leaving a
truncated file with no moov atom. 6x duration leaves generous headroom for
slower hardware while still bounding a genuinely hung ffmpeg.
"""


def _reencode_timeout_sec(duration_sec):
    """Transcode budget for a video of this duration, in seconds."""
    try:
        duration = float(duration_sec)
    except (TypeError, ValueError):
        return REENCODE_MIN_TIMEOUT_SEC
    if duration <= 0:
        return REENCODE_MIN_TIMEOUT_SEC
    return max(REENCODE_MIN_TIMEOUT_SEC, duration * REENCODE_TIMEOUT_FACTOR)


def _run_duration_sec(save_dir):
    """Analysed video's duration from a run's metadata.json, or None.

    Distinct from _video_duration_sec, which probes a video file with cv2:
    this reads the duration the analysis already recorded, with no decoding.
    """
    try:
        with open(os.path.join(str(save_dir), 'metadata.json'), encoding='utf-8') as fh:
            return float(json.load(fh)['video']['duration_sec'])
    except Exception:
        return None


def _reencode_to_h264(raw_video, h264_video, ffmpeg_bin, duration_sec):
    """Transcode ``raw_video`` to browser-playable H.264 in place.

    OpenCV falls back to MPEG-4 Part 2 whenever it cannot initialise an H.264
    encoder (on Windows, typically a mismatched openh264 DLL). No browser
    decodes MPEG-4 Part 2 in a <video> element -- it loads the container, shows
    the right duration, and renders black -- so this pass is what makes the
    analysed video watchable at all, not a nicety.

    Returns None on success, or a human-readable error string. On any failure
    the partial output is deleted: a truncated .mp4 left on disk is worse than
    none, because its plausible size is what made a broken run look finished.
    """
    error = None
    try:
        subprocess.run([
            ffmpeg_bin, '-y', '-i', raw_video,
            '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
            '-movflags', '+faststart', h264_video,
        ], check=True, capture_output=True,
            timeout=_reencode_timeout_sec(duration_sec))
    except subprocess.TimeoutExpired:
        error = (f'ffmpeg timed out after '
                 f'{_reencode_timeout_sec(duration_sec):.0f}s')
    except Exception as exc:
        error = f'ffmpeg failed: {exc}'

    if error is None:
        # Size alone is not proof: the timeout left an 848 MB file that no
        # player could open. It is only a guard against a zero-byte output
        # from an ffmpeg that somehow exited cleanly.
        if not os.path.exists(h264_video) or os.path.getsize(h264_video) <= 0:
            error = 'ffmpeg produced no output'

    if error is not None:
        try:
            if os.path.exists(h264_video):
                os.remove(h264_video)
        except OSError:
            pass
        return error

    os.replace(h264_video, raw_video)
    return None


def _reencode_players_video(save_dir, video_stem, ffmpeg_bin, duration_sec):
    """Browser-compat transcode of the doubles identity video, if one exists.

    The renderer writes mp4v for ``detect_<stem>_players.mp4``, which no browser
    decodes. Best effort by design: returns None when there is nothing to do or
    on success, or an error string after printing a warning. It never raises
    and the caller must not let it change the job's main status or message.
    """
    raw = os.path.join(str(save_dir), f'detect_{video_stem}_players.mp4')
    if not os.path.exists(raw):
        return None
    h264 = os.path.join(str(save_dir), f'detect_{video_stem}_players_h264.mp4')
    try:
        warning = _reencode_to_h264(raw, h264, ffmpeg_bin, duration_sec)
    except Exception as exc:
        warning = f'ffmpeg failed: {exc}'
    if warning:
        print(f'FFmpeg re-encode of the players video failed: {warning}; '
              f'it will not play in a browser')
    return warning


def _video_duration_sec(path):
    """Best-effort video duration in seconds; None if it can't be read."""
    try:
        import cv2
        cap = cv2.VideoCapture(str(path))
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        cap.release()
        if fps > 0 and frames > 0:
            return round(frames / fps, 1)
    except Exception:
        pass
    return None


def _write_first_frame(video_path, dest):
    """Grab frame 0 of the video and save a JPEG at dest. Returns bool."""
    try:
        import cv2
        cap = cv2.VideoCapture(str(video_path))
        ok, frame = cap.read()
        cap.release()
        if not ok or frame is None:
            return False
        h, w = frame.shape[:2]
        scale = min(1.0, 640 / max(w, 1))
        if scale < 1.0:
            frame = cv2.resize(frame, (int(w * scale), int(h * scale)))
        dest.parent.mkdir(parents=True, exist_ok=True)
        return bool(cv2.imwrite(str(dest), frame))
    except Exception:
        return False


def _ensure_thumbnail(video_path, stem):
    """Ensure OUTPUTS/<stem>/thumb.jpg exists; return its Path or None."""
    dest = OUTPUTS / stem / 'thumb.jpg'
    if dest.exists():
        return dest
    if _write_first_frame(video_path, dest):
        return dest
    return None


VIDEO_EXTS = ('.mp4', '.mov', '.avi', '.mkv', '.webm')


def _video_files():
    """Video files in VIDEOS, grouped by extension in VIDEO_EXTS order, then by name.

    The extension match ignores case. Path.glob('*.mov') is case-sensitive on Linux, so in the
    container a phone's IMG_1234.MOV was never listed."""
    if not VIDEOS.is_dir():
        return []
    files = [p for p in VIDEOS.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS]
    return sorted(files, key=lambda p: (VIDEO_EXTS.index(p.suffix.lower()), p))


@app.route('/api/videos')
def api_videos():
    """列出所有视频和对应的分析结果"""
    import datetime
    videos = []
    account = g.account
    path = auth_context.path()
    visible = _visible_matches()
    only_profile = None
    if request.args.get('profile'):
        # ?profile=<id>: this profile's matches. A profile the account cannot see is a 404, as everywhere.
        granted, only_profile = auth_access.resolve_profile(path, account, request.args['profile'])
        if granted is None:
            return jsonify({'error': '未找到 / not found'}), 404
    rows = auth_matches.rows_by_id(path)
    with _TAGS_LOCK:
        tag_data = libtags.load(TAGS_PATH)
    for p in _video_files():
        name = p.stem
        level = visible.access(name)
        if level is None:
            continue
        meta = rows.get(name.lower())
        profile_id = meta['profile_id'] if meta else None
        if only_profile is not None and profile_id != only_profile:
            continue
        out_dir = OUTPUTS / name
        has_match = (out_dir / 'detections.jsonl').exists()
        has_posture = (out_dir / 'posture' / 'drill_summary.json').exists()
        has_annotations = (out_dir / 'court_annotations.txt').exists()
        thumb_path = out_dir / 'thumb.jpg'
        if not thumb_path.exists():
            _ensure_thumbnail(p, name)
        if has_match or has_posture:
            status = 'analyzed'
        elif has_annotations:
            status = 'court_set'
        else:
            status = 'new'
        videos.append({
            'name': name,
            'filename': p.name,
            # What the person called the file: the original upload name for an uploaded match; a legacy
            # video (pre-account) keeps showing its stem, as it always did.
            'display_name': (meta['original_filename'] if meta and not meta['legacy'] else name),
            'profile_id': profile_id,
            'access': level,
            'size_mb': round(p.stat().st_size / 1024 / 1024, 1),
            'has_result': has_match,
            'has_annotations': has_annotations,
            'has_match': has_match,
            'has_posture': has_posture,
            'status': status,
            'date': datetime.date.fromtimestamp(p.stat().st_mtime).isoformat(),
            'duration_sec': _video_duration_sec(p),
            # Percent-encode the stem: a raw space makes this URL malformed, and
            # kestrel.js renders it inside an unquoted CSS url(), whose grammar
            # forbids spaces -- the parser drops the whole declaration and no
            # thumbnail appears. Flask decodes %20 back to a space when routing.
            'thumb': (f'/api/output/{quote(name, safe="")}/thumb.jpg'
                      if thumb_path.exists() else None),
            'output_dir': str(out_dir) if has_match else None,
            'tags': libtags.tags_for(tag_data, name),
        })
    return jsonify(videos)


# Static, bilingual error bodies for the tag routes: an f-string with {exc} can
# include an absolute filesystem path (e.g. a permission error names the
# file), which a 500 response must never leak to the client. The exception
# itself is still printed server-side for debugging.
_TAG_SAVE_FAILED = {'error': '无法保存标签，请重试 / could not save tags, please retry'}
_TAG_STORE_UNREADABLE = {
    'error': '标签存储不可读，未被覆盖 / tag store unreadable, not overwritten'}


def _tags_for_edit():
    """Load the store for a mutation (PUT tags / rename / delete-tag).

    Returns (data, error_response). ``error_response`` is None on success;
    otherwise the caller must return it immediately without saving. Must be
    called from inside ``_TAGS_LOCK``.

    Spec Sec.9 permits a user's tag edit to replace a corrupt store, so a
    StoreCorrupt backs the bad file up (untouched) and proceeds with data={}
    -- the edit wins, nothing already on disk is lost. StoreUnreadable means
    the file might hold tags this request never saw, so it refuses to write
    at all.
    """
    try:
        return libtags.load_for_update(TAGS_PATH), None
    except libtags.StoreCorrupt:
        account = getattr(g, 'account', None)
        if account is not None and not account.can_admin:
            # The tag store is shared: a pilot account's edit must not replace the owner's (corrupt) file.
            print(f'Tag store at {TAGS_PATH} is corrupt; the edit was refused (only the owner may replace it)')
            return None, (jsonify(_TAG_STORE_UNREADABLE), 500)
        backup = libtags.backup_corrupt(TAGS_PATH)
        print(f'Tag store at {TAGS_PATH} was corrupt; backed up to {backup} '
              'and replaced by this edit')
        return {}, None
    except libtags.StoreUnreadable as exc:
        print(f'Tag store unreadable at {TAGS_PATH}: {exc}')
        return None, (jsonify(_TAG_STORE_UNREADABLE), 500)


@app.route('/api/videos/<video_name>/tags', methods=['PUT'])
def api_set_video_tags(video_name):
    """Replace one video's tags.

    Whole-list replacement rather than add/remove deltas: the editor sends the
    list it is showing, so there is no partial-failure state to reconcile and
    the response is the truth.
    """
    stem = _safe_stem(video_name)
    if stem is None:
        return jsonify({'error': '未知的视频 / unknown video'}), 404
    body = request.get_json(silent=True) or {}
    raw = body.get('tags')
    if not isinstance(raw, list):
        return jsonify({'error': '标签必须是列表 / tags must be a list'}), 400
    clean, rejected = libtags.normalise_all(raw)
    if rejected:
        # Refuse the whole request rather than saving the acceptable subset:
        # a silent partial save is indistinguishable from a successful one.
        return jsonify({'error': '标签无效或为保留名 / invalid or reserved tag',
                        'rejected': rejected}), 400
    try:
        with _TAGS_LOCK:
            data, err = _tags_for_edit()
            if err:
                return err
            data = libtags.set_tags(data, stem, clean)
            libtags.save(data, TAGS_PATH)
    except OSError as exc:
        print(f'Could not save tags for {stem}: {exc}')
        return jsonify(_TAG_SAVE_FAILED), 500
    return jsonify({'ok': True, 'tags': clean})


def _tag_scope(data):
    """``(mine, others)``: the tag store split into the entries the signed-in account may change (its visible
    matches; for the owner also tagged stems with no registry row) and everybody else's, which a tag rename or
    delete must leave exactly as it is (the store is shared by every account)."""
    account = getattr(g, 'account', None)
    stems = set(data) if account is not None and account.is_legacy_owner else set()
    allowed = auth_access.visible_match_ids(auth_context.path(), account, stems | set(_visible_matches().ids()))
    mine = {stem: tags for stem, tags in data.items() if stem in allowed}
    others = {stem: tags for stem, tags in data.items() if stem not in allowed}
    return mine, others


@app.route('/api/tags/rename', methods=['POST'])
def api_rename_tag():
    """Rename a tag across the signed-in account's videos, merging if the target already exists."""
    body = request.get_json(silent=True) or {}
    old = libtags.normalise(body.get('from'))
    new = libtags.normalise(body.get('to'))
    if old is None or new is None:
        return jsonify({'error': '标签无效或为保留名 / invalid or reserved tag'}), 400
    try:
        with _TAGS_LOCK:
            data, err = _tags_for_edit()
            if err:
                return err
            mine, others = _tag_scope(data)
            affected = sum(1 for tags in mine.values() if old in tags)
            merged = any(new in tags for tags in mine.values())
            libtags.save({**others, **libtags.rename(mine, old, new)}, TAGS_PATH)
    except OSError as exc:
        print(f'Could not save tag rename {old} -> {new}: {exc}')
        return jsonify(_TAG_SAVE_FAILED), 500
    return jsonify({'ok': True, 'merged': merged, 'affected': affected})


@app.route('/api/tags/<tag>', methods=['DELETE'])
def api_delete_tag(tag):
    """Remove a tag from the signed-in account's videos. The videos themselves are untouched."""
    name = libtags.normalise(tag)
    if name is None:
        return jsonify({'error': '标签无效或为保留名 / invalid or reserved tag'}), 400
    try:
        with _TAGS_LOCK:
            data, err = _tags_for_edit()
            if err:
                return err
            mine, others = _tag_scope(data)
            affected = sum(1 for tags in mine.values() if name in tags)
            libtags.save({**others, **libtags.delete(mine, name)}, TAGS_PATH)
    except OSError as exc:
        print(f'Could not save tag delete {name}: {exc}')
        return jsonify(_TAG_SAVE_FAILED), 500
    return jsonify({'ok': True, 'affected': affected})


@app.route('/api/stats')
def api_stats():
    """Dashboard tiles: counts + aggregate scores across all outputs."""
    count = analyzed = rallies = 0
    reliable_runs = suppressed_runs = 0
    score_sum = score_n = 0.0
    visible = _visible_matches()
    for p in _video_files():
        if p.stem not in visible:
            continue
        count += 1
        out = OUTPUTS / p.stem
        has_match = (out / 'detections.jsonl').exists()
        has_posture = (out / 'posture' / 'drill_summary.json').exists()
        if has_match or has_posture:
            analyzed += 1
        # Only reliable runs add to the total: a swing-derived or degraded
        # segmentation is not a rally count (see _rally_summary).
        rs = _rally_summary(out)
        if rs['suppressed']:
            suppressed_runs += 1
        elif not rs['failed']:
            # A failed (error) run has no count to add and is not a reliable
            # run: a library of only such runs shows a dash, not "0".
            rallies += rs['count']
            if os.path.exists(out / 'rally_segments.json'):
                reliable_runs += 1
        tf = out / 'technique_summary.json'
        if tf.exists():
            try:
                with open(tf, encoding='utf-8') as f:
                    by_type = json.load(f).get('by_type', {})
                vals = [v['avg_score'] for v in by_type.values()
                        if isinstance(v, dict) and v.get('avg_score') is not None]
                if vals:
                    score_sum += sum(vals) / len(vals)
                    score_n += 1
            except Exception:
                pass
    avg = round(score_sum / score_n, 1) if score_n else None
    # A library whose every segmented run is suppressed has no rally count to
    # show; a bare 0 would read as "no rallies were played". null renders as a dash.
    if suppressed_runs and not reliable_runs:
        rallies = None
    stats = {'videos': count, 'analyzed': analyzed,
             'rallies': rallies, 'avg_technique_score': avg}
    if suppressed_runs:
        # Present only when something was suppressed, so a library without such
        # runs returns exactly the payload it always did.
        stats['rallies_suppressed_runs'] = suppressed_runs
    return jsonify(stats)


@app.route('/api/models')
def api_models():
    """Which optional trained models (racket detector, AI quality scorer, stroke classifier, 3D pose lifter, learned hit detector) are installed."""
    return jsonify({'racket': _racket_weights() is not None,
                    'quality': _quality_weights() is not None,
                    'stroke': _stroke_weights() is not None,
                    'tracknet': _tracknet_weights() is not None,
                    'lift': _lift_weights() is not None,
                    'hit_detector': _hit_model_weights() is not None})


_QUOTA_EXCEEDED = {'error': '本月免费上传额度已用完 / this month\'s free uploads are used up', 'reason': 'quota'}
_UPLOAD_FAILED = {'error': '上传失败，请重试 / upload failed, please retry'}


@app.route('/api/upload', methods=['POST'])
def api_upload():
    """上传视频

    The match gets a new id ``m_<12 hex>`` (spec 3): the file is saved as ``videos/.upload-<id>.part``, its
    row is inserted (the free plan's monthly quota is re-checked in that transaction), then it is renamed to
    ``videos/<id><lowercased ext>``. The client's file name is kept only as the display name and never used
    in a path. The optional form field ``profile_id`` (already checked for profile_write by the enforcer)
    says whose match it is; without it the match is its uploader's alone.
    """
    file = request.files.get('file')
    if not file:
        return jsonify({'error': '没有文件'}), 400
    name = file.filename
    if not name:
        return jsonify({'error': '空文件名'}), 400
    # The client's file name is display text only, but a path-like one is still refused as a bad request.
    if ('/' in name or '\\' in name or '..' in name or '\0' in name or name != name.strip()
            or Path(name).name != name):
        return jsonify({'error': '文件名无效 / invalid file name'}), 400
    ext = Path(name).suffix.lower()
    if ext not in VIDEO_EXTS:
        return jsonify({'error': '不支持的视频格式 / unsupported video format'}), 400
    account = g.account
    path = auth_context.path()
    profile_id = getattr(g, 'profile_id', None) if request.form.get('profile_id') else None
    if auth_matches.quota_left(path, account) == 0:
        return jsonify(_QUOTA_EXCEEDED), 403
    try:
        VIDEOS.mkdir(exist_ok=True)
        match_id = auth_matches.new_match_id(path, (VIDEOS, OUTPUTS))
    except Exception as exc:
        print(f'upload: no id could be made ({type(exc).__name__})')
        return jsonify(_UPLOAD_FAILED), 500
    part = VIDEOS / f'.upload-{match_id}.part'
    final = VIDEOS / f'{match_id}{ext}'
    inserted = False
    try:
        file.save(str(part))
        auth_matches.insert_upload(path, account, match_id, name, final.name, profile_id)
        inserted = True
        os.replace(str(part), str(final))
    except auth_matches.QuotaExceeded:
        part.unlink(missing_ok=True)
        return jsonify(_QUOTA_EXCEEDED), 403
    except Exception as exc:
        print(f'upload of {match_id} failed ({type(exc).__name__})')
        part.unlink(missing_ok=True)
        if inserted:
            auth_matches.remove_row(path, match_id)
        return jsonify(_UPLOAD_FAILED), 500
    _ensure_thumbnail(final, match_id)
    return jsonify({'ok': True, 'id': match_id, 'name': match_id, 'filename': final.name,
                    'display_name': name, 'profile_id': profile_id,
                    'size_mb': round(final.stat().st_size / 1024 / 1024, 1)})


@app.route('/api/detect', methods=['POST'])
def api_detect():
    """自动检测球场边界"""
    data = request.json
    video_name = data.get('video')
    if not video_name:
        return jsonify({'error': '缺少 video 参数'}), 400

    video_path = VIDEOS / video_name
    if not video_path.exists():
        return jsonify({'error': '视频不存在'}), 404

    save_dir = OUTPUTS / video_path.stem
    save_dir.mkdir(exist_ok=True)

    env = os.environ.copy()
    env['PATH'] = f"{os.path.expanduser('~/.local/bin')}:{env.get('PATH', '')}"

    cmd = [_venv_python, str(PROJECT_ROOT / 'court_detect.py'), str(video_path), str(save_dir)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, cwd=str(PROJECT_ROOT), env=env)

        # 找到 JSON 块的起止位置
        stdout = r.stdout
        json_start = stdout.rfind('{')
        if json_start >= 0:
            result = json.loads(stdout[json_start:])
            return jsonify(result)

        return jsonify({
            'success': False,
            'error': '无法解析球场检测输出',
            'stdout': r.stdout[-500:],
            'stderr': r.stderr[-500:],
        }), 500
    except subprocess.TimeoutExpired:
        return jsonify({'success': False, 'error': '球场检测超时'}), 500
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/manual-annotate', methods=['POST'])
def api_manual_annotate():
    """保存手动标注的球场角点，并生成预览图"""
    data = request.json
    video_name = data.get('video')
    corners = data.get('corners')  # [[x1,y1], [x2,y2], [x3,y3], [x4,y4]]

    if not video_name or not corners or len(corners) != 4:
        return jsonify({'error': '需要4个角点'}), 400

    import cv2
    import numpy as np

    save_dir = OUTPUTS / Path(video_name).stem
    save_dir.mkdir(exist_ok=True)

    # 查找模板图片
    template = TEMPLATES / f'_auto_{Path(video_name).stem}.png'
    if not template.exists():
        for t in TEMPLATES.iterdir():
            if t.stem.startswith(f'_auto_{Path(video_name).stem}'):
                template = t
                break
        else:
            return jsonify({'error': '找不到模板图'}), 400

    img = cv2.imread(str(template))
    if img is None:
        return jsonify({'error': '无法读取模板图'}), 400

    h, w = img.shape[:2]

    # 计算 ROI
    pts = np.array(corners, dtype=np.float32)
    x_min, y_min = pts.min(axis=0)
    x_max, y_max = pts.max(axis=0)
    pad_x = (x_max - x_min) * 0.2
    pad_y = (y_max - y_min) * 0.2
    roi = [(max(0, int(x_min - pad_x)), max(0, int(y_min - pad_y))),
           (min(w, int(x_max + pad_x)), min(h, int(y_max + pad_y)))]

    # order: top-left, top-right, bottom-right, bottom-left
    top_y = (pts[0][1] + pts[1][1]) / 2
    bottom_y = (pts[2][1] + pts[3][1]) / 2
    mid_height = int((top_y + bottom_y) / 2)

    # 写入标注文件
    with open(str(save_dir / 'court_annotations.txt'), 'w') as f:
        f.write(f"corners={corners}\n")
        f.write(f"roi_corners={roi}\n")
        f.write(f"mid_height={mid_height}\n")

    # 生成带手动标注的预览图
    preview_img = img.copy()
    # 缩放到合理大小用于预览
    max_dim = 1200
    scale_val = min(1.0, max_dim / max(w, h))
    small = cv2.resize(preview_img, (int(w*scale_val), int(h*scale_val)))
    sc = [(int(x*scale_val), int(y*scale_val)) for x, y in corners]
    sr = [(int(x*scale_val), int(y*scale_val)) for x, y in roi]

    # 画四边形
    cv2.polylines(small, [np.array(sc, dtype=np.int32)], True, (0, 255, 0), 3)
    # 画角点和数字
    colors = [(0, 0, 255), (0, 255, 0), (255, 0, 0), (0, 255, 255)]
    for i, (pt, col) in enumerate(zip(sc, colors)):
        cv2.circle(small, pt, 8, col, -1)
        cv2.putText(small, str(i+1), (pt[0]+12, pt[1]-8), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (255,255,255), 2)
    # 画 ROI 框
    if sr:
        cv2.rectangle(small, sr[0], sr[1], (255, 0, 0), 2)

    # 写标题
    cv2.rectangle(small, (0, 0), (small.shape[1], 40), (0, 0, 0), -1)
    cv2.putText(small, "Manual annotation - corners saved", (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255,255,255), 2)

    preview_path = str(save_dir / 'manual_court_preview.png')
    cv2.imwrite(preview_path, small)

    return jsonify({
        'ok': True,
        'corners': corners,
        'roi': roi,
        'mid_height': mid_height,
        'preview_path': f'/api/output/{Path(video_name).stem}/manual_court_preview.png',
    })


def _template_arg(video_path):
    """The video's auto court template when one exists, else the demo template."""
    auto = TEMPLATES / f'_auto_{video_path.stem}.png'
    return str(auto) if auto.exists() else str(TEMPLATES / 'demo.png')


@app.route('/api/analyze', methods=['POST'])
def api_analyze():
    """启动视频分析（后台子进程）"""
    data = request.json
    video_name = data.get('video')
    language = data.get('language', 'zh')
    pose_family = data.get('pose_family', 'yolo-pose')
    analyze_technique = data.get('analyze_technique', True)
    quality = data.get('analysis_quality', 'accurate')
    match_format = data.get('match_format', 'singles')
    if match_format not in ('singles', 'doubles'):
        return jsonify({'error': 'invalid match_format'}), 400

    video_path = VIDEOS / video_name
    if not video_path.exists():
        return jsonify({'error': '视频不存在'}), 404

    save_dir = OUTPUTS / video_path.stem
    save_dir.mkdir(exist_ok=True)

    # 检查球场标注
    has_annotations = (save_dir / 'court_annotations.txt').exists()
    template_arg = _template_arg(video_path)

    env = os.environ.copy()
    env['PATH'] = f"{PROJECT_ROOT / '.local' / 'bin'}:{env.get('PATH', '')}"

    cmd = [
        _venv_python, str(PROJECT_ROOT / 'main.py'),
        '--video-path', str(video_path),
        '--template-path', template_arg,
        '--output-dir', str(save_dir),
        '--display', 'false',
        '--language', language,
        '--pose-family', pose_family,
        '--yolo-pose-model', str(WEIGHTS / 'yolo11n-pose.pt'),
        '--ball-model', str(WEIGHTS / 'yolo11s-ball.pt'),
        '--visualize-positions', 'true',
        '--performance-stats',
    ]
    cmd += ['--analysis-quality', quality]
    cmd += ['--match-format', match_format]
    if analyze_technique:
        cmd.append('--analyze-technique')

    racket_weights = _racket_weights()
    if racket_weights:
        cmd += ['--racket-model', racket_weights]

    stroke_weights = _stroke_weights()
    if stroke_weights:
        cmd += ['--stroke-model', stroke_weights]

    tracknet_weights = _tracknet_weights()
    if tracknet_weights:
        cmd += ['--tracknet-model', tracknet_weights]
    inpaintnet_weights = _inpaintnet_weights()
    if inpaintnet_weights:
        cmd += ['--inpaintnet-model', inpaintnet_weights]

    hit_weights = _hit_model_weights()
    if hit_weights:
        cmd += ['--hit-model', hit_weights]

    job_id = video_path.stem
    job = {
        'status': 'pending',
        'progress': 0,
        'message': '准备启动...',
        'video_name': video_name,
        'match_stem': job_id,
        'save_dir': str(save_dir),
        'stage': 'analyzing',
        'updated': time.time(),
    }
    with _STROKE_LABELS_LOCK:          # LABELS before JOBS: the child's stems cannot change between check and register
        if _models_updating(job_id):
            return jsonify(_MODELS_UPDATING), 409
        registered = _register_job(job_id, job)
    if not registered:
        return jsonify(_JOB_BUSY), 409

    def start(release):
        # Runs when a slot is free: now, or later on the thread that freed it.
        # The auto template may have appeared while the job waited in the queue.
        cmd[cmd.index('--template-path') + 1] = _template_arg(video_path)
        log_path = os.path.join(str(save_dir), 'analyze.log')
        log_fh = None
        try:
            _reset_progress_file(save_dir)
            log_fh = open(log_path, 'w', encoding='utf-8')
            proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT,
                                    text=True, cwd=str(PROJECT_ROOT), env=env)
        except Exception:
            # An open handle keeps analyze.log locked on Windows (delete, re-run).
            if log_fh is not None:
                log_fh.close()
            _fail_job(job, '分析无法启动 / analysis could not start')
            raise
        job['proc'] = proc
        job['log_path'] = log_path
        _mark_running(job, '准备启动...')
        _start_tracker(job_id, job, track_progress, proc, log_fh, release)

    # 进度跟踪（在子进程启动后的线程中运行）
    def track_progress(proc, log_fh):
        while job['status'] in ('running',) + _PAUSED_JOB_STATUSES and proc.poll() is None:
            # A paused job keeps its "paused" message; its progress file does not move anyway.
            prog = _read_progress_file(job['save_dir']) if job['status'] == 'running' else None
            if prog is not None:
                job['progress'] = int(prog.get('pct', job.get('progress', 0)))
                job['stage'] = prog.get('stage', job.get('stage'))
                job['updated'] = prog.get('updated')
                job['message'] = _progress_message(prog)
            time.sleep(1.0)

        proc.wait()
        try:
            log_fh.close()
        except Exception:
            pass

        if proc.returncode == 0:
            job['status'] = 'reencoding'
            job['stage'] = 'encoding'
            job['progress'] = 99
            job['message'] = '正在转码为浏览器兼容格式...'
            job['updated'] = time.time()

            # FFmpeg 转码为 H.264（浏览器兼容）
            vs = video_path.stem
            sd = str(save_dir)
            raw_video = os.path.join(sd, f'detect_{vs}.mp4')
            h264_video = os.path.join(sd, f'detect_{vs}_h264.mp4')
            ffmpeg_bin = shutil.which('ffmpeg') or os.path.expanduser('~/.local/bin/ffmpeg')

            video_warning = _reencode_to_h264(
                raw_video, h264_video, ffmpeg_bin, _run_duration_sec(sd))
            if video_warning:
                # Not fatal -- every other output of the run is still valid --
                # but it must not be silent. Without the transcode the video is
                # MPEG-4 Part 2, which plays as a black frame in the browser,
                # and reporting plain success is what hid that for a whole run.
                print(f'FFmpeg re-encode failed: {video_warning}; '
                      f'the analysed video will not play in a browser')

            # Doubles identity video (mp4v from the renderer): same transcode,
            # but never fatal and never reflected in the job's main status.
            if os.path.exists(os.path.join(sd, f'detect_{vs}_players.mp4')):
                job['message'] = '正在转码球员视频... / Encoding the players video...'
                job['updated'] = time.time()
            _reencode_players_video(sd, vs, ffmpeg_bin, _run_duration_sec(sd))

            job['status'] = 'completed'
            job['stage'] = 'done'
            job['progress'] = 100
            job['message'] = ('分析完成! (视频转码失败，浏览器可能无法播放) / '
                              'Analysis complete, but the video could not be '
                              'converted for browser playback'
                              if video_warning else '分析完成!')

            # 收集结果
            pos_dir = os.path.join(sd, 'position_visualizations')
            rs = _rally_summary(sd)
            rally_count = None if rs['suppressed'] else rs['count']

            job['result'] = {
                'video_name': vs,
                'output_video': f'/api/output/{vs}/detect_{vs}.mp4',
                'detections': f'/api/output/{vs}/detections.jsonl',
                'heatmap': f'/api/output/{vs}/position_visualizations/heatmaps/match_heatmap.png',
                'scatter': f'/api/output/{vs}/position_visualizations/scatter_plots/match_scatter.png',
                'preview': f'/api/output/{vs}/auto_court_preview.png',
                # None when suppressed (swing-derived or degraded segmentation):
                # the UI shows rally_label, not a rally count.
                'rally_count': rally_count,
                'rally_count_suppressed': rs['suppressed'],
                'rally_label': rs['label'],
                # None on success. When set, the served video is still the
                # OpenCV fallback codec and will not play in a browser; the UI
                # says so rather than showing a black player.
                'video_warning': video_warning,
            }
            _after_match_completed(vs)
        else:
            job['status'] = 'error'
            job['stage'] = 'error'
            tail = _log_tail(job.get('log_path', ''), n=40)
            job['message'] = f'分析失败 (exit={proc.returncode})\n{tail}'

    queued = not _job_slots.submit(job_id, start)
    return jsonify({'ok': True, 'job_id': job_id, 'queued': queued,
                    'position': _job_slots.position(job_id)})


@app.route('/api/status/<job_id>')
def api_status(job_id):
    """查询分析进度"""
    job = jobs.get(job_id)
    if not job:
        return jsonify({'status': 'not_found'}), 404
    return jsonify({
        'status': job.get('status'),
        'progress': job.get('progress', 0),
        'message': job.get('message', ''),
        'result': job.get('result'),
        'stage': job.get('stage'),
        'updated': job.get('updated'),
        'queue_position': _queue_position(job_id, job),
    })


@app.route('/api/jobs/slots')
def api_job_slots():
    """How many analyses run at once, and which are running or queued."""
    snapshot = _job_slots.snapshot()
    for key in ('running', 'queued'):         # only the jobs of matches this account may see
        snapshot[key] = [job_id for job_id in snapshot[key] if _job_visible(job_id, jobs.get(job_id))]
    return jsonify(snapshot)


@app.route('/api/jobs/<job_id>/cancel', methods=['POST'])
def api_job_cancel(job_id):
    """Drop a queued job before it starts; only a running train / relabel job can be stopped."""
    job = jobs.get(job_id)
    if not job:
        return jsonify({'error': '未知的任务 / unknown job'}), 404
    if job_id in _TRAINING_JOB_IDS and job.get('status') == 'running':
        return _cancel_running_training(job_id, job)
    # A paused job waiting to resume is queued too, but cancelling it would orphan its process.
    if job.get('status') != 'pending' or not _job_slots.cancel(job_id):
        return jsonify({'error': '任务不在队列中 / job is not queued'}), 409
    def flip():
        job['status'] = 'cancelled'
        job['stage'] = 'cancelled'
        job['message'] = ''
        job['updated'] = time.time()

    if job_id in _RELABEL_JOB_IDS:
        _settle_relabel(flip)         # saves while it was queued skipped their apply
    else:
        with _JOBS_LOCK:
            flip()
    return jsonify({'ok': True})


@app.route('/api/jobs/<job_id>/pause', methods=['POST'])
def api_job_pause(job_id):
    """Freeze a running analysis in place and hand its slot to the next queued job.

    The frozen process keeps its RAM and GPU memory, so no more jobs may be paused
    at once than run at once.
    """
    job = jobs.get(job_id)
    if not job:
        return jsonify({'error': '未知的任务 / unknown job'}), 404
    if job_id.startswith('strategy_'):  # Ollama would keep generating with no slot held
        return jsonify({'error': '策略报告不能暂停 / a strategy report cannot be paused'}), 409
    if job_id in _TRAINING_JOB_IDS:
        return jsonify({'error': '训练任务不能暂停 / a training job cannot be paused'}), 409
    with _JOBS_LOCK:
        proc = job.get('proc')
        if job.get('status') != 'running' or proc is None or proc.poll() is not None:
            return jsonify({'error': '只有正在分析的任务可以暂停 / only a running analysis can be paused'}), 409
        paused = sum(1 for j in list(jobs.values()) if j.get('status') in _PAUSED_JOB_STATUSES)
        if paused >= _job_slots.max_jobs:
            limit = _job_slots.max_jobs
            return jsonify({'error': f'最多同时暂停 {limit} 个任务，请先继续一个 / '
                                     f'at most {limit} jobs can be paused at once; resume one first'}), 409
        try:
            proc_control.suspend_tree(proc.pid)
        except Exception as exc:
            print(f'job {job_id} could not be paused ({type(exc).__name__})')
            return jsonify({'error': '无法暂停：任务可能刚刚结束 / could not pause: the job may have just ended'}), 409
        job['status'] = 'paused'
        job['message'] = '已暂停 / paused'
        job['updated'] = time.time()
        release = job.get('release')
    # Outside the lock: freeing the slot may start a queued job, which takes the lock.
    if release is not None:
        release()
    return jsonify({'ok': True})


@app.route('/api/jobs/<job_id>/resume', methods=['POST'])
def api_job_resume(job_id):
    """Continue a paused analysis now, or as soon as a slot frees (ahead of new jobs)."""
    job = jobs.get(job_id)
    if not job:
        return jsonify({'error': '未知的任务 / unknown job'}), 404
    proc = job.get('proc')

    def start(release):
        with _JOBS_LOCK:
            job.pop('resume_start', None)
            # The process ended while it waited (killed from outside): its tracker
            # sets the final status, so the slot just goes to the next job.
            if job.get('ended') or job.get('status') != 'resuming' or proc.poll() is not None:
                raise RuntimeError('job is no longer waiting to resume')
            try:
                proc_control.resume_tree(proc.pid)
            except Exception:
                # Still frozen: back to paused, so Resume can be tried again.
                job['status'] = 'paused'
                job['message'] = '无法继续，请重试 / could not resume; try again'
                job['updated'] = time.time()
                raise
            job['release'] = release
            job['status'] = 'running'
            job['message'] = '继续分析... / resuming...'
            job['updated'] = time.time()

    with _JOBS_LOCK:
        if job.get('status') != 'paused' or proc is None:
            return jsonify({'error': '任务未暂停 / job is not paused'}), 409
        if job.get('ended') or proc.poll() is not None:
            return jsonify({'error': '任务已结束 / the job has already ended'}), 409
        job['status'] = 'resuming'
        job['message'] = '等待空闲分析位以继续 / waiting for a free slot to resume'
        job['updated'] = time.time()
        job['resume_start'] = start
    queued = not _job_slots.submit(job_id, start, front=True)
    with _JOBS_LOCK:
        ended = job.get('ended')
        thaw_failed = not queued and job.get('status') == 'paused'
    if ended:
        # The tracker ended between the checks above and submit: drop the entry it could not see.
        _job_slots.cancel(job_id, start=start)
    if thaw_failed:
        return jsonify({'error': '无法继续，请重试 / could not resume; try again'}), 409
    return jsonify({'ok': True, 'queued': queued, 'position': _job_slots.position(job_id)})


@app.route('/api/clip', methods=['POST'])
def api_clip():
    """生成回合剪辑视频"""
    data = request.json
    video_name = data.get('video')
    mode = data.get('mode', 'highlights')
    padding = data.get('padding', 1.5)

    video_path = VIDEOS / video_name
    save_dir = OUTPUTS / video_path.stem
    rally_file = save_dir / 'rally_segments.json'

    if not rally_file.exists():
        return jsonify({'error': '还没有回合检测数据，请先运行分析'}), 400

    clip_output_dir = save_dir / 'clips'
    clip_output_dir.mkdir(exist_ok=True)
    # Re-segmenting marks the clips cut from the old segments stale: re-cut on request.
    stale_mark = clip_output_dir / '.stale'
    was_stale = stale_mark.is_file()
    if was_stale:
        for old_clip in clip_output_dir.glob('*.mp4'):
            try:
                old_clip.unlink()
            except OSError:
                pass

    env = os.environ.copy()
    env['PATH'] = f"{os.path.expanduser('~/.local/bin')}:{env.get('PATH', '')}"

    # 优先使用标注视频（有分析叠加层），否则回退到原始视频
    analyzed_video = save_dir / f'detect_{video_path.stem}.mp4'
    source_video = analyzed_video if analyzed_video.exists() else video_path

    cmd = [
        _venv_python, str(PROJECT_ROOT / 'clip_video.py'),
        '--video-path', str(source_video),
        '--rally-file', str(rally_file),
        '--output-dir', str(clip_output_dir),
        '--mode', mode,
        '--padding', str(padding),
    ]

    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300, cwd=str(PROJECT_ROOT), env=env)
        print(r.stdout)

        # 查找生成的剪辑文件
        clips = sorted(clip_output_dir.glob('*.mp4'))
        if was_stale and clips:
            try:
                stale_mark.unlink()
            except OSError:
                pass
        result = {
            'ok': True,
            'mode': mode,
            'clips': [{
                'name': c.name,
                'url': f'/api/output/{video_path.stem}/clips/{c.name}',
                'size_mb': round(c.stat().st_size / 1024 / 1024, 1),
            } for c in clips],
        }
        return jsonify(result)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


def _contained_output_file(video_name, subpath):
    """``OUTPUTS/<video_name>/<subpath>`` when it stays inside ``OUTPUTS/<video_name>``, else None.

    Both sides are resolved (outputs/ may be a junction to the NAS) and the folder name must be one
    plain path segment, so neither ``..`` nor an absolute ``subpath`` can reach another folder."""
    if (not video_name or '/' in video_name or '\\' in video_name or '..' in video_name
            or Path(video_name).name != video_name):
        return None
    try:
        base = (OUTPUTS / video_name).resolve()
        filepath = (OUTPUTS / video_name / subpath).resolve()
        filepath.relative_to(base)
    except (ValueError, OSError):
        return None
    return filepath


def _private_file(resp):
    """Videos, outputs and templates are per account: a shared cache must never keep them (range requests
    still work, ``conditional=True`` is unchanged)."""
    resp.headers['Cache-Control'] = 'private, no-store'
    return resp


@app.route('/api/output/<video_name>/<path:subpath>')
def serve_output(video_name, subpath):
    """提供输出文件，支持视频 Range 请求"""
    filepath = _contained_output_file(video_name, subpath)
    if filepath is None or not filepath.exists():
        return jsonify({'error': f'文件不存在: {subpath}'}), 404
    if (subpath.startswith('clips/') and filepath.suffix in ('.mp4', '.webm')
            and (OUTPUTS / video_name / 'clips' / '.stale').is_file()):
        return jsonify({'error': '回合已重新分段，请重新生成剪辑 / the rallies were re-segmented; generate the clips again',
                        'stale': True}), 404
    if filepath.suffix in ('.mp4', '.webm'):
        return _private_file(send_file(str(filepath), mimetype='video/mp4', conditional=True))
    if filepath.suffix == '.jsonl':
        return _private_file(send_file(str(filepath), mimetype='application/x-ndjson', conditional=True))
    return _private_file(send_file(str(filepath), conditional=True))


@app.route('/api/template/<video_name>')
def serve_template_image(video_name):
    """提供模板图片（用于手动标注）"""
    # Exactly _auto_<id> plus a known image suffix; the old prefix match could serve another video's image.
    if (not video_name or '/' in video_name or '\\' in video_name or '..' in video_name
            or Path(video_name).name != video_name):
        return jsonify({'error': '模板不存在'}), 404
    for suffix in ('.png', '.jpg', '.jpeg'):
        template = TEMPLATES / f'_auto_{video_name}{suffix}'
        if template.is_file():
            return _private_file(send_file(str(template)))
    return jsonify({'error': '模板不存在'}), 404


@app.route('/api/output/<video_name>/<path:subpath>', methods=['DELETE'])
def delete_output(video_name, subpath):
    """删除某个输出文件或整个输出目录"""
    if _safe_stem(video_name) is None:
        return jsonify({'error': '无效的删除请求'}), 400
    base = (OUTPUTS / video_name).resolve()
    filepath = (OUTPUTS / video_name / subpath).resolve()
    try:
        filepath.relative_to(base)
    except ValueError:
        return jsonify({'error': '无效的删除请求'}), 400
    if filepath.is_dir():
        shutil.rmtree(str(filepath))
    elif filepath.exists():
        filepath.unlink()
    return jsonify({'ok': True})


@app.route('/api/technique/<video_name>')
def api_technique(video_name):
    """Return technique summary + per-stroke reports for a video."""
    out_dir = OUTPUTS / video_name
    summary_path = out_dir / 'technique_summary.json'
    if not summary_path.exists():
        return jsonify({'error': '还没有技术分析数据，请先用 --analyze-technique 运行分析'}), 404

    try:
        with open(summary_path, encoding='utf-8') as f:
            summary = json.load(f)

        strokes = []
        strokes_path = out_dir / 'strokes.jsonl'
        if strokes_path.exists():
            with open(strokes_path, encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line:
                        strokes.append(json.loads(line))
    except Exception as e:
        return jsonify({'error': 'failed to read report'}), 500

    return jsonify({'summary': summary, 'strokes': strokes})


def _caller_can_write(video_name):
    """False when the signed-in caller has only read access to this video (a coach): a GET then never writes."""
    account = getattr(g, 'account', None)
    if account is None:
        return True
    return auth_access.match_access(auth_context.path(), account, video_name) != auth_access.READ


def _load_or_make_training_plan(video_name, weeks=4, force=False, save=True):
    out_dir = OUTPUTS / video_name
    plan_path = out_dir / 'training_plan.json'
    summary_path = out_dir / 'technique_summary.json'

    if plan_path.exists() and not force:
        try:
            with open(plan_path, encoding='utf-8') as f:
                return json.load(f), 200
        except Exception as e:
            return {'error': str(e)}, 500

    if not summary_path.exists():
        return {'error': '没有技术分析数据，无法生成训练计划'}, 404

    try:
        with open(summary_path, encoding='utf-8') as f:
            summary = json.load(f)
        plan = generate_plan(summary, weeks=weeks)
        if save:
            write_json(str(plan_path), plan)
    except Exception as e:
        return {'error': str(e)}, 500

    return plan, 200


@app.route('/api/training-plan/<video_name>', methods=['GET'])
def api_training_plan(video_name):
    plan, status = _load_or_make_training_plan(video_name, save=_caller_can_write(video_name))
    return jsonify(plan), status


@app.route('/api/training-plan/<video_name>', methods=['POST'])
def api_training_plan_regenerate(video_name):
    data = request.json or {}
    try:
        weeks = int(data.get('weeks', 4))
    except (TypeError, ValueError):
        return jsonify({'error': 'weeks 必须是整数'}), 400
    plan, status = _load_or_make_training_plan(video_name, weeks=weeks, force=True)
    return jsonify(plan), status


@app.route('/api/posture/<video_name>')
def api_posture(video_name):
    """Return drill summary + per-rep reports for a posture-drill video."""
    out_dir = OUTPUTS / video_name / 'posture'
    summary_path = out_dir / 'drill_summary.json'
    if not summary_path.exists():
        return jsonify({'error': '还没有姿态训练分析数据，请先运行姿态分析'}), 404
    try:
        with open(summary_path, encoding='utf-8') as f:
            summary = json.load(f)
        reps = []
        reps_path = out_dir / 'drill_reps.jsonl'
        if reps_path.exists():
            with open(reps_path, encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line:
                        reps.append(json.loads(line))
        return jsonify({'summary': summary, 'reps': reps})
    except Exception as e:
        return jsonify({'error': 'failed to read report'}), 500


@app.route('/api/posture-rep-clip/<video_name>', methods=['POST'])
def api_posture_rep_clip(video_name):
    """On-demand ffmpeg crop of a single rep window from the annotated posture video."""
    data = request.get_json(silent=True) or {}
    rep_id = data.get('rep_id')
    if rep_id is None:
        return jsonify({'error': '需要 rep_id'}), 400
    out_dir = OUTPUTS / video_name / 'posture'
    reps_path = out_dir / 'drill_reps.jsonl'
    if not reps_path.exists():
        return jsonify({'error': '没有 rep 数据'}), 404
    rep = None
    try:
        with open(reps_path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                r = json.loads(line)
                if str(r.get('rep_id')) == str(rep_id):
                    rep = r
                    break
    except Exception:
        return jsonify({'error': 'rep 数据读取失败'}), 500
    if rep is None:
        return jsonify({'error': 'rep 不存在'}), 404
    video_file = out_dir / ('detect_' + video_name + '.mp4')
    if not video_file.exists():
        return jsonify({'error': '没有标注视频'}), 404
    fps = 30.0
    meta_path = out_dir / 'metadata.json'
    if meta_path.exists():
        try:
            with open(meta_path, encoding='utf-8') as f:
                fps = (json.load(f).get('video', {}) or {}).get('fps') or 30.0
        except Exception:
            fps = 30.0
    start, duration = _rep_clip_window(rep.get('contact_frame', 0), fps)
    clip_dir = out_dir / 'rep_clips'
    clip_dir.mkdir(exist_ok=True)
    out_file = clip_dir / ('rep_' + str(rep_id) + '.mp4')
    ffmpeg_bin = shutil.which('ffmpeg') or 'ffmpeg'
    try:
        subprocess.run([ffmpeg_bin, '-y', '-ss', str(start), '-i', str(video_file),
                        '-t', str(duration), '-c:v', 'libx264', '-preset', 'fast',
                        '-crf', '23', '-movflags', '+faststart', str(out_file)],
                       check=True, capture_output=True, timeout=120)
    except Exception as e:
        return jsonify({'error': 'ffmpeg 失败: ' + str(e)}), 500
    return jsonify({'ok': True,
                    'url': '/api/output/' + video_name + '/posture/rep_clips/rep_' + str(rep_id) + '.mp4'})


@app.route('/api/delete-preview/<video_name>')
def api_delete_preview(video_name):
    """What a delete scope would remove: disjoint groups with file counts + sizes."""
    scope = request.args.get('scope', '')
    stem = _safe_stem(video_name)
    if stem is None or scope not in _DELETE_SCOPES:
        return jsonify({'error': '无效的删除请求'}), 400
    rows = []
    total_files = 0
    total_size = 0.0
    for key, paths in _delete_groups(stem, scope):
        files, size_mb = _paths_stats(paths)
        if files:
            rows.append({'key': key, 'files': files, 'size_mb': size_mb})
            total_files += files
            total_size += size_mb
    return jsonify({'ok': True, 'scope': scope, 'groups': rows,
                    'total_files': total_files, 'total_size_mb': round(total_size, 1)})


def _forget_rally_labels(stem, strict=False):
    """Remove the owner's rally labels of a deleted video; never fatal (like the tag cleanup) unless ``strict``."""
    with _RALLY_LABELS_LOCK:
        try:
            (RALLY_LABELS_DIR / f'{stem}.json').unlink(missing_ok=True)
        except OSError as exc:
            if strict:
                raise
            print(f'Rally label cleanup skipped for {stem}: {exc}')


def _forget_stroke_labels(stem, strict=False):
    """Remove the owner's stroke labels of a deleted video; never fatal unless ``strict``."""
    with _STROKE_LABELS_LOCK:
        try:
            (STROKE_LABELS_DIR / f'{stem}.json').unlink(missing_ok=True)
        except OSError as exc:
            if strict:
                raise
            print(f'Stroke label cleanup skipped for {stem}: {exc}')


def _forget_match_row(stem, strict=False):
    """Mark a deleted match's row deleted (a legacy row is dropped: a later CLI run may reuse the stem).

    A new upload's row stays, soft-deleted, so deleting it does not hand back the month's free upload.
    Never fatal (unless ``strict``): the files are already gone and a deleted row is invisible to everyone."""
    try:
        auth_matches.mark_deleted(auth_context.path(), stem)
    except Exception as exc:
        if strict:
            raise
        print(f'Match row cleanup skipped for {stem}: {type(exc).__name__}')


def _forget_match_record(stem, strict=False):
    """Drop ``stem``'s match record from the athlete store after its video is deleted.

    The same contract as the tag cleanup in ``api_delete``: never raises (the
    files are already gone), writes only when a record exists, and skips a
    corrupt or unreadable store entirely -- no write, no backup -- since a
    video delete carries no data worth replacing the file for.

    A deleted primary of a split match takes its parts' links with it (they would
    dangle); the parts' own videos and analyses are untouched, they are just no
    longer linked. A deleted part only loses its own link.
    """
    with _ATHLETES_LOCK:
        try:
            data = libathletes.load_for_update(ATHLETES_PATH)
        except (libathletes.StoreCorrupt, OSError) as exc:
            if strict:
                raise
            print(f'Match record cleanup skipped for {stem}: {type(exc).__name__}')
            return
        if stem not in data['matches'] and not libathletes.has_parts(data, stem):
            return
        try:
            libathletes.save(libathletes.set_match(data, stem, None), ATHLETES_PATH)
        except OSError as exc:
            if strict:
                raise
            print(f'Match record cleanup skipped for {stem}: {exc}')


@app.route('/api/delete/<video_name>', methods=['POST'])
def api_delete(video_name):
    """Permanently delete a scope's files. 409 while an analysis job runs on the video."""
    data = request.get_json(silent=True) or {}
    scope = data.get('scope', '')
    stem = _safe_stem(video_name)
    if stem is None or scope not in _DELETE_SCOPES:
        return jsonify({'error': '无效的删除请求'}), 400
    if _running_job_for(stem):
        return jsonify({'error': '该视频正在分析中，请等待完成后再删除'}), 409
    try:
        deleted = _remove_scope_files(stem, scope)
        if scope == 'all':
            _forget_match_traces(stem)
    except Exception:
        return jsonify({'error': '删除失败'}), 500
    return jsonify({'ok': True, 'scope': scope, 'deleted_files': deleted})


def _remove_scope_files(stem, scope, ci=False):
    """Delete the files of one delete scope of a video; returns how many files went. For scope "all" the
    outputs folder goes too once it is empty. Shared by ``/api/delete`` and "delete my data" (auth/deletion.py,
    ``ci=True``)."""
    deleted = 0
    groups = sorted(_delete_groups(stem, scope, ci), key=lambda g: g[0] == 'source')
    for _key, paths in groups:
        for p in paths:
            if p.is_dir():
                deleted += sum(1 for f in p.rglob('*') if f.is_file())
                shutil.rmtree(str(p))
            elif p.is_file():
                p.unlink()
                deleted += 1
    # For scope "all", also delete the parent outputs directory
    if scope == 'all':
        out_dir = OUTPUTS / stem
        if ci and OUTPUTS.is_dir() and not out_dir.is_dir():
            out_dir = next((c for c in OUTPUTS.iterdir() if c.is_dir() and c.name.lower() == stem.lower()),
                           out_dir)
        if out_dir.is_dir() and not list(out_dir.iterdir()):
            shutil.rmtree(str(out_dir))
    return deleted


def _match_leftovers(stem):
    """Paths that still belong to this match after a delete, matched ignoring case (videos, templates, outputs
    folder). Empty when everything is gone."""
    left = [p for _key, group in _delete_groups(stem, 'all', ci=True) for p in group]
    if OUTPUTS.is_dir():
        left += [c for c in OUTPUTS.iterdir() if c.name.lower() == stem.lower()]
    return left


def _purge_match(stem):
    """All of one match for delete my data (auth/deletion.py): its files, then every trace. Strict: any step
    that fails raises (the delete stays open and the sweeper retries), and the match row is the last thing to
    go so a retry can still find the match."""
    _remove_scope_files(stem, 'all', ci=True)
    left = _match_leftovers(stem)
    if left:
        raise RuntimeError(f'{len(left)} file(s) of a match are still there after the delete')
    _forget_match_traces(stem, strict=True)


def _erase_athlete(athlete_id):
    """Remove an athlete from athletes.json and clear every reference to it in the match records (the matches
    stay). Raises when the store cannot be read or written: the caller leaves the delete open for the sweeper.
    A corrupt store raises too: a delete must never replace it with an empty one."""
    with _ATHLETES_LOCK:
        data = libathletes.load_for_update(ATHLETES_PATH)
        if athlete_id not in data['athletes']:
            return
        data, _cleared = libathletes.erase_athlete(data, athlete_id)
        libathletes.save(data, ATHLETES_PATH)


def _match_file_stats(stem):
    """``(files, size MB)`` a full delete of this video would remove."""
    paths = [p for _key, group in _delete_groups(stem, 'all', ci=True) for p in group]
    return _paths_stats(paths)


def _match_jobs_active(stem):
    """True while a match, posture or strategy job of this video is queued, running or paused."""
    if _running_job_for(stem):
        return True
    for job_id in (stem, 'posture_' + stem, 'strategy_' + stem):
        job = jobs.get(job_id)
        if isinstance(job, dict) and job.get('status') in _ACTIVE_JOB_STATUSES:
            return True
    with _STROKE_LABELS_LOCK:                      # a relabel / re-segment child owns this result's files
        return bool(_models_updating(stem))


def _deletion_hooks():
    return auth_deletion.Hooks(purge_match=_purge_match, forget_athlete=_erase_athlete,
                               stats=_match_file_stats, active=_match_jobs_active)


def _sweep_deletions_at_startup():
    """Finish any "delete my data" that was interrupted (a log row with no done_at). Never fatal."""
    try:
        closed = auth_deletion.sweep(AUTH_DB_PATH, _deletion_hooks())
        if closed:
            print(f'Delete my data: finished {closed} interrupted delete(s)')
    except Exception as exc:
        print(f'Delete my data sweep skipped: {type(exc).__name__}')


def _forget_match_traces(stem, strict=False):
    """Everything about a fully deleted video that is not a file in its own folders: finished jobs, the tags
    entry, the match record, the owner's labels and the account row. Never fatal (the files are already gone),
    except with ``strict`` (delete my data): then a tag, record, label or row cleanup that fails raises, and the
    match row is dealt with last so a retry can still reach the rest."""
    for stale_id in (stem, 'posture_' + stem, 'strategy_' + stem):
        job = jobs.get(stale_id)
        if job and job.get('status') not in _ACTIVE_JOB_STATUSES:
            jobs.pop(stale_id, None)
    # Tags belong to the video, so they go only when the video does.
    # Never fatal: the files are already deleted by this point, and
    # reporting the delete as failed over a tag-store hiccup would be
    # worse than a stale entry, which is invisible anyway (a deleted
    # video has no /api/videos row to carry it). A corrupt or
    # unreadable store is skipped entirely -- no write, no backup --
    # unlike a user's own tag edit (_tags_for_edit), which is allowed
    # to replace a corrupt file: a video delete carries no new tag
    # data worth trading the old file away for.
    with _TAGS_LOCK:
        try:
            data = libtags.load_for_update(TAGS_PATH)
        except (libtags.StoreCorrupt, OSError) as exc:
            if strict:
                raise
            print(f'Tag cleanup skipped for {stem}: {exc}')
        else:
            if stem in data:
                try:
                    libtags.save(libtags.forget(data, stem), TAGS_PATH)
                except OSError as exc:
                    if strict:
                        raise
                    print(f'Tag cleanup skipped for {stem}: {exc}')
    _forget_match_record(stem, strict=strict)
    _forget_rally_labels(stem, strict=strict)
    _forget_stroke_labels(stem, strict=strict)
    _forget_match_row(stem, strict=strict)


def _load_or_make_posture_plan(video_name, weeks=4, force=False, save=True):
    out_dir = OUTPUTS / video_name / 'posture'
    plan_path = out_dir / 'training_plan.json'
    summary_path = out_dir / 'drill_summary.json'
    if plan_path.exists() and not force:
        try:
            with open(plan_path, encoding='utf-8') as f:
                return json.load(f), 200
        except Exception as e:
            return {'error': str(e)}, 500
    if not summary_path.exists():
        return {'error': '没有姿态分析数据，无法生成训练计划'}, 404
    try:
        with open(summary_path, encoding='utf-8') as f:
            summary = json.load(f)
        plan = generate_plan(summary, weeks=weeks)
        if save:
            write_json(str(plan_path), plan)
        return plan, 200
    except Exception as e:
        return {'error': str(e)}, 500


@app.route('/api/posture-plan/<video_name>', methods=['GET'])
def api_posture_plan(video_name):
    plan, status = _load_or_make_posture_plan(video_name, save=_caller_can_write(video_name))
    return jsonify(plan), status


@app.route('/api/posture-plan/<video_name>', methods=['POST'])
def api_posture_plan_regenerate(video_name):
    data = request.json or {}
    try:
        weeks = int(data.get('weeks', 4))
    except (TypeError, ValueError):
        return jsonify({'error': 'weeks 必须是整数'}), 400
    plan, status = _load_or_make_posture_plan(video_name, weeks=weeks, force=True)
    return jsonify(plan), status


@app.route('/api/posture/analyze', methods=['POST'])
def api_posture_analyze():
    data = request.json or {}
    video_name = data.get('video')
    stroke_type = data.get('stroke_type')
    dominant = data.get('dominant_hand', 'right')
    pose_family = data.get('pose_family', 'yolo-pose')
    report_llm = data.get('report_llm', 'off')
    if pose_family not in ('yolo-pose', 'rtmpose', 'rtmo'):
        return jsonify({'error': 'invalid pose_family'}), 400
    if not video_name or stroke_type not in ('high_clear', 'smash', 'drop_shot', 'serve'):
        return jsonify({'error': '需要 video 和有效的 stroke_type'}), 400

    video_path = VIDEOS / video_name
    if not video_path.exists():
        return jsonify({'error': '视频不存在'}), 404

    save_dir = OUTPUTS / video_path.stem / 'posture'
    save_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        _venv_python, str(PROJECT_ROOT / 'main_posture.py'),
        '--video-path', str(video_path),
        '--stroke-type', stroke_type,
        '--dominant-hand', dominant,
        '--pose-family', pose_family,
        '--output-dir', str(save_dir),
        '--display', 'false',
        '--report-llm', report_llm,
    ]

    racket_weights = _racket_weights()
    if racket_weights:
        cmd += ['--racket-model', racket_weights]

    quality_weights = _quality_weights()
    if quality_weights:
        cmd += ['--quality-model', quality_weights]

    # Resolved server-side like every other model path: the checkpoint is
    # unpickled by torch.load, so a request must never be able to name the file.
    lift_weights = _lift_weights()
    if lift_weights:
        cmd += ['--lift-model', lift_weights]
        lift_device = data.get('lift_device', 'auto')
        if lift_device in ('auto', 'cpu', 'cuda'):
            cmd += ['--lift-device', lift_device]

    job_id = 'posture_' + video_path.stem
    job = {'status': 'pending', 'progress': 0, 'message': '准备启动...',
           'video_name': video_path.stem, 'match_stem': video_path.stem, 'save_dir': str(save_dir),
           'updated': time.time()}
    if not _register_job(job_id, job):
        return jsonify(_JOB_BUSY), 409

    def start(release):
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, cwd=str(PROJECT_ROOT), env=os.environ.copy())
        except Exception:
            _fail_job(job, '姿态分析无法启动 / posture analysis could not start')
            raise
        job['proc'] = proc
        _mark_running(job, '姿态分析中...')
        _start_tracker(job_id, job, track, proc, None, release)

    def track(proc, _log_fh):
        job['stage'] = 'loading'
        for line in proc.stdout:
            parsed = _parse_progress_line(line)
            if parsed:
                job['progress'], job['stage'] = parsed[0], parsed[1]
        proc.wait()
        if proc.returncode == 0:
            job['stage'] = 'encoding'
            job['progress'] = max(job.get('progress', 0), 96)
            job['message'] = '完成!'
            vs = video_path.stem
            sd = str(save_dir)
            raw = os.path.join(sd, 'detect_' + vs + '.mp4')
            h264 = os.path.join(sd, 'detect_' + vs + '_h264.mp4')
            ffmpeg_bin = shutil.which('ffmpeg') or 'ffmpeg'
            try:
                subprocess.run([ffmpeg_bin, '-y', '-i', raw, '-c:v', 'libx264',
                                '-preset', 'fast', '-crf', '23', '-movflags', '+faststart', h264],
                               check=True, capture_output=True, timeout=600)
                if os.path.exists(h264) and os.path.getsize(h264) > 0:
                    os.replace(h264, raw)
            except Exception as e:
                print('posture ffmpeg re-encode failed: ' + str(e))
            job['status'] = 'completed'
            job['progress'] = 100
            job['stage'] = 'done'
            job['result'] = {'video_name': vs,
                             'output_video': '/api/output/' + vs + '/posture/detect_' + vs + '.mp4'}
        else:
            job['status'] = 'error'
            job['stage'] = 'error'
            job['message'] = '姿态分析失败 (exit=' + str(proc.returncode) + ')'

    queued = not _job_slots.submit(job_id, start)
    return jsonify({'ok': True, 'job_id': job_id, 'queued': queued,
                    'position': _job_slots.position(job_id)})


@app.route('/api/posture-analyze-status/<job_id>')
def api_posture_analyze_status(job_id):
    job = jobs.get(job_id)
    if not job:
        return jsonify({'status': 'not_found'}), 404
    return jsonify({'status': job.get('status'), 'progress': job.get('progress', 0),
                    'message': job.get('message', ''), 'result': job.get('result'),
                    'stage': job.get('stage'), 'updated': job.get('updated'),
                    'queue_position': _queue_position(job_id, job)})


_REPORT_LANGS = ("en", "zh-Hant", "zh-Hans")


@app.route('/api/posture-report/<video_name>')
def api_posture_report(video_name):
    lang = request.args.get('lang', 'en')
    if lang not in _REPORT_LANGS:
        return jsonify({'error': 'invalid lang'}), 400
    path = OUTPUTS / video_name / 'posture' / ('coach_report_' + lang + '.json')
    if not path.exists():
        return jsonify({'error': '还没有教练报告，请先运行姿态分析'}), 404
    try:
        with open(path, encoding='utf-8') as f:
            return jsonify(json.load(f))
    except Exception as e:
        return jsonify({'error': 'failed to read report'}), 500


# ═══════════════════════════════════════════════════════════════════════════
# Static page
# ═══════════════════════════════════════════════════════════════════════════

@app.route('/')
def index():
    # return (PROJECT_ROOT / 'web_ui.html').read_text(encoding='utf-8')
    return (PROJECT_ROOT / 'kestrel.html').read_text(encoding='utf-8')


@app.route('/healthz')
def healthz():
    """Liveness for the container healthcheck: public and carries no data."""
    return jsonify({'ok': True})


@app.route('/kestrel')
def kestrel():
    return (PROJECT_ROOT / 'kestrel.html').read_text(encoding='utf-8')


# Installed after every route is registered; the policy table lists them all and the enforcer fails
# closed on an endpoint it does not know (tests/test_auth_route_coverage.py).
auth_context = auth_enforce.install(app, db_path=lambda: AUTH_DB_PATH, job_match=lambda job_id: _job_match(job_id))


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('--port', type=int, default=5050)
    p.add_argument('--host', default='0.0.0.0')
    args = p.parse_args()
    state_preflight.ensure_or_exit(roots={'videos': VIDEOS, 'outputs': OUTPUTS, 'data': DATA},
                                   root=STATE_ROOT)
    auth_db.ensure_schema(AUTH_DB_PATH)
    _bind_warning = auth_config.bind_warning(args.host)
    if _bind_warning:
        print(_bind_warning)
    from badminton_analysis.auth import accounts as auth_accounts
    if auth_accounts.legacy_owner(AUTH_DB_PATH) is None:
        print('No owner account yet, so nobody can sign in. Run '
              'python -m badminton_analysis.auth.migrate --owner-email <your email> (docs/runbooks/pilot-accounts.md)')
    _recover_resegment_at_startup()
    _sweep_deletions_at_startup()
    try:   # one-time: filled rows of the DJI stroke-label sheet become owner labels
        with _STROKE_LABELS_LOCK:
            from badminton_analysis.stroke import owner_labels as _owner_labels
            _owner_labels.import_sheet(OUTPUTS / 'dji-stroke-labels' / 'LABELS.md',
                                       STROKE_LABELS_DIR, OUTPUTS)
    except Exception as exc:
        print(f'Stroke label sheet import skipped: {exc}')

    print(f'''
╔══════════════════════════════════════════╗
║  🏸  Good Badminton Web Frontend       ║
║  打开浏览器访问: http://{args.host}:{args.port}  ║
╚══════════════════════════════════════════╝
''')
    app.run(host=args.host, port=args.port, debug=False)
