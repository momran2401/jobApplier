"""The daily scan, run without the app: python -m jobapplier.scan [run|on|off|status]

macOS starts it through a LaunchAgent, once an hour and when you log in. It does nothing until the hour you chose has
passed and today's scan has not been done, so a Mac that was asleep, off or offline catches up within the hour."""
import argparse
import asyncio
import os
import plistlib
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

from . import alerts, firstpass
from .discover import scan_all
from .store import Store, now
from .sync import Sync

ROOT = Path(__file__).resolve().parent.parent
LABEL = "com.jobapplier.daily-scan"
AGENTS = Path.home() / "Library" / "LaunchAgents"
# macOS gives background jobs a bare PATH; the AI tools and the Node they run on live in these folders.
TOOL_PATH = f"{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"


def machine_id(store):
    return Sync(store, lambda: None).machine()["id"]


def is_due(last_ok, hour, at=None):
    """True when no scan has succeeded since the most recent daily time (today's, or yesterday's before that hour)."""
    at = at or datetime.now().astimezone()
    slot = at.replace(hour=hour, minute=0, second=0, microsecond=0)
    slot = slot if slot <= at else slot - timedelta(days=1)
    return not last_ok or datetime.fromisoformat(last_ok) < slot


async def run(store, scheduled=False):
    """Scan, let the AI check the best few, then alert. A scheduled run does nothing unless today's scan is due or an alert still has to go out."""
    state = store.get("scan_state", {})
    due = not scheduled or is_due(state.get("last_ok"), store.settings()["scan_hour"])
    if not due and not state.get("alert_error"):
        return None
    result = {}
    if due:
        result = await scan_all(store)
        state = {**state, "last_try": now(), "errors": result["errors"]}
        if result["simplify_ok"]:  # the big feed failed: likely offline, so the next hourly run tries again
            state["last_ok"] = now()
        try:
            result["ai"] = await firstpass.score_best(store)
        except ValueError as exc:  # the app is doing it right now
            result["ai"] = {"scored": 0, "error": str(exc)}
    try:
        result["alerts"] = await alerts.send_new(store, machine_id(store))
        state.update(alert_error="", alert_note=result["alerts"]["note"], alerts_sent=result["alerts"]["sent"])
    except ValueError as exc:
        state["alert_error"] = str(exc)
    store.set("scan_state", state)
    return {**result, "alert_error": state["alert_error"]}


# ---- LaunchAgent ----
def plist(data):
    log = str(data / "logs" / "daily-scan.log")
    return {"Label": LABEL, "ProgramArguments": [str(ROOT / ".venv" / "bin" / "python"), "-m", "jobapplier.scan", "run", "--scheduled"],
            "WorkingDirectory": str(ROOT), "EnvironmentVariables": {"JOBAPPLIER_DATA": str(data), "PATH": TOOL_PATH},
            "StartCalendarInterval": {"Minute": 5}, "RunAtLoad": True, "ProcessType": "Background",
            "StandardOutPath": log, "StandardErrorPath": log}


def launchctl(*args):
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, timeout=20)


def installed():
    return (AGENTS / f"{LABEL}.plist").is_file()


def turn_on(store):
    (store.root / "logs").mkdir(exist_ok=True)
    AGENTS.mkdir(parents=True, exist_ok=True)
    path = AGENTS / f"{LABEL}.plist"
    path.write_bytes(plistlib.dumps(plist(store.root)))
    domain = f"gui/{os.getuid()}"
    launchctl("bootout", f"{domain}/{LABEL}")  # replaces an earlier version; fails harmlessly when there is none
    r = launchctl("bootstrap", domain, str(path))
    if r.returncode:
        path.unlink(missing_ok=True)
        raise ValueError(f"macOS did not accept the daily scan: {(r.stderr or r.stdout).strip()[:200]}")


def turn_off():
    launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    (AGENTS / f"{LABEL}.plist").unlink(missing_ok=True)


def set_alerts(store, on):
    """This Mac sends the email alerts, and no other; or none does."""
    store.modify("settings", {}, lambda s: {**s, "alert_machine": machine_id(store) if on else ""})


def status(store):
    settings, state = store.settings(), store.get("scan_state", {})
    return {"on": installed(), "hour": settings["scan_hour"], "last_ok": state.get("last_ok"), "errors": state.get("errors", []),
            "alert_error": state.get("alert_error", ""), "alert_note": state.get("alert_note", ""), "alerts_here": settings["alert_machine"] == machine_id(store),
            "alerts_elsewhere": bool(settings["alert_machine"]) and settings["alert_machine"] != machine_id(store), "ai": firstpass.status(store)}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="jobapplier scan", description="Find new postings without opening the app.")
    parser.add_argument("action", nargs="?", choices=["run", "on", "off", "status"], default="run")
    parser.add_argument("--scheduled", action="store_true", help="only when today's scan is still due")
    args = parser.parse_args(argv)
    store = Store(os.environ.get("JOBAPPLIER_DATA") or ROOT / "data")
    try:
        if args.action == "on":
            turn_on(store)
            print(f"Daily scan is on: every day after {store.settings()['scan_hour']}:00, also with the app closed.")
        elif args.action == "off":
            turn_off()
            print("Daily scan is off.")
        elif args.action == "status":
            for k, v in status(store).items():
                print(f"{k}: {v}")
        else:
            r = asyncio.run(run(store, args.scheduled))
            if r is not None:
                counts = f"{r['new']} new on tracked boards, {r['simplify_new']} new from Simplify. " if "new" in r else ""
                ai = r.get("ai") or {}
                counts += f"AI checked {ai.get('scored', 0)}. " if ai else ""
                sent = r.get("alerts") or {}
                print(f"{now()[:16]} {counts}Jobs emailed: {sent.get('sent', 0)}{' (' + sent['note'] + ')' if sent.get('note') else ''}."
                      + "".join(f"\n  {e}" for e in [*r.get("errors", []), ai.get("error"), r["alert_error"]] if e))
    except ValueError as exc:
        print(f"{now()[:16]} {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
