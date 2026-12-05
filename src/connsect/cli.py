from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .instructions import AGENT_INSTRUCTIONS

DEFAULT_DB = os.environ.get("CONNSECT_DB", "connsect.db")
DEFAULT_URL = os.environ.get("CONNSECT_URL", "http://127.0.0.1:8765")


def _hub(db: str, **limits: Any) -> Any:
    from .hub import Hub

    return Hub(db, **limits)


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .api import create_app
    from .files import MB

    allowed = [h for h in (args.allowed_host or []) if h]
    hub = _hub(args.db, max_file_bytes=args.max_file_mb * MB, files_quota_bytes=args.files_quota_mb * MB)
    app = create_app(hub, host=args.host, allowed_hosts=allowed or None)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


def cmd_participant_add(args: argparse.Namespace) -> int:
    participant, token = _hub(args.db).add_participant(
        args.id, args.kind, args.name, args.role or [], args.can_approve
    )
    print(json.dumps(participant.public(), indent=2))
    print(f"\nToken (shown only now, store it in a secret manager):\n{token}", file=sys.stderr)
    return 0


def cmd_participant_list(args: argparse.Namespace) -> int:
    print(json.dumps(_hub(args.db).list_participants(), indent=2))
    return 0


def cmd_participant_rotate(args: argparse.Namespace) -> int:
    token = _hub(args.db).rotate_token(args.id)
    print(f"New token for {args.id} (the old one stops working now):\n{token}", file=sys.stderr)
    return 0


def _request(url: str, path: str, params: dict[str, Any] | None = None, timeout: float = 60) -> Any:
    token = os.environ.get("CONNSECT_TOKEN")
    if not token:
        raise SystemExit("set CONNSECT_TOKEN to your participant token")
    query = "?" + urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None}) if params else ""
    req = urllib.request.Request(url.rstrip("/") + path + query, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - URL given by the user
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"hub answered {exc.code}: {exc.read().decode(errors='replace')}") from exc


def cmd_wait(args: argparse.Namespace) -> int:
    """Exit 0 with the events on stdout, or 2 on timeout."""
    deadline = time.monotonic() + args.timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print(json.dumps({"events": [], "timed_out": True}))
            return 2
        chunk = min(remaining, 50)
        try:
            data = _request(args.url, "/api/events", {"topic_id": args.topic, "timeout_s": chunk}, timeout=chunk + 15)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            print(f"hub unreachable ({exc}); retrying", file=sys.stderr)
            time.sleep(min(10, max(0.0, deadline - time.monotonic())))
            continue
        if data["events"]:
            print(json.dumps(data, indent=2, ensure_ascii=False))
            return 0


def cmd_status(args: argparse.Namespace) -> int:
    path = f"/api/topics/{urllib.parse.quote(args.topic)}" if args.topic else "/api/me"
    print(json.dumps(_request(args.url, path), indent=2, ensure_ascii=False))
    return 0


def cmd_instructions(_: argparse.Namespace) -> int:
    print(AGENT_INSTRUCTIONS)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="connsect", description="Coordination hub for AI agents and humans.")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the hub")
    serve.add_argument("--db", default=DEFAULT_DB)
    serve.add_argument("--host", default=os.environ.get("CONNSECT_HOST", "127.0.0.1"))
    serve.add_argument("--port", type=int, default=int(os.environ.get("CONNSECT_PORT", "8765")))
    serve.add_argument("--allowed-host", action="append", default=os.environ.get("CONNSECT_ALLOWED_HOSTS", "").split(","),
                       help="Host header accepted on /mcp when serving beyond localhost, e.g. 'pi.lan:8765'. Repeatable.")
    serve.add_argument("--max-file-mb", type=int, default=int(os.environ.get("CONNSECT_MAX_FILE_MB", "50")),
                       help="largest file a topic accepts, in MB (default 50)")
    serve.add_argument("--files-quota-mb", type=int, default=int(os.environ.get("CONNSECT_FILES_QUOTA_MB", "1024")),
                       help="space for all the hub's files, in MB (default 1024)")
    serve.set_defaults(func=cmd_serve)

    part = sub.add_parser("participant", help="manage participants").add_subparsers(dest="action", required=True)
    add = part.add_parser("add", help="register an agent or a human and print its token")
    add.add_argument("id")
    add.add_argument("--kind", choices=["agent", "human"], default="agent")
    add.add_argument("--name", help="display name")
    add.add_argument("--role", action="append", help="role for task routing, e.g. ops. Repeatable.")
    add.add_argument("--can-approve", action="store_true", help="humans only: may approve risky steps")
    add.add_argument("--db", default=DEFAULT_DB)
    add.set_defaults(func=cmd_participant_add)
    lst = part.add_parser("list")
    lst.add_argument("--db", default=DEFAULT_DB)
    lst.set_defaults(func=cmd_participant_list)
    rot = part.add_parser("rotate-token")
    rot.add_argument("id")
    rot.add_argument("--db", default=DEFAULT_DB)
    rot.set_defaults(func=cmd_participant_rotate)

    wait = sub.add_parser("wait", help="wait for events (uses CONNSECT_URL and CONNSECT_TOKEN)")
    wait.add_argument("--topic")
    wait.add_argument("--timeout", type=float, default=1800)
    wait.add_argument("--url", default=DEFAULT_URL)
    wait.set_defaults(func=cmd_wait)

    status = sub.add_parser("status", help="what waits on you, or a topic's status")
    status.add_argument("topic", nargs="?")
    status.add_argument("--url", default=DEFAULT_URL)
    status.set_defaults(func=cmd_status)

    instr = sub.add_parser("instructions", help="print the rules agents follow")
    instr.set_defaults(func=cmd_instructions)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
