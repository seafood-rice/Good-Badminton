"""Register the existing library under the owner's account (spec 4.1).

    python -m badminton_analysis.auth.migrate --owner-email <email> [--state-dir <dir>]

Re-runnable: every insert is ``INSERT OR IGNORE`` keyed on its id, so a second run changes
nothing. A different ``--owner-email`` from the stored legacy owner is refused. The state root is
``GB_STATE_DIR`` (or the checkout) unless ``--state-dir`` names one.
"""
import argparse
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path

from badminton_analysis.library import athletes as libathletes
from badminton_analysis.storage import state as state_roots

from . import accounts, db

VIDEO_EXTS = ('.mp4', '.mov', '.avi', '.mkv', '.webm')


class LegacyOwnerMismatch(RuntimeError):
    pass


def _now_iso():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def paths_for(state_dir=None):
    """``{'db', 'athletes', 'videos', 'outputs'}`` under ``state_dir`` (default: the configured state root)."""
    root = Path(state_dir) if state_dir else state_roots.state_root()
    return {'db': root / 'data' / 'kestrel.db', 'athletes': root / 'data' / 'athletes.json',
            'videos': root / 'videos', 'outputs': root / 'outputs'}


def _owner(conn, email, now):
    """Insert or promote the legacy-owner account; returns its id."""
    holder = conn.execute('SELECT id, email FROM accounts WHERE is_legacy_owner = 1').fetchone()
    if holder is not None and holder['email'].lower() != email:
        raise LegacyOwnerMismatch(
            f"the legacy owner is already {holder['email']}; refusing to use {email}")
    row = conn.execute('SELECT id FROM accounts WHERE email = ?', (email,)).fetchone()
    if row is None:
        owner_id = 'acc_' + secrets.token_hex(8)
        conn.execute('INSERT INTO accounts(id, email, is_admin, is_legacy_owner, created_at, country, locale) '
                     "VALUES (?, ?, 1, 1, ?, 'AU', 'zh')", (owner_id, email, now))
    else:
        owner_id = row['id']
        conn.execute('UPDATE accounts SET is_admin = 1, is_legacy_owner = 1, deleted_at = NULL WHERE id = ?',
                     (owner_id,))
    if conn.execute("SELECT 1 FROM consents WHERE account_id = ? AND kind = 'terms' AND version = ?",
                    (owner_id, accounts.LEGACY_TERMS_VERSION)).fetchone() is None:
        conn.execute("INSERT INTO consents(account_id, kind, version, given_at) VALUES (?, 'terms', ?, ?)",
                     (owner_id, accounts.LEGACY_TERMS_VERSION, now))
    return owner_id


def _video_names(videos_dir):
    try:
        entries = sorted(Path(videos_dir).iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    return [p.name for p in entries
            if p.is_file() and not p.name.startswith('.') and p.suffix.lower() in VIDEO_EXTS]


def _run_folders(outputs_dir):
    try:
        entries = sorted(Path(outputs_dir).iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    return [p.name for p in entries if p.is_dir() and not p.name.startswith('.')]


def migrate(paths, owner_email):
    """Run the migration; returns ``{'owner', 'profiles', 'matches'}`` with the counts newly added."""
    email = accounts.normalize_email(owner_email)
    db.ensure_schema(paths['db'])
    now = _now_iso()
    athlete_ids = sorted(libathletes.load(paths['athletes'])['athletes'])
    added = {'profiles': 0, 'matches': 0}
    with db.tx(paths['db'], immediate=True) as conn:
        owner_id = _owner(conn, email, now)
        for athlete_id in athlete_ids:
            added['profiles'] += conn.execute(
                'INSERT OR IGNORE INTO profiles(id, birth_year, country, guardian_managed, created_by, created_at) '
                "VALUES (?, NULL, 'AU', 0, ?, ?)", (athlete_id, owner_id, now)).rowcount
            conn.execute(
                "INSERT OR IGNORE INTO profile_access(profile_id, account_id, relation, granted_by, granted_at) "
                "VALUES (?, ?, 'owner', ?, ?)", (athlete_id, owner_id, owner_id, now))
        for name in _video_names(paths['videos']):
            added['matches'] += conn.execute(
                'INSERT OR IGNORE INTO matches(id, uploaded_by, profile_id, original_filename, video_file, '
                'legacy, created_at) VALUES (?, ?, NULL, ?, ?, 1, ?)',
                (Path(name).stem, owner_id, name, name, now)).rowcount
        for name in _run_folders(paths['outputs']):
            added['matches'] += conn.execute(
                'INSERT OR IGNORE INTO matches(id, uploaded_by, profile_id, original_filename, video_file, '
                "legacy, created_at) VALUES (?, ?, NULL, ?, '', 1, ?)", (name, owner_id, name, now)).rowcount
    return {'owner': email, **added}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Register the existing Kestrel library under the owner account.')
    parser.add_argument('--owner-email', required=True)
    parser.add_argument('--state-dir', default=None, help='folder holding videos/, outputs/ and data/')
    args = parser.parse_args(argv)
    paths = paths_for(args.state_dir)
    try:
        result = migrate(paths, args.owner_email)
    except (accounts.InvalidEmail, LegacyOwnerMismatch) as exc:
        print(f'migrate: {exc}', file=sys.stderr)
        return 2
    print(f"migrate: owner {result['owner']}; added {result['profiles']} profiles and "
          f"{result['matches']} matches (database {paths['db']})")
    return 0


if __name__ == '__main__':
    sys.exit(main())
