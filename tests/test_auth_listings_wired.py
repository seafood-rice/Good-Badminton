"""app.py passes every per-account getter to the blueprints that list or edit per-account data (spec 5.1).

The getters are optional so the blueprints' own unit tests (which build a bare Flask app with no sign-in) stay
unchanged. That makes them easy to forget: a blueprint registered without them would list everybody's data. This
test reads app.py and fails when a ``register(...)`` call leaves an optional getter out.
"""
import ast
import inspect
from pathlib import Path

import pytest

import app as webapp
from badminton_analysis.web import athletes_routes, insights_routes, profiles_routes, strategy_routes

FILTERED = {'insights_routes': insights_routes, 'athletes_routes': athletes_routes,
            'strategy_routes': strategy_routes, 'profiles_routes': profiles_routes}


def _register_calls():
    tree = ast.parse((Path(webapp.PROJECT_ROOT) / 'app.py').read_text(encoding='utf-8'))
    calls = {}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'register'
                and isinstance(node.func.value, ast.Name)):
            calls[node.func.value.id] = {kw.arg for kw in node.keywords}
    return calls


@pytest.mark.parametrize('name', sorted(FILTERED))
def test_app_passes_every_optional_getter(name):
    module = FILTERED[name]
    optional = {p.name for p in inspect.signature(module.register).parameters.values()
                if p.default is None and p.kind is inspect.Parameter.KEYWORD_ONLY}
    required = {p.name for p in inspect.signature(module.register).parameters.values()
                if p.default is inspect.Parameter.empty and p.kind is inspect.Parameter.KEYWORD_ONLY}
    passed = _register_calls()[name]
    assert optional <= passed, f'{name}.register is called without {sorted(optional - passed)}'
    assert required <= passed


def test_the_listing_blueprints_have_the_getters_this_test_expects():
    assert {'visible_stem', 'visible_profile', 'visible_job', 'squads_allowed'} <= {
        p for p in inspect.signature(insights_routes.register).parameters}
    assert {'visible_stem', 'visible_profile', 'squads_allowed', 'link_check'} <= {
        p for p in inspect.signature(athletes_routes.register).parameters}
    assert 'plan_allowed' in inspect.signature(strategy_routes.register).parameters
