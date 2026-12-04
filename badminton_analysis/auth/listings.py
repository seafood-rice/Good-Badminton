"""What the library listings show an account that is not the legacy owner (PR 1).

Until registered matches exist (PR 2) the listings cannot be filtered per account, so the enforcer
answers them from here instead of running the route: the legacy owner gets the real payload, every
other account an empty payload of the same shape. Fail closed: nothing from disk or the job table
is read for those accounts.
"""
from flask import jsonify, request

from badminton_analysis.insights import aggregate
from badminton_analysis.library import athletes as libathletes

_NOT_FOUND = {'error': '未找到 / not found'}
_BAD_RANGE = {'error': '日期范围无效 / invalid range'}


def _videos():
    return jsonify([])


def _stats():
    return jsonify({'videos': 0, 'analyzed': 0, 'rallies': 0, 'avg_technique_score': None})


def _overview():
    athlete = request.args.get('athlete') or None
    squad = request.args.get('squad') or None
    range_ = request.args.get('range') or '30d'
    try:
        return jsonify(aggregate.overview([], libathletes.empty(), athlete=athlete, squad=squad,
                                          range_=range_))
    except LookupError:        # an athlete or squad this account cannot see
        return jsonify(_NOT_FOUND), 404
    except ValueError:
        return jsonify(_BAD_RANGE), 400


def _jobs():
    return jsonify([])


def _slots():
    return jsonify({'max_jobs': 0, 'running': [], 'queued': []})


def _athletes():
    return jsonify({'athletes': [], 'squads': []})


EMPTY = {'videos': _videos, 'stats': _stats, 'overview': _overview, 'jobs': _jobs,
         'slots': _slots, 'athletes': _athletes}


def empty_response(kind):
    return EMPTY[kind]()
