"""Operator commands for pilot accounts.

    python -m badminton_analysis.auth.cli [--state-dir <dir>] invite <email>
    python -m badminton_analysis.auth.cli [--state-dir <dir>] set-plan <email> free|paid

``invite`` creates a free account; the person then asks for a sign-in link on the login page (only
emails that already have an account receive one). Run these on the host, never through the web.
"""
import argparse
import sys

from . import accounts, db
from .migrate import paths_for


def main(argv=None):
    parser = argparse.ArgumentParser(description='Kestrel pilot account commands.')
    parser.add_argument('--state-dir', default=None, help='folder holding videos/, outputs/ and data/')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('invite').add_argument('email')
    plan = sub.add_parser('set-plan')
    plan.add_argument('email')
    plan.add_argument('plan', choices=accounts.PLANS)
    args = parser.parse_args(argv)

    path = paths_for(args.state_dir)['db']
    db.ensure_schema(path)
    try:
        if args.command == 'invite':
            existing = accounts.get_by_email(path, args.email)
            if existing is not None:
                print(f'invite: {existing.email} already has an account')
                return 0
            account = accounts.create_account(path, args.email)
            print(f'invite: created a free account for {account.email}; '
                  'they can now request a sign-in link on the login page')
            return 0
        account = accounts.set_plan(path, args.email, args.plan)
    except accounts.InvalidEmail:
        print('invalid email address', file=sys.stderr)
        return 2
    if account is None:
        print(f'no account for {args.email}; run invite first', file=sys.stderr)
        return 1
    print(f'set-plan: {account.email} is now on the {account.plan} plan')
    return 0


if __name__ == '__main__':
    sys.exit(main())
