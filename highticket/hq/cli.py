"""Command line: python -m hq <command>

  serve [--port 8765] [--lan]     open the HQ web app (prints the link with its access key)
  import-research <file>          add suppliers/distributors found by research, or notes on known ones
  import-terms <file>             dealer margin, pricing, MAP and minimums from a price list or agreement
  import-contacts <file>          shared inboxes, phones, contact forms (people only with a source)
  board [add|move|remove] ...     the outreach board from the terminal
"""

from __future__ import annotations

import argparse
import socket
from datetime import datetime, timezone
from pathlib import Path

from supplier_intel.config import load_settings

from . import store, views
from .imports import import_contacts, import_research, import_terms


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _lan_address() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # no packet is sent; this only picks the outgoing interface
            return s.getsockname()[0]
    except OSError:
        return "<this computer's address>"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="hq", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--settings", type=Path)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--lan", action="store_true", help="let phones on the same Wi-Fi open it")
    s.add_argument("--key", help="fixed access key (default: a new random one each start)")
    for name in ("import-research", "import-terms", "import-contacts"):
        sub.add_parser(name).add_argument("file", type=Path)
    e = sub.add_parser("export-page", help="write a stand-alone copy for a private claude.ai page")
    e.add_argument("out", type=Path)
    b = sub.add_parser("board")
    b.add_argument("action", nargs="?", choices=("show", "add", "move", "remove"), default="show")
    b.add_argument("domain", nargs="?")
    b.add_argument("stage", nargs="?", choices=store.STAGE_KEYS)
    args = p.parse_args(argv)

    settings = load_settings(args.settings)
    db = store.open_db(settings.db_path)

    if args.cmd == "serve":
        from .web import App, serve
        db.close()
        app = App(settings.db_path, settings.thresholds, args.key)
        host = "0.0.0.0" if args.lan else "127.0.0.1"
        server = serve(app, host, args.port)
        shown = _lan_address() if args.lan else "127.0.0.1"
        print(f"High Ticket HQ is running. Open:\n  http://{shown}:{args.port}/?key={app.key}")
        if args.lan:
            print("Anyone on this Wi-Fi with that link can open it. Stop with Ctrl+C.")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0

    if args.cmd == "export-page":
        from .page import export
        page, data = export(db, settings.thresholds, now(), args.out)
        print(f"wrote {page} and {data} ({data.stat().st_size // 1024} KB).")
        print("The data holds contacts: publish it only as a private page.")
        return 0

    if args.cmd == "import-research":
        out = import_research(db, args.file, settings.query_sets, now())
        print(f"added {len(out['added'])}: {', '.join(out['added']) or '-'}")
        print(f"notes on {len(out['noted'])} already scraped: {', '.join(out['noted']) or '-'}")
    elif args.cmd == "import-terms":
        print(f"stored terms for {import_terms(db, args.file, now())} suppliers")
    elif args.cmd == "import-contacts":
        n, problems = import_contacts(db, args.file, now())
        print(f"stored {n} contacts")
        for line in problems:
            print(f"  skipped {line}")
    elif args.cmd == "board":
        if args.action != "show":
            if not args.domain:
                raise SystemExit("board add|move|remove needs a domain")
            if args.action == "add":
                store.add_card(db, args.domain, now(), args.stage or "to_contact")
            elif args.action == "move":
                store.move_card(db, store.clean_domain(args.domain), args.stage or "contacted", None, now())
            else:
                store.remove_card(db, store.clean_domain(args.domain), now())
        for st in views.board(db)["stages"]:
            print(f"{st['label']} ({len(st['cards'])})")
            for c in st["cards"]:
                nxt = f"  next: {c['next_step']}" if c["next_step"] else ""
                due = f" by {c['next_date']}" if c["next_date"] else ""
                print(f"  - {c['name'] or c['domain']} ({c['domain']}){nxt}{due}")
    return 0
