"""The route policy table: the whole access-control surface of the server in one file (spec 5.2).

``POLICIES[endpoint]`` is a ``Policy(level, target, admin, listing)``. An endpoint missing from the
table is refused with a 500 by the enforcer (fail closed), and ``tests/test_auth_route_coverage.py``
fails when a route and the table disagree. Levels are the final ones of the design even where PR 1
enforced by ``access.py`` (uploader, grants, legacy-owner fallback).
"""
from dataclasses import dataclass
from typing import Optional

PUBLIC = 'public'            # no session needed
PRE_TERMS = 'pre_terms'      # signed in; allowed before the terms are accepted
SIGNED_IN = 'signed_in'
MATCH_READ = 'match_read'
MATCH_WRITE = 'match_write'
PROFILE_READ = 'profile_read'
PROFILE_WRITE = 'profile_write'
ADMIN = 'admin'

LEVELS = (PUBLIC, PRE_TERMS, SIGNED_IN, MATCH_READ, MATCH_WRITE, PROFILE_READ, PROFILE_WRITE, ADMIN)
READ_LEVELS = (PUBLIC, PRE_TERMS, SIGNED_IN, MATCH_READ, PROFILE_READ)
WRITE_LEVELS = (MATCH_WRITE, PROFILE_WRITE, ADMIN)

# Jobs that are not about one match: admin only (app.py keeps the same tuple).
TRAINING_JOB_IDS = ('train_strokes', 'relabel_strokes', 'train_rally', 'resegment_rallies')


@dataclass(frozen=True)
class Target:
    """Where the enforcer finds the match or profile a request names.

    ``kind``: 'match' | 'profile' | 'job'. ``source``: 'url' (route argument), 'json' (body field),
    'form' (multipart field). ``key``: the argument or field name. ``suffixes``: extra endings the route
    accepts after the id and the enforcer strips (the strategy report's ``.md`` / ``.html`` exports)."""
    kind: str
    source: str
    key: str
    suffixes: tuple = ()


@dataclass(frozen=True)
class Policy:
    level: str
    target: Optional[Target] = None
    admin: bool = False          # also needs is_admin (labels: admin and the match)
    listing: Optional[str] = None   # a listing the route filters itself to the account's visible ids
    optional: bool = False       # the target may be absent from the request (then nothing is checked)
    second: Optional[Target] = None   # a second target, a profile, checked the same way (always optional)


def url_match(key='video_name', suffixes=()):
    return Target('match', 'url', key, tuple(suffixes))


def json_match(key='video'):
    return Target('match', 'json', key)


def url_job(key='job_id'):
    return Target('job', 'url', key)


def url_profile(key='athlete_id'):
    return Target('profile', 'url', key)


def form_profile(key='profile_id'):
    return Target('profile', 'form', key)


def json_profile(key='profile_id'):
    return Target('profile', 'json', key)


def strip_video_ext(name):
    """``clip.mp4`` -> ``clip``; a name without a video extension is returned as it is."""
    if isinstance(name, str):
        lowered = name.lower()
        for ext in ('.mp4', '.mov', '.avi', '.mkv', '.webm'):
            if lowered.endswith(ext):
                return name[:-len(ext)]
    return name


def job_target(job_id, match_of=None):
    """``(kind, value)`` for a job id: ``('training', id)`` for the admin-only jobs, ``('match', stem)`` from
    the stem recorded on the job when it was queued (``match_of(job_id)``), ``('unknown', None)`` when no
    such job is known. The id itself is never parsed: a video named ``posture_x.mp4`` has the match job
    ``posture_x``, which is not the posture job of match ``x``."""
    if job_id in TRAINING_JOB_IDS:
        return 'training', job_id
    stem = match_of(job_id) if match_of is not None and isinstance(job_id, str) else None
    if isinstance(stem, str) and stem:
        return 'match', stem
    return 'unknown', None


def _p(level, target=None, **kw):
    return Policy(level, target, **kw)


_PUBLIC = _p(PUBLIC)
_ADMIN = _p(ADMIN)
_READ = _p(MATCH_READ, url_match())
_WRITE = _p(MATCH_WRITE, url_match())
_STEM_READ = _p(MATCH_READ, url_match('stem'))
_STEM_WRITE = _p(MATCH_WRITE, url_match('stem'))
_JSON_WRITE = _p(MATCH_WRITE, json_match())

POLICIES = {
    # page shell and static files: the login screen must load before anyone is signed in
    'index': _PUBLIC,
    'kestrel': _PUBLIC,
    'static': _PUBLIC,
    'healthz': _PUBLIC,
    # sign-in
    'auth.verify_page': _PUBLIC,
    'auth.request_link': _PUBLIC,
    'auth.verify': _PUBLIC,
    'auth.me': _p(PRE_TERMS),
    'auth.logout': _p(PRE_TERMS),
    'auth.consents': _p(PRE_TERMS),
    # library
    'api_videos': _p(SIGNED_IN, listing='videos'),
    'api_stats': _p(SIGNED_IN, listing='stats'),
    'api_models': _p(SIGNED_IN),
    # the profile is optional (a match with no profile is its uploader's alone); a given one needs profile_write
    'api_upload': _p(PROFILE_WRITE, form_profile(), optional=True),
    'api_set_video_tags': _WRITE,
    'api_rename_tag': _ADMIN,
    'api_delete_tag': _ADMIN,
    # analysis
    'api_detect': _JSON_WRITE,
    'api_manual_annotate': _JSON_WRITE,
    'api_analyze': _JSON_WRITE,
    'api_clip': _JSON_WRITE,
    'api_posture_analyze': _JSON_WRITE,
    'api_status': _p(MATCH_READ, url_job()),
    'api_posture_analyze_status': _p(MATCH_READ, url_job()),
    'api_job_cancel': _p(MATCH_WRITE, url_job()),
    'api_job_pause': _p(MATCH_WRITE, url_job()),
    'api_job_resume': _p(MATCH_WRITE, url_job()),
    'api_job_slots': _p(SIGNED_IN, listing='slots'),
    'insights.list_jobs': _p(SIGNED_IN, listing='jobs'),
    # results
    'serve_output': _READ,
    'serve_template_image': _READ,
    'delete_output': _WRITE,
    'api_delete': _WRITE,
    'api_delete_preview': _WRITE,
    'api_technique': _READ,
    'api_training_plan': _READ,
    'api_posture': _READ,
    'api_posture_plan': _READ,
    'api_posture_report': _READ,
    'api_training_plan_regenerate': _WRITE,
    'api_posture_plan_regenerate': _WRITE,
    'api_posture_rep_clip': _WRITE,
    # athletes, squads and match records
    'athletes.list_athletes': _p(SIGNED_IN, listing='athletes'),
    'athletes.create_athlete': _ADMIN,
    'athletes.update_athlete': _p(PROFILE_WRITE, url_profile()),
    'athletes.delete_athlete': _p(PROFILE_WRITE, url_profile(), admin=True),
    'athletes.create_squad': _ADMIN,
    'athletes.update_squad': _ADMIN,
    'athletes.delete_squad': _ADMIN,
    'athletes.get_match': _STEM_READ,
    'athletes.put_match': _STEM_WRITE,
    # insights
    'insights.insights_overview': _p(SIGNED_IN, listing='overview'),
    'insights.insights_video': _STEM_READ,
    'insights.insights_landings': _STEM_READ,
    # labels: reading is per match; writing is the owner's (admin) so retraining sees only owner labels
    'rally_labels.get_labels': _STEM_READ,
    'rally_labels.put_labels': _p(MATCH_WRITE, url_match('stem'), admin=True),
    'stroke_labels.get_labels': _STEM_READ,
    'stroke_labels.put_labels': _p(MATCH_WRITE, url_match('stem'), admin=True),
    # strategy report
    'strategy.get_strategy': _p(MATCH_READ, url_match('stem', suffixes=('.md', '.html'))),
    'strategy.regenerate': _STEM_WRITE,
    # profiles (PR 2): the account's own list and create; assigning a match to a profile needs both
    'profiles.list_profiles': _p(SIGNED_IN),
    'profiles.create_profile': _p(SIGNED_IN),
    'profiles.set_match_profile': _p(MATCH_WRITE, url_match('match_id'), second=json_profile()),
    # sharing with a coach and delete my data (PR 3): the owner or guardian of the profile only
    'profiles.list_shares': _p(PROFILE_WRITE, url_profile('profile_id')),
    'profiles.add_share': _p(PROFILE_WRITE, url_profile('profile_id')),
    'profiles.revoke_share': _p(PROFILE_WRITE, url_profile('profile_id')),
    'profiles.delete_preview': _p(PROFILE_WRITE, url_profile('profile_id')),
    'profiles.delete_profile': _p(PROFILE_WRITE, url_profile('profile_id')),
    # models
    'stroke_model.get_model': _ADMIN,
    'stroke_model.retrain': _ADMIN,
    'stroke_model.do_rollback': _ADMIN,
    'rally_model.get_model': _ADMIN,
    'rally_model.retrain': _ADMIN,
    'rally_model.do_rollback': _ADMIN,
}

# Unsafe-method routes that are allowed a read level (no data of anyone's is changed by them).
UNSAFE_READ_ALLOWED = frozenset({'auth.request_link', 'auth.verify', 'auth.logout', 'auth.consents',
                                 'profiles.create_profile'})   # creates a profile of the caller's own account
