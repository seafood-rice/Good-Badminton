"""The migration CLI and the operator CLI, on a temporary state root."""
import pytest

from badminton_analysis.auth import accounts, cli, db, migrate
from badminton_analysis.library import athletes as libathletes


@pytest.fixture
def state(tmp_path):
    root = tmp_path / 'state'
    (root / 'videos').mkdir(parents=True)
    (root / 'outputs' / 'clipA').mkdir(parents=True)
    (root / 'outputs' / 'only_output').mkdir()
    (root / 'outputs' / '.hidden').mkdir()
    (root / 'data').mkdir()
    for name in ('clipA.mp4', 'IMG_1.MOV', 'notes.txt', '.upload-x.part'):
        (root / 'videos' / name).write_bytes(b'\0')
    data, _ = libathletes.add_athlete(libathletes.empty(), 'Tom')
    data, _ = libathletes.add_athlete(data, 'Ann')
    libathletes.save(data, root / 'data' / 'athletes.json')
    return root


def _rows(path, table):
    with db.tx(path) as conn:
        return sorted(tuple(r) for r in conn.execute(f'SELECT * FROM {table} ORDER BY 1'))


def test_migration_registers_owner_profiles_and_matches(state):
    paths = migrate.paths_for(state)
    result = migrate.migrate(paths, 'Owner@Example.com')
    assert result == {'owner': 'owner@example.com', 'profiles': 2, 'matches': 3}
    owner = accounts.legacy_owner(paths['db'])
    assert owner.email == 'owner@example.com' and owner.is_admin
    assert accounts.has_accepted_terms(paths['db'], owner.id)
    with db.tx(paths['db']) as conn:
        ids = {r['id']: r for r in conn.execute('SELECT * FROM matches')}
        assert set(ids) == {'clipA', 'IMG_1', 'only_output'}          # no .hidden, no .txt, no .part
        assert ids['clipA']['video_file'] == 'clipA.mp4' and ids['only_output']['video_file'] == ''
        assert all(r['legacy'] == 1 and r['profile_id'] is None and r['uploaded_by'] == owner.id
                   for r in ids.values())
        grants = conn.execute("SELECT relation, account_id FROM profile_access").fetchall()
        assert len(grants) == 2 and all(g['relation'] == 'owner' and g['account_id'] == owner.id for g in grants)


def test_migration_twice_changes_nothing(state):
    paths = migrate.paths_for(state)
    migrate.migrate(paths, 'owner@example.com')
    before = {t: _rows(paths['db'], t) for t in ('accounts', 'profiles', 'profile_access', 'matches', 'consents')}
    again = migrate.migrate(paths, 'owner@example.com')
    assert again == {'owner': 'owner@example.com', 'profiles': 0, 'matches': 0}
    assert {t: _rows(paths['db'], t) for t in before} == before


def test_a_different_owner_email_is_refused(state):
    paths = migrate.paths_for(state)
    migrate.migrate(paths, 'owner@example.com')
    with pytest.raises(migrate.LegacyOwnerMismatch):
        migrate.migrate(paths, 'someone-else@example.com')
    assert accounts.get_by_email(paths['db'], 'someone-else@example.com') is None


def test_an_invited_account_can_become_the_owner(state):
    paths = migrate.paths_for(state)
    db.ensure_schema(paths['db'])
    invited = accounts.create_account(paths['db'], 'owner@example.com')
    migrate.migrate(paths, 'owner@example.com')
    promoted = accounts.get(paths['db'], invited.id)
    assert promoted.is_legacy_owner and promoted.is_admin


def test_main_reports_and_refuses(state, capsys):
    assert migrate.main(['--owner-email', 'owner@example.com', '--state-dir', str(state)]) == 0
    assert 'added 2 profiles and 3 matches' in capsys.readouterr().out
    assert migrate.main(['--owner-email', 'other@example.com', '--state-dir', str(state)]) == 2
    assert 'refusing' in capsys.readouterr().err
    assert migrate.main(['--owner-email', 'not-an-email', '--state-dir', str(state)]) == 2


def test_missing_folders_are_fine(tmp_path):
    paths = migrate.paths_for(tmp_path / 'empty')
    (tmp_path / 'empty').mkdir()
    assert migrate.migrate(paths, 'owner@example.com') == {'owner': 'owner@example.com', 'profiles': 0, 'matches': 0}


def test_cli_invite_and_set_plan(state, capsys):
    base = ['--state-dir', str(state)]
    path = migrate.paths_for(state)['db']
    assert cli.main(base + ['invite', 'Pilot@Example.com']) == 0
    assert accounts.get_by_email(path, 'pilot@example.com').plan == 'free'
    assert cli.main(base + ['invite', 'pilot@example.com']) == 0
    assert 'already has an account' in capsys.readouterr().out
    assert cli.main(base + ['set-plan', 'pilot@example.com', 'paid']) == 0
    assert accounts.get_by_email(path, 'pilot@example.com').plan == 'paid'
    with pytest.raises(SystemExit):                 # no command makes a second admin in the pilot
        cli.main(base + ['make-admin', 'pilot@example.com'])
    assert not accounts.get_by_email(path, 'pilot@example.com').is_admin
    assert cli.main(base + ['set-plan', 'nobody@example.com', 'paid']) == 1
    assert cli.main(base + ['invite', 'nonsense']) == 2
    with pytest.raises(SystemExit):
        cli.main(base + ['set-plan', 'pilot@example.com', 'platinum'])
