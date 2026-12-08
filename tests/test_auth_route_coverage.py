"""Every route has a declared access policy, and the policy is applied (spec 5.3).

The table in badminton_analysis/auth/policies.py is the whole access-control surface, so this file
is what keeps it honest: add a route and forget its policy, and these tests fail.
"""
import re

from flask import Flask

import app as webapp
from badminton_analysis.auth import enforce, policies
from badminton_analysis.auth.policies import (ADMIN, MATCH_READ, MATCH_WRITE, POLICIES, PROFILE_READ,
                                              PROFILE_WRITE, PUBLIC, READ_LEVELS, UNSAFE_READ_ALLOWED)

SAFE = {'GET', 'HEAD', 'OPTIONS'}
TARGET_LEVELS = (MATCH_READ, MATCH_WRITE, PROFILE_READ, PROFILE_WRITE)


def _routes():
    out = []
    for rule in webapp.app.url_map.iter_rules():
        for method in sorted(rule.methods - {'HEAD', 'OPTIONS'}):
            out.append((rule.endpoint, method, rule.rule))
    return sorted(out)


def _url(rule):
    def fill(match):
        return 'a/b' if match.group(1) == 'path' else 'x'
    return re.sub(r'<(?:(\w+):)?\w+>', fill, rule)


def _call(client, method, rule):
    return client.open(_url(rule), method=method, json={}) if method != 'GET' else client.get(_url(rule))


def test_every_endpoint_has_a_policy_and_every_policy_a_route():
    endpoints = {rule.endpoint for rule in webapp.app.url_map.iter_rules()}
    assert endpoints - set(POLICIES) == set(), 'routes without a policy'
    assert set(POLICIES) - endpoints == set(), 'policies for routes that do not exist'


def test_policies_use_known_levels_and_targets():
    for endpoint, policy in POLICIES.items():
        assert policy.level in policies.LEVELS, endpoint
        if policy.level in TARGET_LEVELS:
            assert policy.target is not None, f'{endpoint}: a match/profile level needs a target'
        if policy.target is not None:
            assert policy.target.kind in ('match', 'profile', 'job')
            assert policy.target.source in ('url', 'json', 'form')


def test_url_targets_name_real_route_arguments():
    args = {rule.endpoint: set(rule.arguments) for rule in webapp.app.url_map.iter_rules()}
    for endpoint, policy in POLICIES.items():
        if policy.target is not None and policy.target.source == 'url':
            assert policy.target.key in args[endpoint], endpoint


def test_unsafe_methods_never_have_a_read_level_unless_listed():
    for endpoint, method, _rule in _routes():
        if method in SAFE:
            continue
        policy = POLICIES[endpoint]
        if endpoint in UNSAFE_READ_ALLOWED:
            continue
        assert policy.level not in READ_LEVELS, f'{method} {endpoint} is {policy.level}'


def test_training_job_ids_match_app():
    assert tuple(policies.TRAINING_JOB_IDS) == tuple(webapp._TRAINING_JOB_IDS)


def test_every_non_public_route_answers_anonymous_with_401(anonymous_client):
    checked = 0
    for endpoint, method, rule in _routes():
        resp = _call(anonymous_client, method, rule)
        if POLICIES[endpoint].level == PUBLIC:
            assert resp.status_code not in (401, 500), f'{method} {rule}'
            continue
        assert resp.status_code == 401, f'{method} {rule} -> {resp.status_code}'
        assert resp.get_json() == {'error': '请先登录 / please sign in', 'reason': 'auth'}
        checked += 1
    assert checked > 50


def test_a_second_account_gets_404_on_match_and_profile_targets(auth_env):
    other = auth_env.client(auth_env.account('other@example.test'))
    for endpoint, method, rule in _routes():
        if endpoint == 'auth.logout':          # it would end this client's own session
            continue
        policy = POLICIES[endpoint]
        resp = _call(other, method, rule)
        where = f'{method} {rule} -> {resp.status_code}'
        if policy.level == ADMIN or policy.admin:
            assert resp.status_code == 403, where
        elif policy.target is not None and policy.level in TARGET_LEVELS and not policy.optional:
            assert resp.status_code == 404 and resp.get_json() == {'error': '未找到 / not found'}, where
        elif policy.listing:
            assert resp.status_code == 200, where
        elif policy.level != PUBLIC:
            assert resp.status_code not in (401, 403, 404, 500), where


def test_the_owner_is_not_locked_out_of_match_routes(auth_env):
    owner = auth_env.client(auth_env.owner)
    resp = owner.get('/api/technique/nothing-here')
    assert resp.status_code != 401 and resp.status_code != 403
    assert owner.get('/api/videos').status_code == 200


def test_an_endpoint_without_a_policy_is_refused_with_500(auth_env, capsys):
    app = Flask('policy_less')
    app.add_url_rule('/open', 'open_route', lambda: 'ok')
    enforce.install(app, db_path=lambda: auth_env.db_path)
    resp = app.test_client().get('/open')
    assert resp.status_code == 500
    assert 'open_route' in capsys.readouterr().out
    # an unknown URL is an ordinary 404, not a policy failure
    assert app.test_client().get('/nowhere').status_code == 404
