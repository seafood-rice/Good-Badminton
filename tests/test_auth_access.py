"""Who may touch which match or profile (badminton_analysis/auth/access.py, spec 3 and 5.1)."""
import pytest

import app as webapp
from badminton_analysis.auth import access


@pytest.fixture
def world(auth_env):
    """Owner (legacy), parent A with a child profile, a stranger, a coach; matches in each state."""
    parent = auth_env.account('parent@example.test')
    stranger = auth_env.account('stranger@example.test')
    coach = auth_env.account('coach@example.test')
    auth_env.add_profile(parent, 'a_child001', relation='guardian', birth_year=2015, guardian_managed=True)
    auth_env.grant('a_child001', coach, 'coach')
    auth_env.add_match(parent, 'm_aaaaaaaaaaaa', 'a_child001')
    auth_env.add_match(parent, 'm_bbbbbbbbbbbb', None)                      # no profile: the uploader only
    auth_env.add_match(parent, 'm_cccccccccccc', 'a_child001', deleted=True)
    auth_env.add_match(auth_env.owner, 'legacy_clip', None, legacy=True)
    return auth_env, parent, stranger, coach


def _access(env, account, match_id):
    return access.match_access(env.db_path, account, match_id)


def test_the_uploader_reads_and_writes(world):
    env, parent, *_ = world
    assert _access(env, parent, 'm_aaaaaaaaaaaa') == access.WRITE
    assert _access(env, parent, 'm_bbbbbbbbbbbb') == access.WRITE


def test_a_stranger_and_the_admin_owner_have_no_access_to_somebody_elses_match(world):
    env, _parent, stranger, _coach = world
    assert _access(env, stranger, 'm_aaaaaaaaaaaa') is None
    # is_admin gives no data access by itself: the legacy owner is not the uploader and holds no grant
    assert _access(env, env.owner, 'm_aaaaaaaaaaaa') is None
    assert _access(env, env.owner, 'm_bbbbbbbbbbbb') is None


def test_a_coach_grant_is_read_only_and_a_revoked_one_is_nothing(world):
    env, parent, _stranger, coach = world
    assert _access(env, coach, 'm_aaaaaaaaaaaa') == access.READ
    assert _access(env, coach, 'm_bbbbbbbbbbbb') is None           # not shared: the match has no profile
    other = env.account('revoked@example.test')
    env.grant('a_child001', other, 'coach', revoked=True)
    assert _access(env, other, 'm_aaaaaaaaaaaa') is None


def test_an_owner_or_guardian_grant_writes_even_for_matches_somebody_else_uploaded(world):
    env, parent, *_ = world
    second_guardian = env.account('other-parent@example.test')
    env.grant('a_child001', second_guardian, 'guardian')
    assert _access(env, second_guardian, 'm_aaaaaaaaaaaa') == access.WRITE
    assert _access(env, second_guardian, 'm_bbbbbbbbbbbb') is None


def test_deleted_matches_and_deleted_profiles_are_invisible_to_everyone(world):
    env, parent, _stranger, coach = world
    assert _access(env, parent, 'm_cccccccccccc') is None           # soft-deleted match, even for its uploader
    env.add_match(parent, 'm_dddddddddddd', 'a_gone0001')
    env.add_profile(parent, 'a_gone0001', deleted=True)
    assert _access(env, parent, 'm_dddddddddddd') == access.WRITE   # the uploader still owns the file...
    assert access.profile_access(env.db_path, parent, 'a_gone0001') is None   # ...but the profile is gone
    assert access.profile_access(env.db_path, env.owner, 'a_gone0001') is None


def test_the_legacy_owner_keeps_unregistered_and_legacy_matches(world):
    env, parent, stranger, _coach = world
    assert _access(env, env.owner, 'legacy_clip') == access.WRITE
    assert _access(env, env.owner, 'hand_run_cli_output') == access.WRITE      # no row at all: the owner's
    assert _access(env, stranger, 'hand_run_cli_output') is None
    assert _access(env, parent, 'hand_run_cli_output') is None
    assert _access(env, stranger, 'legacy_clip') is None


def test_ids_compare_case_insensitively_and_the_stored_spelling_is_returned(world):
    env, parent, stranger, _coach = world
    granted, canonical = access.resolve_match(env.db_path, parent, 'M_AAAAAAAAAAAA')
    assert granted == access.WRITE and canonical == 'm_aaaaaaaaaaaa'
    assert _access(env, stranger, 'M_AAAAAAAAAAAA') is None
    granted, canonical = access.resolve_profile(env.db_path, parent, 'A_CHILD001')
    assert granted == access.WRITE and canonical == 'a_child001'


def test_profile_access_follows_the_grants(world):
    env, parent, stranger, coach = world
    assert access.profile_access(env.db_path, parent, 'a_child001') == access.WRITE
    assert access.profile_access(env.db_path, coach, 'a_child001') == access.READ
    assert access.profile_access(env.db_path, stranger, 'a_child001') is None
    assert access.profile_access(env.db_path, env.owner, 'a_child001') is None
    assert access.profile_access(env.db_path, env.owner, 'a_unregistered') == access.WRITE   # the owner's fallback
    assert access.profile_access(env.db_path, stranger, 'a_unregistered') is None


def test_visible_match_ids_per_account(world):
    env, parent, stranger, coach = world
    disk = ['legacy_clip', 'hand_run_cli_output', 'm_aaaaaaaaaaaa', 'M_BBBBBBBBBBBB']
    assert access.visible_match_ids(env.db_path, parent, disk).ids() == ['m_aaaaaaaaaaaa', 'm_bbbbbbbbbbbb']
    assert access.visible_match_ids(env.db_path, coach, disk).ids() == ['m_aaaaaaaaaaaa']
    assert access.visible_match_ids(env.db_path, stranger, disk).ids() == []
    # the owner: its own legacy row and the unregistered folder, never another account's registered matches
    assert access.visible_match_ids(env.db_path, env.owner, disk).ids() == ['hand_run_cli_output', 'legacy_clip']
    assert access.visible_match_ids(env.db_path, None, disk).ids() == []        # fail closed
    visible = access.visible_match_ids(env.db_path, coach, disk)
    assert visible.access('M_AAAAAAAAAAAA') == access.READ and 'm_bbbbbbbbbbbb' not in visible


def test_visible_profile_ids_per_account(world):
    env, parent, stranger, coach = world
    assert access.visible_profile_ids(env.db_path, parent).ids() == ['a_child001']
    assert access.visible_profile_ids(env.db_path, coach).access('a_child001') == access.READ
    assert access.visible_profile_ids(env.db_path, stranger).ids() == []
    owner_sees = access.visible_profile_ids(env.db_path, env.owner, ['a_child001', 'a_unregistered'])
    assert owner_sees.ids() == ['a_unregistered']


def test_match_profile(world):
    env, *_ = world
    assert access.match_profile(env.db_path, 'm_aaaaaaaaaaaa') == 'a_child001'
    assert access.match_profile(env.db_path, 'm_bbbbbbbbbbbb') is None
    assert access.match_profile(env.db_path, 'm_cccccccccccc') is None          # deleted


# ------------------------------------------------------------- the enforcer with real grants

def test_a_coach_can_read_but_not_write_through_the_routes(world, monkeypatch, tmp_path):
    env, _parent, _stranger, coach = world
    outputs = tmp_path / 'outputs'
    (outputs / 'm_aaaaaaaaaaaa').mkdir(parents=True)
    (outputs / 'm_aaaaaaaaaaaa' / 'strokes.json').write_text('{}', encoding='utf-8')
    monkeypatch.setattr(webapp, 'OUTPUTS', outputs)
    client = env.client(coach)
    assert client.get('/api/insights/video/m_aaaaaaaaaaaa').status_code == 200
    write = client.post('/api/delete/m_aaaaaaaaaaaa', json={'scope': 'all'})
    assert write.status_code == 403 and write.get_json()['reason'] == 'read_only'
    assert client.get('/api/insights/video/m_bbbbbbbbbbbb').status_code == 404
