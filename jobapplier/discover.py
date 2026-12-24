"""New postings from public feeds: the job boards of companies you already track (Greenhouse, Lever, Ashby) and the
SimplifyJobs Summer 2027 list on GitHub. No scraping, no AI tokens: JSON that is published for this. Board matches
are kept in kv `discovered` and Simplify's in kv `simplify_jobs` until you add or dismiss them.

Dates: the company's own date wins (Greenhouse first_published, Lever createdAt, Ashby publishedAt), then the day
Simplify listed it. The source is stored with the date, and a date nobody gives stays unknown.

Every scan also records what each board listed in kv `posting_history`, so a role that comes back under a new
link on a later day is flagged as a repost (after career-ops' detect-reposts, MIT): same company, same set of
title words, a different URL, first seen on different days within 90 days. Two links first seen on the same day
are parallel openings, not a repost. Companies you marked do-not-apply are skipped. A company inside your re-apply
cooldown is still scanned; its roles are tagged as "applied recently"."""
import asyncio
import contextlib
import fcntl
import html
import re
from datetime import date, datetime, timedelta

import httpx
from bs4 import BeautifulSoup

from .postings import (
    age_hours,
    board_of,
    clean_link,
    degree_of,
    matches,
    posted,
    posting_id,
    verdict,
    work_status,
)
from .screen import Screen
from .store import SENT, normalize_company, now

SIMPLIFY = "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json"
SIMPLIFY_TERM = "Summer 2027"
READ_MAX = 200  # postings opened on their public board in one scan, newest first, to read what they require
HEADERS = {"User-Agent": "JobApplier/0.1"}

REPOST_WINDOW_DAYS = 90
TITLE_NOISE = {"the", "a", "an", "of", "and", "or", "for", "in", "at", "to", "with", "-", "|", "/"}


def title_key(title):
    """The set of words in a title, so word order and punctuation churn do not matter but a city or seniority word does."""
    return frozenset(w for w in re.findall(r"[a-z0-9+#]+", str(title or "").lower()) if w not in TITLE_NOISE)


def reposts(history, company_id, title, url, today=None):
    """Earlier postings at this company with the same title under another link, first seen on an earlier day
    within the window. Empty when the posting is new or a parallel opening."""
    today = today or date.today()
    key = title_key(title)
    out = []
    for p in history.get(company_id, []):
        if p["url"] == url or title_key(p["title"]) != key:
            continue
        first = date.fromisoformat(p["first_seen"][:10])
        if 1 <= (today - first).days <= REPOST_WINDOW_DAYS:
            out.append({"url": p["url"], "first_seen": p["first_seen"][:10], "title": p["title"]})
    return out


def record_history(history, company_id, postings, today):
    """Remember what the board listed today: first and last seen per link, trimmed to the window."""
    rows = {p["url"]: p for p in history.get(company_id, [])}
    for p in postings:
        key = p["url"]
        if not key:
            continue
        row = rows.get(key) or {"url": key, "title": p["title"], "first_seen": today, "last_seen": today}
        row["last_seen"] = today
        rows[key] = row
    cutoff = (date.fromisoformat(today) - timedelta(days=REPOST_WINDOW_DAYS * 2)).isoformat()
    history[company_id] = [r for r in rows.values() if r["last_seen"] >= cutoff]
    return history


def cooling_down(company, jobs, cooldown_days, today=None):
    """The most recent application to this company within the cooldown window, else None."""
    if not cooldown_days:
        return None
    today = today or date.today()
    recent = [j for j in jobs if j.get("company_id") == company["id"] and j.get("submitted_at")
              and j.get("status") in SENT
              and (today - date.fromisoformat(j["submitted_at"][:10])).days < int(cooldown_days)]
    return max(recent, key=lambda j: j["submitted_at"]) if recent else None

CLOSED_TEXT = re.compile(r"no longer accepting applications|position has been filled|this (job|position|posting) (is|has been) (closed|filled|removed)|"
                         r"job is no longer available|this job has expired|posting has expired|we are no longer accepting", re.I)


def feeds_for(company, jobs):
    """Every supported (portal, slug) board this company's jobs point at."""
    return list(dict.fromkeys(b for job in jobs if job.get("company_id") == company["id"] and (b := board_of(job["url"]))))


def plain(markup):
    return BeautifulSoup(html.unescape(markup or ""), "html.parser").get_text("\n", strip=True)


def lever_api(slug):
    return "https://api.eu.lever.co/v0/postings/" + slug[3:] if slug.startswith("eu:") else "https://api.lever.co/v0/postings/" + slug


def lever_posting(j):
    cat = j.get("categories") or {}
    text = "\n".join([j.get("descriptionPlain") or "", *(f"{x.get('text', '')}\n{plain(x.get('content'))}" for x in j.get("lists") or []), j.get("additionalPlain") or ""])
    return {"url": j.get("hostedUrl", ""), "title": j.get("text", ""), "location": "; ".join(cat.get("allLocations") or []) or cat.get("location") or "",
            **posted(j.get("createdAt"), "lever"), "text": text}


async def fetch_feed(client, portal, slug):
    """Everything a board lists: url, title, location, posted_at, date_source, and the posting text when it comes along."""
    if portal == "greenhouse":
        r = await client.get(f"https://boards-api.greenhouse.io/v1/boards/{slug.removeprefix('eu:')}/jobs")
        r.raise_for_status()
        return [{"url": j.get("absolute_url", ""), "id": f"greenhouse:{j['id']}" if j.get("id") else "", "title": j.get("title", ""),
                 "location": (j.get("location") or {}).get("name") or "", **posted(j.get("first_published"), "greenhouse")} for j in r.json().get("jobs", [])]
    if portal == "lever":
        r = await client.get(lever_api(slug), params={"mode": "json"})
        r.raise_for_status()
        return [lever_posting(j) for j in r.json()]
    if portal == "ashby":
        r = await client.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
        r.raise_for_status()
        return [{"url": j.get("jobUrl", ""), "title": j.get("title", ""),
                 "location": "; ".join(x for x in [j.get("location"), *(s.get("location") for s in j.get("secondaryLocations") or [])] if x),
                 **posted(j.get("publishedAt"), "ashby"), "text": j.get("descriptionPlain") or ""}
                for j in r.json().get("jobs", []) if j.get("isListed") is not False]
    return []


async def fetch_simplify(client):
    r = await client.get(SIMPLIFY, timeout=90)
    r.raise_for_status()
    rows = r.json()
    if not isinstance(rows, list) or not any(isinstance(x, dict) and x.get("active") for x in rows):
        raise ValueError("The Simplify list came back empty or in a new format.")
    return rows


def reason(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return (str(exc) or type(exc).__name__)[:80]


@contextlib.contextmanager
def one_at_a_time(store, name, busy):
    """A lock shared by the app and the daily scan, which is a separate process."""
    with open(store.root / f"{name}.lock", "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError(busy) from None
        yield


def one_scan(store):
    return one_at_a_time(store, "scan", "A scan is already running. Try again in a minute.")


def known_ids(store):
    """Postings that are already in your list, or that you dismissed."""
    return {posting_id(j["url"]) for j in store.jobs()} | {posting_id(u) for u in store.get("discover_dismissed", {})}


def read_text(entry, text, who):
    """Keep what the posting's text says about who may apply and which of your skills it names, not the text itself."""
    return {**entry, **who.read(entry.get("title", ""), text), "requires": work_status(f"{entry.get('title', '')}\n{text}"), "checked": True,
            "degree": entry.get("degree") or degree_of(entry.get("title"), text=text)}


def repair(entry):
    """Entries from before dates had a source: Greenhouse's was the last update, which says nothing about when the job
    was posted, so it becomes unknown until the board is read again."""
    if "date_source" in entry:
        return entry
    board = board_of(entry["url"])
    source = "ashby" if board and board[0] == "ashby" else ""
    return {**entry, **posted(entry.get("posted_at") if source else None, source)}


def same_role(a, b):
    """The same opening under two links: same company, same title words, and no conflict about the place."""
    return normalize_company(a.get("company")) == normalize_company(b.get("company")) and title_key(a.get("title")) == title_key(b.get("title")) \
        and bool(places(a) & places(b))


def places(entry):
    text = "; ".join(entry.get("locations") or [entry.get("location") or ""])
    return {x.split(",")[0].strip().lower() for x in re.split(r"[;|]", text)}


async def find_new(store, who=None):
    """Scan the boards of every company you track once. Returns {"checked": n, "new": n, "errors": [...]}."""
    who = who or Screen(store.profile_text())
    settings = store.settings()
    jobs = store.jobs()
    boards, errors, skipped = [], [], 0
    async with httpx.AsyncClient(timeout=60, headers=HEADERS) as client:
        companies = [(c, feeds) for c in store.companies() if (feeds := feeds_for(c, jobs))]
        blocked = {f for c, feeds in companies if c.get("do_not_apply") for f in feeds}
        seen = set()  # two company records can share a board: it is read once
        for company, feeds in companies:
            if company.get("do_not_apply"):
                skipped += 1
                continue
            for portal, slug in feeds:
                if (portal, slug) in seen | blocked:
                    continue
                seen.add((portal, slug))
                try:
                    postings = await fetch_feed(client, portal, slug)
                except Exception as exc:
                    errors.append(f"{company['name']}: {reason(exc)}")
                    postings = None
                boards.append((company, f"{portal}:{slug}", postings))
                await asyncio.sleep(0.5)
    history, today, stats = store.get("posting_history", {}), now()[:10], {"new": 0}

    def merge(found):
        known = known_ids(store)
        found = {k: repair(e) for k, e in found.items()}
        by_id = {posting_id(k): k for k in found}
        for company, board, postings in boards:
            if postings is None:
                continue
            listed = set()
            for p in postings:
                pid = p.get("id") or posting_id(p["url"])
                if not pid or not p["url"].startswith("http"):
                    continue
                listed.add(pid)
                key = by_id.get(pid)
                if not key and (pid in known or not matches(p["title"], settings.get("discover_keywords", ""))):
                    continue
                text = p.get("text")
                fresh = {k: p.get(k, "") for k in ("title", "location", "posted_at", "date_source")}
                if key:
                    entry = {**found[key], **fresh, "closed": False}
                else:
                    key = by_id[pid] = clean_link(p["url"])
                    earlier = reposts(history, company["id"], p["title"], key)
                    entry = {**fresh, "url": key, "company": company["name"], "company_id": company["id"], "found_at": now(),
                             "repost_of": earlier[0]["first_seen"] if earlier else ""}
                    stats["new"] += 1
                entry.update(id=pid, board=board)
                found[key] = read_text(entry, text, who) if text else entry
            for pid, key in list(by_id.items()):
                e = found.get(key)
                if not e or (e.get("board") or ":".join(board_of(key) or ())) != board:
                    continue
                if not matches(e["title"], settings.get("discover_keywords", "")):
                    del found[key], by_id[pid]  # matched only under the old rule, where "intern" found "International"
                elif pid not in listed:
                    found[key] = {**e, "closed": True}
        return found
    store.modify("discovered", {}, merge)
    for company, _, postings in boards:
        if postings:
            record_history(history, company["id"], [{**p, "url": clean_link(p["url"])} for p in postings if p["url"].startswith("http")], today)
    store.set("posting_history", history)
    checked = len(boards)
    store.set("discover_last", {"at": now(), "checked": checked, "new": stats["new"], "errors": errors, "skipped": skipped})
    if stats["new"]:
        store.event(None, f"Found {stats['new']} new posting(s) at the companies you track.")
    return {"checked": checked, "new": stats["new"], "errors": errors}


async def find_simplify(store, client):
    """Refresh the Simplify list: active Summer 2027 roles in your fields. Closed ones drop out by themselves."""
    rows = await fetch_simplify(client)
    stats = {"new": 0}

    def merge(old):
        known, out = known_ids(store), {}
        found = {k: e for k, e in store.get("discovered", {}).items() if not e.get("closed")}
        boards, titles = {posting_id(k) for k in found}, {}
        for e in found.values():
            titles.setdefault((normalize_company(e["company"]), title_key(e["title"])), []).append(e)
        for x in rows:
            if not x.get("active") or not x.get("is_visible", True) or SIMPLIFY_TERM not in (x.get("terms") or []):
                continue
            url, pid = x.get("url") or "", posting_id(x.get("url"))
            if not pid or pid in known or pid in boards:
                continue
            entry = {"id": pid, "url": clean_link(url), "title": x.get("title") or "", "company": x.get("company_name") or "",
                     "locations": x.get("locations") or [], "location": "; ".join(x.get("locations") or []), "category": x.get("category") or "",
                     "degree": degree_of(x.get("title"), x.get("degrees") or []), "source": "simplify", **posted(x.get("date_posted"), "simplify"),
                     "requires": ["citizenship"] if "citizenship is required" in str(x.get("sponsorship")).lower() else []}
            if not verdict(entry)["relevant"]:
                continue
            if not pid.startswith(("greenhouse:", "lever:", "ashby:")) and any(
                    same_role(entry, e) for e in titles.get((normalize_company(entry["company"]), title_key(entry["title"])), [])):
                continue  # the company's own site for a role its board already gave us
            before = old.get(pid)
            if before:
                entry["found_at"] = before["found_at"]
                if before.get("checked"):
                    entry.update({k: before[k] for k in ("requires", "checked", "degree", "skills", "graduation", "screened") if k in before})
                    if before.get("date_source") not in {"", "simplify"}:
                        entry.update(posted_at=before["posted_at"], date_source=before["date_source"])
            else:
                entry["found_at"] = now()
                stats["new"] += 1
            twin = out.get(pid)
            if not twin or (entry["posted_at"] or "9") < (twin["posted_at"] or "9"):  # listed twice: the first listing counts
                out[pid] = entry
        return out
    kept = store.modify("simplify_jobs", {}, merge)
    # A board that gives no date of its own can still use the day Simplify listed the role.
    listed = {posting_id(x.get("url")): x.get("date_posted") for x in rows}

    def dates(found):
        return {k: {**e, **posted(listed[posting_id(k)], "simplify")} if not e.get("posted_at") and listed.get(posting_id(k)) else e for k, e in found.items()}
    store.modify("discovered", {}, dates)
    return {"new": stats["new"], "kept": len(kept)}


async def read_posting(client, entry, boards):
    """The company's own record of one posting: {"text", "posted_at", "date_source"}, {"closed": True}, or None."""
    portal, number = entry["id"].split(":", 1)
    board = tuple(entry["board"].split(":", 1)) if entry.get("board") else board_of(entry["url"])
    if not board or board[0] != portal:
        return None
    slug = board[1]
    if portal == "greenhouse":
        r = await client.get(f"https://boards-api.greenhouse.io/v1/boards/{slug.removeprefix('eu:')}/jobs/{number}")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        j = r.json()
        return {"text": plain(j.get("content")), **posted(j.get("first_published"), "greenhouse")}
    if portal == "lever":
        r = await client.get(f"{lever_api(slug)}/{number}")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return lever_posting(r.json())
    if slug not in boards:  # Ashby has no address for a single posting, so its board is read once
        boards[slug] = asyncio.ensure_future(fetch_feed(client, portal, slug))
    return next((p for p in await boards[slug] if posting_id(p["url"]) == entry["id"]), None)


async def read_requirements(store, client, who):
    """Open postings on their own public board: for the company's date, any citizenship or clearance rule, and the skills
    they name. One read before your skills or graduation date changed is read again."""
    todo = [(key, k, e) for key in ("discovered", "simplify_jobs") for k, e in store.get(key, {}).items()
            if not (e.get("checked") and e.get("screened") == who.version) and not e.get("closed") and str(e.get("id", "")).startswith(("greenhouse:", "lever:", "ashby:"))
            and (key == "simplify_jobs" or verdict(e)["relevant"])]
    todo.sort(key=lambda t: t[2].get("posted_at") or "", reverse=True)
    gate, boards, got = asyncio.Semaphore(6), {}, {"discovered": {}, "simplify_jobs": {}}

    async def one(key, k, e):
        async with gate:
            try:
                detail = await read_posting(client, e, boards)
            except Exception:
                return  # stays "not checked" and is tried again on the next scan
            if detail and detail.get("text"):
                got[key][k] = detail
    await asyncio.gather(*(one(*t) for t in todo[:READ_MAX]))
    for key, details in got.items():
        def merge(entries, details=details):
            for k, d in details.items():
                if k in entries:
                    own = {f: d[f] for f in ("posted_at", "date_source")} if d.get("posted_at") else {}
                    entries[k] = read_text({**entries[k], **own}, d["text"], who)
            return entries
        if details:
            store.modify(key, {}, merge)
    return {"read": sum(len(d) for d in got.values()), "tried": min(len(todo), READ_MAX)}


async def scan_all(store):
    """The whole scan: tracked boards, the Simplify list, then what recent postings require."""
    with one_scan(store):
        who = Screen(store.profile_text())
        result = {**await find_new(store, who), "simplify_new": 0, "simplify_ok": False}
        async with httpx.AsyncClient(timeout=30, headers=HEADERS, follow_redirects=True) as client:
            try:
                result.update(simplify_new=(await find_simplify(store, client))["new"], simplify_ok=True)
            except Exception as exc:
                result["errors"] = [*result["errors"], f"Simplify: {reason(exc)}"]
            await read_requirements(store, client, who)
        store.set("discover_last", {**store.get("discover_last", {}), "at": now(), "errors": result["errors"], "simplify_new": result["simplify_new"]})
        if result["simplify_new"]:
            store.event(None, f"Found {result['simplify_new']} new role(s) on the Simplify Summer 2027 list.")
    return result


def fresh_jobs(store, at=None):
    """Every open posting found so far, newest day first and, within a day, your priority fields first. Unknown dates
    come last. Each has its likely fit from the free screen and the AI's score if it was one of the few checked. Roles that
    don't fit are included with the reason, so nothing disappears without a trace."""
    jobs, settings, who = store.jobs(), store.settings(), Screen(store.profile_text())
    scores = store.get("first_pass", {}).get("scores", {})
    known, names, companies = known_ids(store), {}, store.companies()
    for c in companies:
        for name in (c["name"], *c.get("aliases", []), *c.get("keys", [])):
            if normalize_company(name) and c not in names.setdefault(normalize_company(name), []):
                names[normalize_company(name)].append(c)
    by_company = {c["id"]: c for c in companies}
    out, seen = [], set()
    for e in [*store.get("discovered", {}).values(), *store.get("simplify_jobs", {}).values()]:
        e = repair(e)
        pid = e.get("id") or posting_id(e["url"])
        if e.get("closed") or pid in known or pid in seen:
            continue
        company = by_company.get(e.get("company_id"))
        same = names.get(normalize_company(company["name"] if company else e["company"]), [])  # one employer can have two records
        company = company or (same[0] if same else None)
        if any(c.get("do_not_apply") for c in same):
            continue
        seen.add(pid)
        recent = max((r for c in same if (r := cooling_down(c, jobs, settings.get("reapply_cooldown_days", 0)))), key=lambda j: j["submitted_at"], default=None)
        hours = age_hours(e, at)
        day = datetime.fromisoformat(e["posted_at"]).astimezone().date().isoformat() if hours is not None else ""
        says, checked = verdict(e), scores.get(pid) or {}
        fit = {k: checked[k] for k in ("score", "summary", "hard_stops", "ai", "at")} if checked.get("score") is not None else None
        out.append({**{k: e.get(k, "") for k in ("url", "title", "company", "location", "posted_at", "date_source", "found_at", "repost_of", "degree")},
                    "id": pid, "source": e.get("source") or "board", "company_id": company["id"] if company else "", "requires": e.get("requires") or [],
                    "checked": bool(e.get("checked")), "applied_recently": recent["submitted_at"][:10] if recent else "",
                    "hours": hours, "day": day, **says, **who.rate(e, says["rank"]),
                    "fit": fit, "worth": bool(fit and checked["decision"] == "apply")})
    out.sort(key=lambda e: e["posted_at"], reverse=True)
    out.sort(key=lambda e: (e["level"] == "low", e["rank"], -e["points"]))
    out.sort(key=lambda e: e["day"], reverse=True)
    return out


def drop(store, urls, dismiss=False):
    """Take postings out of the new list: added to your jobs, or dismissed for good."""
    ids = {posting_id(u) for u in urls} - {""}
    if dismiss:
        store.modify("discover_dismissed", {}, lambda d: {**d, **{u: now() for u in urls}})
    for key in ("discovered", "simplify_jobs"):
        entries = store.get(key, {})
        if any((e.get("id") or posting_id(e["url"])) in ids for e in entries.values()):
            store.modify(key, {}, lambda es: {k: e for k, e in es.items() if (e.get("id") or posting_id(e["url"])) not in ids})
