"""Job alerts by email, from you to you. Your tracker sheet's script sends them with your own Gmail, and only to the
sheet's owner: the app never passes an address. An alert holds five things per job and nothing else: title, company,
location, posting date and link. Each job is sent once, from one Mac, and what was already open when alerts start is not sent."""
import re
from datetime import datetime

from .discover import fresh_jobs
from .store import digest, now
from .tracker import Tracker

FRESH_HOURS = 48
MAX_JOBS = 25  # in one email
KEEP_SEEN = 5000
BLOCKERS = {"citizenship", "clearance"}  # a green card is not enough for these: shown in the app, not alerted
OLD_SCRIPT = ("Your tracker sheet's script is an older version that can't send email. Click Copy the script, paste it over the old one in the "
              "sheet's Extensions > Apps Script, save, then Deploy > Manage deployments > Edit > New version.")


def line(text, limit):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:limit - 1] + "…" if len(text) > limit else text


def card(job):
    day = datetime.fromisoformat(job["posted_at"]).astimezone()
    return f"{line(job['title'], 200)}\n{line(job['company'], 100)}\n{line(job['location'], 200) or 'Location not listed'}\n" \
           f"Posted {day:%b} {day.day}, {day.year}\n{line(job['url'], 1500)}"


async def send(store, subject, body, key):
    """`key` names the email: the script skips one it has just sent, in case only its answer got lost."""
    tracker = Tracker(store)
    if not tracker.connected():
        raise ValueError("Connect your tracker sheet first; its script sends the email.")
    reply = await tracker.request("POST", {"action": "email", "subject": subject, "body": body, "key": key})
    if not reply.get("sent"):
        raise ValueError(OLD_SCRIPT)


async def send_test(store):
    await send(store, "JobApplier alerts are working", "New roles worth applying to will arrive here.", "test-" + now())


def due(store):
    """Roles worth an email now: scored 4 or more by the daily AI check (with that turned off: a high likely fit), open
    to a green card holder as far as the posting says, posted in the last 48 hours by a known date, never sent before."""
    seen, by_ai = store.get("alerts", {}).get("seen", {}), store.settings()["daily_scores"] > 0
    return [j for j in fresh_jobs(store) if j["relevant"] and (j["worth"] if by_ai else j["level"] == "high") and not BLOCKERS & set(j["requires"])
            and j["id"] not in seen and j["hours"] is not None and j["hours"] <= FRESH_HOURS]


def mark(store, ids, **more):
    def change(state):
        seen = {**state.get("seen", {}), **{i: now() for i in ids}}
        return {**state, **more, "seen": dict(sorted(seen.items(), key=lambda x: x[1])[-KEEP_SEEN:])}
    store.modify("alerts", {}, change)


async def send_new(store, machine_id):
    """Email the new roles. Returns {"sent": n, "note": why nothing was sent}. An email that failed is kept and sent
    again unchanged, so the script can tell a repeat."""
    chosen = store.settings().get("alert_machine")
    if chosen != machine_id:
        return {"sent": 0, "note": "another Mac sends the alerts" if chosen else "email alerts are off"}
    state = store.get("alerts", {})
    if not state.get("started"):
        mark(store, [j["id"] for j in fresh_jobs(store)], started=now())
        return {"sent": 0, "note": "first run: what is already open was noted, not sent"}
    waiting = state.get("waiting")
    if not waiting:
        jobs = due(store)[:MAX_JOBS]
        if not jobs:
            return {"sent": 0, "note": "nothing new worth an email"}
        waiting = {"ids": [j["id"] for j in jobs], "subject": f"{len(jobs)} new internship{'' if len(jobs) == 1 else 's'} worth applying to",
                   "body": "\n\n".join(card(j) for j in jobs), "key": digest([now(), [j["id"] for j in jobs]])[:32]}
        mark(store, [], waiting=waiting)
    await send(store, waiting["subject"], waiting["body"], waiting["key"])
    mark(store, waiting["ids"], waiting=None)
    return {"sent": len(waiting["ids"]), "note": ""}
