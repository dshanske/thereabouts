"""python -m thereabouts                       run the server (settings: see server.py)
python -m thereabouts user add NAME [--admin] [--per-second N] [--per-day N] [--by-ip]
python -m thereabouts user list | delete NAME | password NAME | limits NAME [--per-second N] [--per-day N] [--by-ip]
python -m thereabouts key add NAME [--label TEXT] | list [NAME] | delete KEY

The user and key commands edit the users file named by THEREABOUTS_USERS (or --users). A
running server picks up the changes on its next request. Passwords are read from the
terminal, or from standard input when it isn't one (`echo PASSWORD | ... user add`).
"""

import argparse
import getpass
import os
import sys


def read_password(prompt="Password: "):
    if sys.stdin.isatty():
        first = getpass.getpass(prompt)
        if getpass.getpass("Again: ") != first:
            sys.exit("The passwords differ.")
        return first
    return sys.stdin.readline().rstrip("\n")


def manage(argv):
    from .accounts import Accounts
    ap = argparse.ArgumentParser(prog="python -m thereabouts", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--users", default=os.environ.get("THEREABOUTS_USERS"), help="users file (THEREABOUTS_USERS)")
    sub = ap.add_subparsers(dest="what", required=True)
    u = sub.add_parser("user").add_subparsers(dest="action", required=True)
    add = u.add_parser("add")
    add.add_argument("name")
    add.add_argument("--admin", action="store_true")
    for p in (add, lim := u.add_parser("limits")):
        p.add_argument("--per-second", type=int, default=0)
        p.add_argument("--per-day", type=int, default=0)
        p.add_argument("--by-ip", action="store_true")
    lim.add_argument("name")
    u.add_parser("list")
    u.add_parser("delete").add_argument("name")
    u.add_parser("password").add_argument("name")
    k = sub.add_parser("key").add_subparsers(dest="action", required=True)
    kadd = k.add_parser("add")
    kadd.add_argument("name")
    kadd.add_argument("--label", default="")
    k.add_parser("list").add_argument("name", nargs="?")
    k.add_parser("delete").add_argument("key")
    args = ap.parse_args(argv)
    if not args.users:
        sys.exit("No users file: set THEREABOUTS_USERS or pass --users.")
    acc = Accounts(args.users)
    try:
        if args.what == "user":
            if args.action == "add":
                acc.add_user(args.name, read_password(), admin=args.admin, per_second=args.per_second,
                             per_day=args.per_day, by_ip=args.by_ip)
                print(f"added {args.name}{' (admin)' if args.admin else ''}")
            elif args.action == "list":
                for name, user in sorted(acc.users.items()):
                    keys = sum(1 for o in acc.tokens.values() if o == name)
                    by_ip = "\tby IP" if user.get("rate_by_ip") else ""
                    role = "admin" if user.get("admin") else "user"
                    print(f"{name}\t{role}\t{keys} key(s)\t{user.get('rate_per_second', 0)}/s\t"
                          f"{user.get('rate_per_day', 0)}/day{by_ip}")
            elif args.action == "delete":
                acc.delete_user(args.name)
                print(f"deleted {args.name} and their keys")
            elif args.action == "password":
                if args.name not in acc.users:
                    sys.exit(f"no user {args.name}")
                acc.set_password(args.name, read_password("New password: "))
                print("changed")
            elif args.action == "limits":
                acc.set_limits(args.name, args.per_second, args.per_day, args.by_ip)
                print("saved")
        else:
            if args.action == "add":
                print(acc.add_token(args.name, args.label))
            elif args.action == "list":
                for token, owner in sorted(acc.tokens.items()):
                    if args.name in (None, owner):
                        print(f"{token}\t{owner}\t{acc.labels.get(token, '')}")
            elif args.action == "delete":
                print("deleted" if acc.delete_token(args.key) else "no such key")
    except (ValueError, KeyError) as e:
        sys.exit(str(e).strip("'"))


if len(sys.argv) > 1 and sys.argv[1] in ("user", "key", "--users", "-h", "--help"):
    manage(sys.argv[1:])
else:
    from .server import main
    main()
