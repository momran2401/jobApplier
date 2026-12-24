"""The daily AI check of the most promising new postings. One AI, a fixed number of jobs a day, results kept apart from
your job list until you add one. The free screen (screen.py) picks the candidates; nothing is applied to.

A job costs two short AI calls: its requirements, then your profile against them. The day's count goes up before the
first call, so a crash or a restart can never spend more than the limit."""
import asyncio
import re
from datetime import datetime, timedelta, timezone

import httpx

from . import fit as fitmod
from .ai import Model
from .discover import (
    CLOSED_TEXT,
    HEADERS,
    drop,
    fresh_jobs,
    one_at_a_time,
    read_posting,
    read_text,
    title_key,
)
from .postings import posting_id
from .screen import MEDIUM, Screen
from .store import digest, now
from .workflow import SCORE_WAIT, THIN_PAGE, PostingGone, fetch_text

KEY = "first_pass"
WINDOW_HOURS = 7 * 24
MAX_OPENED = 15  # postings opened in one run to find ones worth the AI's time
MAX_TRIES = 2
KEEP_DAYS = 120
BLOCKERS = {"citizenship", "clearance"}  # a green card is not enough for these


def today():
    return datetime.now().astimezone().date().isoformat()


def used_today(store):
    day = store.get(KEY, {}).get("day") or {}
    return day.get("used", 0) if day.get("date") == today() else 0


def reserve(store, limit):
    """Take one of today's checks, or return False when they are used up."""
    took = []

    def change(state):
        day = state.get("day") or {}
        used = day.get("used", 0) if day.get("date") == today() else 0
        if used >= limit:
            return state
        took.append(1)
        return {**state, "day": {"date": today(), "used": used + 1}}
    store.modify(KEY, {}, change)
    return bool(took)


def remember(store, pid, result):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).isoformat()

    def change(state):
        old = state.get("scores", {})
        tries = 0 if "score" in result else result.pop("tries", 1) + (old.get(pid) or {}).get("tries", 0)
        scores = {**old, pid: {**result, "tries": tries, "at": now()}}
        return {**state, "scores": {k: v for k, v in scores.items() if v["at"] >= cutoff}}
    store.modify(KEY, {}, change)


def candidates(store):
    """New postings worth an AI check, best first: the last 48 hours before the rest of the week, then by
    screen points. A title that says nothing about your skills waits until the others are done."""
    tried = store.get(KEY, {}).get("scores", {})
    jobs = [j for j in fresh_jobs(store) if j["relevant"] and j["level"] != "low" and not BLOCKERS & set(j["requires"]) and not j["applied_recently"]
            and j["fit"] is None and tried.get(j["id"], {}).get("tries", 0) < MAX_TRIES and j["hours"] is not None and j["hours"] <= WINDOW_HOURS]
    return sorted(jobs, key=lambda j: (j["points"] < MEDIUM, j["hours"] > 48, -j["points"], j["rank"], j["hours"]))


def stored(store, pid):
    """The stored entry of a posting: (kv key, its key there, entry)."""
    return next(((key, k, e) for key in ("discovered", "simplify_jobs") for k, e in store.get(key, {}).items()
                 if (e.get("id") or posting_id(e["url"])) == pid), (None, None, None))


async def open_posting(job, entry):
    """The posting's text: from its page, which is also what a full score reads, else from its public board."""
    problem = "The page has no readable description."
    try:
        page = await fetch_text(job["url"])
        words = title_key(job["title"])
        if len(page["text"]) >= THIN_PAGE and len(words & title_key(page["text"])) * 2 >= len(words):
            return page["text"]
    except PostingGone:
        raise
    except Exception as exc:
        problem = (str(exc) or type(exc).__name__)[:200]
    if job["id"].startswith(("greenhouse:", "lever:", "ashby:")):
        async with httpx.AsyncClient(timeout=30, headers=HEADERS, follow_redirects=True) as client:
            detail = await read_posting(client, {**entry, "id": job["id"]}, {})
        if detail and len(detail.get("text") or "") >= THIN_PAGE:
            return detail["text"]
    raise ValueError(problem)


async def check(store, job, text):
    """One AI's score for one posting. Raises when the AI could not answer."""
    name, profile = store.settings()["provider"], store.profile_text()
    model = Model(store, max_calls=2, only=name)
    posting = {"title": job["title"], "company": job["company"], "location": job["location"], "description": text}
    checklist = await asyncio.wait_for(fitmod.make_checklist(model, posting), SCORE_WAIT)
    if not checklist:
        return None
    answer = await asyncio.wait_for(fitmod.judge(model, profile, posting, checklist), SCORE_WAIT)
    report = fitmod.report(checklist, answer)
    return {"score": report["score"], "decision": report["decision"], "summary": report["summary"], "hard_stops": report["hard_stops"], "ai": name,
            "reuse": {"fit_checklist": {"of": digest(re.sub(r"\s+", " ", text).strip()), "items": checklist},
                      "fit_answers": {name: {"key": fitmod.answer_key(checklist, text, profile), "checklist": digest(checklist), "answer": answer}}}}


async def score_best(store):
    """Use what is left of today's AI checks on the best new postings. Returns {"scored", "used", "error"}."""
    limit, done, error = store.settings()["daily_scores"], 0, ""
    if not limit or not store.profile_text().strip():
        return {"scored": 0, "used": used_today(store), "error": ""}
    with one_at_a_time(store, "first-pass", "The AI check is already running."):
        who, failed = Screen(store.profile_text()), 0
        for job in candidates(store)[:MAX_OPENED]:
            if used_today(store) >= limit or failed >= 2:
                break
            key, k, entry = stored(store, job["id"])
            if not entry:
                continue
            try:
                text = await open_posting(job, entry)
                closed = bool(CLOSED_TEXT.search(text[:6000]))
            except PostingGone:
                closed = True
            except Exception as exc:
                remember(store, job["id"], {"error": (str(exc) or type(exc).__name__)[:200]})
                continue
            if closed:
                drop(store, [job["url"]])
                remember(store, job["id"], {"error": "This posting is closed.", "tries": MAX_TRIES})
                continue
            store.modify(key, {}, lambda es: {**es, k: read_text(es[k], text, who)} if k in es else es)  # noqa: B023
            seen = next((j for j in fresh_jobs(store) if j["id"] == job["id"]), None)
            if not seen or not seen["relevant"] or seen["level"] == "low" or BLOCKERS & set(seen["requires"]):
                continue  # its text rules it out, for free
            if not reserve(store, limit):
                break
            try:
                result = await check(store, seen, text)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                error, failed = (str(exc) or "The AI took too long.")[:300], failed + 1
                remember(store, job["id"], {"error": error})
                continue
            failed = 0
            if not result or result["score"] is None:
                remember(store, job["id"], {"error": "No requirements were found in this posting.", "tries": MAX_TRIES})
                continue
            remember(store, job["id"], result)
            done, error = done + 1, ""
        store.modify(KEY, {}, lambda s: {**s, "error": error})
    return {"scored": done, "used": used_today(store), "error": error}


def carry_over(store, job):
    """A job you add keeps the answer it already has, so a full score does not ask that AI again."""
    reuse = (store.get(KEY, {}).get("scores", {}).get(posting_id(job["url"])) or {}).get("reuse")
    if reuse:
        store.update(job["id"], reuse, invalidate=False)


def status(store):
    return {"used": used_today(store), "limit": store.settings()["daily_scores"], "error": store.get(KEY, {}).get("error", "")}
