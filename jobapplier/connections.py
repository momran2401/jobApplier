"""Your own LinkedIn connections beside each job: merging a new Connections.csv into the saved list, matching people to
employers, and telling staff from students and interns. Everything comes from the file you export; LinkedIn is never read.

Since December 20, 2026 LinkedIn leaves company, job title and email out of the export. So a new file never replaces the
list: it adds and hides people, and the details from earlier files (or typed in by you) stay, with their date."""
import re
from datetime import datetime

from .store import normalize_company, now

# Titles of people who are still studying or only passing through. Whole words. "Fellow" alone is often senior staff.
STUDENT = re.compile(
    r"\bintern(ship)?\b(?!\s+(program\s+\w|recruit\w*|coordinator|manager|hiring))|\bco-?op\b|\bincoming\b|\bunder-?grad(uate)?\b"
    r"|\bstudents?\b(?!\s+(success|services|affairs|life|engagement|experience|recruit\w*|program))|\bgrad(uate)?\s+(student|assistant|research(er)?)\b"
    r"|\b(research|teaching|course)\s+assistant\b(?!\s+professor)|\bsummer\s+(\w+\s+)?(analyst|associate)\b"
    r"|(?<!postdoctoral )(?<!senior )(?<!principal )\b(research|teaching)\s+fellow\b", re.I)
RECRUITER = re.compile(r"recruit|talent|human resources|\bhr\b|people (partner|operations)|sourcer|university relations", re.I)
TECHNICAL = re.compile(r"engineer|developer|manager|director|architect|scientist|technical|\blead\b|founder|\bc[et]o\b|head of|vice president|\bvp\b", re.I)
SUFFIX = re.compile(r"\b(corporation|corp|incorporated|inc|llc|ltd|limited|co|company|industries|holdings|group|plc|technologies|technology)\b")
# One word like these at the start of a longer name says nothing: General Motors is not General Dynamics.
GENERIC = {"general", "applied", "national", "american", "united", "advanced", "texas", "first", "base", "blue", "north", "south", "east", "west", "global",
           "international", "universal", "stealth", "university", "digital", "open", "true", "bright", "next", "city", "state", "western", "northern",
           "southern", "eastern", "central", "pacific", "atlantic", "smart", "energy", "power", "data", "cloud", "health", "space", "robotics", "federal",
           "department", "school", "college", "institute", "center", "world", "element", "standard", "analog", "micro", "modern", "native", "capital", "apex", "sierra", "ascend"}


# ---- people ----
def kind(position):
    """staff, student or unknown, from the job title alone."""
    if not str(position or "").strip():
        return "unknown"
    return "student" if STUDENT.search(position) else "staff"


def order(row):
    title = row.get("position", "")
    return (bool(row.get("missing_since")), {"staff": 0, "unknown": 1, "student": 2}[kind(title)],
            0 if RECRUITER.search(title) else 1 if TECHNICAL.search(title) else 2, row["name"].lower())


def shown(row, listed=""):
    out = {k: row.get(k, "") for k in ("name", "url", "company", "position", "connected_on", "details_at")}
    return {**out, "kind": kind(row.get("position")), "missing": bool(row.get("missing_since")), "edited": bool(row.get("edited")), "listed_as": listed}


# ---- merging a new file ----
def link_key(url):
    return re.sub(r"^https?://(www\.)?", "", str(url or "").strip().lower()).rstrip("/")


def same_person(row):
    """Name and the day you connected: how a person is recognised after changing their profile link."""
    return (row["name"].strip().lower(), day(row.get("connected_on")))


def day(text):
    for form in ("%d %b %Y", "%d-%b-%y", "%d-%b-%Y", "%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(str(text or "").strip(), form).date().isoformat()
        except ValueError:
            pass
    return ""


def latest(rows):
    return max((day(r.get("connected_on")) for r in rows), default="")


def unique(rows):
    """{name and day: row}, leaving out any pair that fits more than one row."""
    out, twice = {}, set()
    for r in rows:
        k = same_person(r)
        if not all(k):
            continue
        twice |= {k} & out.keys()
        out[k] = r
    return {k: r for k, r in out.items() if k not in twice}


def merge(saved, rows, details, at):
    """The saved list with one more file worked in. Returns (saved, stats, changes), where changes pairs each person's
    old and new row. An older file than the last one only fills gaps: it never hides anyone or brings old jobs back."""
    before = []
    for r in saved.get("rows", []):
        known = r.get("company") or r.get("position")
        before.append({**r, "details_at": r.get("details_at") or (saved.get("imported_at", "")[:10] if known else "")})
    current = [r for r in before if not r.get("missing_since")]
    newest = latest(rows)
    older = bool(current) and newest < latest(current)
    key = lambda r: link_key(r["url"]) or same_person(r)  # noqa: E731
    fresh = {}
    for r in rows:
        fresh.setdefault(key(r), r)
    old = {key(r): r for r in before}
    moved = unique([r for k, r in old.items() if k not in fresh])
    renamed = {key(r): moved[p] for p, r in unique([r for k, r in fresh.items() if k not in old]).items() if p in moved}
    out, changes, used = [], [], set()
    stats = {"new": 0, "updated": 0, "relinked": len(renamed), "hidden": 0, "older_file": older}
    for k, r in fresh.items():
        was = old.get(k) or renamed.get(k)
        has = details and bool(r["company"] or r["position"])
        if not was:
            row = {**r, "details_at": newest if has else "", **({"missing_since": at} if older else {})}
            stats["new"] += 1
        else:
            used.add(key(was))
            row = {**was, "email": was.get("email") or r["email"]}
            if not older:
                row.update(name=r["name"] or was["name"], url=r["url"] or was["url"], connected_on=r["connected_on"] or was["connected_on"])
                row.pop("missing_since", None)
            blank = not (was.get("company") or was.get("position"))
            if has and not was.get("edited") and (blank or not older):
                stats["updated"] += (row["company"], row["position"]) != (r["company"], r["position"])
                row.update(company=r["company"], position=r["position"], details_at=newest)
            changes.append((was, row))
        out.append(row)
    for k, r in old.items():
        if k in used:
            continue
        if not older and not r.get("missing_since"):
            r = {**r, "missing_since": at}
            stats["hidden"] += 1
        out.append(r)
    visible = [r for r in out if not r.get("missing_since")]
    stats.update(count=len(visible), unknown=sum(not r["company"] for r in visible))
    return {"imported_at": at, "count": len(visible), "rows": out}, stats, changes


def edit(store, url, company, position):
    """A company and title you filled in yourself. No file overwrites them later."""
    found = []

    def change(saved):
        for r in (saved or {}).get("rows", []):
            if r["url"] and link_key(r["url"]) == link_key(url):
                r.update(company=str(company).strip()[:160], position=str(position).strip()[:160], details_at=now()[:10], edited=True)
                found.append(r)
        return saved
    if not store.get("connections"):
        raise KeyError(url)
    store.modify("connections", None, change)
    if not found:
        raise KeyError(url)
    return shown(found[0])


def search(store, text="", unknown=False, limit=40):
    words = text.lower().split()
    rows = [r for r in (store.get("connections") or {}).get("rows", []) if (not unknown or not r["company"] and not r.get("missing_since"))
            and all(w in f"{r['name']} {r['company']} {r['position']}".lower() for w in words)]
    return {"total": len(rows), "people": [shown(r) for r in sorted(rows, key=order)[:limit]]}


# ---- matching people to employers ----
def name_words(name):
    text = SUFFIX.sub(" ", re.sub(r"[^a-z0-9 ]+", " ", str(name or "").lower().replace("'", "").replace("’", "")))
    out = text.split()
    return tuple(out[1:] if out[:1] == ["the"] and len(out) > 1 else out)


def variants(name):
    """A name as written, without its brackets, the short name inside them, and both halves of "NASA - National ..."."""
    text = str(name or "")
    inside = [x for x in re.findall(r"\(([^)]+)\)", text) if re.fullmatch(r"[A-Z][A-Za-z0-9&]{2,}", x.strip())]
    bare = re.sub(r"\([^)]*\)", " ", text)
    halves = re.split(r"\s+[-–|]\s+", bare)
    short = [halves[0]] if len(halves) > 1 else []
    return {w for w in map(name_words, [text, bare, *inside, *short]) if w}


def match(a, b):
    """exact, similar or "" for two sets of name variants. Similar: one name starts with the other, word by word."""
    if {"".join(x) for x in a} & {"".join(y) for y in b}:
        return "exact"
    for x in a:
        for y in b:
            small, big = sorted((x, y), key=len)
            if len(small) < len(big) and big[:len(small)] == small and len("".join(small)) >= 4 and not (len(small) == 1 and small[0] in GENERIC):
                return "similar"
    return ""


def by_company(store, names):
    """{company name: the people you know there}, leaving out companies where you know nobody."""
    groups = {}
    for r in (store.get("connections") or {}).get("rows", []):
        if r["company"]:
            groups.setdefault(r["company"], []).append(r)
    listed = {name: variants(name) for name in groups}
    index = {}  # only names that share their first word or their whole spelling can match
    for name, theirs in listed.items():
        for key in {k for words in theirs for k in (words[0], "".join(words))}:
            index.setdefault(key, set()).add(name)
    also = {}
    for c in store.companies():
        for name in (c["name"], *c.get("aliases", [])):
            also.setdefault(normalize_company(name), set()).update(c["name"] and [c["name"], *c.get("aliases", [])])
    out = {}
    for name in names:
        if not normalize_company(name):
            continue
        mine = set().union(*(variants(n) for n in {name, *also.get(normalize_company(name), ())}))
        near = set().union(*(index.get(k, ()) for words in mine for k in (words[0], "".join(words))))
        people = [(r, "" if how == "exact" else their) for their in near if (how := match(mine, listed[their])) for r in groups[their]]
        if people:
            out[name] = [shown(r, listed) for r, listed in sorted(people, key=lambda p: order(p[0]))]
    return out
