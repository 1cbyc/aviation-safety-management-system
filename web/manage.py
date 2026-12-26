"""
Account commands, run on the server. Set ASMS_DATA and ASMS_URL as the running app has them.

    python web/manage.py invite "Organisation name"   a sign-up link for a new organisation's owner
    python web/manage.py reset someone@example.com    a link to choose a new password
"""
import sys

from run import app
from app import store


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ('invite', 'reset') or not sys.argv[2].strip():
        sys.exit(__doc__.strip())
    command, value = sys.argv[1], sys.argv[2].strip()
    with app.app_context():
        if command == 'invite':
            token = store.create_link(store.create_organisation(value))
        else:
            user = store.get_user_by_email(value)
            if user is None:
                sys.exit(f'No account uses {value}.')
            token = store.create_link(user['organisation_id'], user['id'])
        print(f"{app.config['SITE_URL']}/join/{token}")
        print(f'Works once, for {store.LINK_DAYS} days.', file=sys.stderr)


if __name__ == '__main__':
    main()
