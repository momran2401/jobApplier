"""New postings: dates and identity, the cooldown tag, the Simplify list, the daily scan and its alerts.
Every feed, company, profile and AI answer here is made up; conftest blocks the network and the real Keychain."""
import json
import plistlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from jobapplier import alerts, discover, firstpass, scan
from jobapplier import postings as P
from jobapplier.app import create_app
from jobapplier.screen import Screen, graduation_conflict
from jobapplier.store import Store

NOW = datetime.now(timezone.utc)
LEVER_ID, ASHBY_ID = "09846827-b931-4a9f-bd64-c3bb8860187b", "f657c2f5-125e-42b6-a68a-646bbea3d155"


def ago(**kw):
    return (NOW - timedelta(**kw)).isoformat()


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


@pytest.fixture
def web(monkeypatch):
    """The internet, as a dict of address -> JSON (or a status code). Records what was posted."""
    pages, sent = {}, []

    def answer(request):
        url = str(request.url).split("?")[0]
        if request.method == "POST":
            sent.append(json.loads(request.content))
            queue = pages.get(url, [])
            code, body = queue.pop(0) if queue else (204, None)
            return httpx.Response(code, json=body)
        page = pages.get(url, 404)
        return httpx.Response(page) if isinstance(page, int) else httpx.Response(200, json=page)
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**{**kw, "transport": httpx.MockTransport(answer)}))
    monkeypatch.setattr(discover.asyncio, "sleep", AsyncMock())
    pages[discover.SIMPLIFY] = [simplify("https://careers.example.org/closed", active=False), simplify("https://careers.example.org/open", title="Accounting Intern")]
    return SimpleNamespace(pages=pages, sent=sent)


def track(store, name, url, **changes):
    job, _ = store.add_job(url)
    store.update(job["id"], {"company": name, **changes}, invalidate=False)
    return store.link_job_company(job["id"])


def gh(number, title="Firmware Intern", board="acme", **more):
    return {"id": number, "absolute_url": f"https://boards.greenhouse.io/{board}/jobs/{number}", "title": title,
            "location": {"name": "Austin, TX"}, "updated_at": ago(minutes=5), "first_published": ago(hours=3), **more}


def simplify(url, title="Embedded Software Intern", company="Beta Labs", **more):
    return {"id": url, "url": url, "title": title, "company_name": company, "active": True, "is_visible": True, "terms": ["Summer 2027"],
            "locations": ["Austin, TX"], "degrees": ["Bachelor's"], "category": "Hardware", "sponsorship": "Other",
            "date_posted": int((NOW - timedelta(hours=2)).timestamp()), "date_updated": int(NOW.timestamp()), **more}


BOARD = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"


# ---- (a) dates, identity, cooldown, freshness ----
@pytest.mark.asyncio
async def test_each_board_gives_its_own_posting_date(web):
    web.pages[BOARD] = {"jobs": [gh(1, first_published="2026-11-02T09:00:00-05:00"), gh(2, first_published=None)]}
    web.pages["https://api.lever.co/v0/postings/acme"] = [{"hostedUrl": f"https://jobs.lever.co/acme/{LEVER_ID}", "text": "RF Intern",
                                                           "createdAt": 1793620800000, "categories": {"location": "Austin"}}]
    web.pages["https://api.ashbyhq.com/posting-api/job-board/acme"] = {"jobs": [
        {"jobUrl": f"https://jobs.ashbyhq.com/acme/{ASHBY_ID}", "title": "Intern", "location": "Austin", "publishedAt": "2026-11-03T10:00:00.000Z"},
        {"jobUrl": "https://jobs.ashbyhq.com/acme/x", "title": "Hidden", "isListed": False}]}
    async with httpx.AsyncClient() as c:
        first, second = await discover.fetch_feed(c, "greenhouse", "acme")
        lever, = await discover.fetch_feed(c, "lever", "acme")
        ashby, = await discover.fetch_feed(c, "ashby", "acme")
    assert (first["posted_at"], first["date_source"]) == ("2026-11-02T14:00:00+00:00", "greenhouse")
    assert (second["posted_at"], second["date_source"]) == ("", "")  # never falls back to the update date
    assert (lever["posted_at"], lever["date_source"]) == ("2026-11-02T12:00:00+00:00", "lever")
    assert (ashby["posted_at"], ashby["date_source"]) == ("2026-11-03T10:00:00+00:00", "ashby")


@pytest.mark.parametrize("value", [None, "", "soon", 0, True, (NOW + timedelta(days=9)).isoformat(), 1e30])
def test_a_date_that_makes_no_sense_is_unknown(value):
    assert P.posted(value, "lever") == {"posted_at": "", "date_source": ""}


def test_one_posting_has_one_id_whatever_the_link():
    same = [["https://boards.greenhouse.io/acme/jobs/55?gh_src=x", "https://job-boards.greenhouse.io/acme/jobs/55", "https://acme.com/careers?gh_jid=55&utm_source=a"],
            [f"https://jobs.lever.co/acme/{LEVER_ID}", f"https://jobs.lever.co/acme/{LEVER_ID}/apply?lever-source=x"],
            [f"https://jobs.ashbyhq.com/acme/{ASHBY_ID}/application?embed=true", f"https://acme.com/jobs?ashby_jid={ASHBY_ID}"],
            ["https://acme.wd1.myworkdayjobs.com/Ext/job/Austin-TX/RF-Intern_JR123-1", "https://acme.wd1.myworkdayjobs.com/en-US/Campus/job/Austin/RF-Intern_JR123/apply"]]
    for links in same:
        assert len({P.posting_id(u) for u in links}) == 1 and P.posting_id(links[0])
    assert P.posting_id("https://acme.com/careers?gh_jid=55") != P.posting_id("https://acme.com/careers?gh_jid=56")
    assert P.posting_id("https://acme.wd1.myworkdayjobs.com/x/job/A/B_R-12345") != P.posting_id("https://acme.wd1.myworkdayjobs.com/x/job/A/B_R-12346")
    assert P.posting_id("pasted:abc") == "" and P.posting_id("http://[bad") == ""
    assert P.clean_link(f"https://jobs.lever.co/acme/{LEVER_ID}/apply?x=1") == f"https://jobs.lever.co/acme/{LEVER_ID}"
    assert "gh_jid=55" in P.clean_link("https://acme.com/careers?gh_jid=55&utm_source=a")


def test_keywords_match_whole_words():
    words = "intern, internship, co-op, new grad"
    assert all(P.matches(t, words) for t in ("RF Intern", "Interns 2027", "Internships", "Hardware Co-op", "Coop Student", "New Grad Engineer", "New Graduate Engineer, RF", "New Graduates"))
    assert not any(P.matches(t, words) for t in ("Internal Tools Engineer", "International Tax", "Cooperative Lead"))
    assert P.matches("Anything", "")


@pytest.mark.asyncio
async def test_cooldown_companies_are_scanned_and_tagged_and_do_not_apply_ones_are_not(store, web):
    track(store, "Acme", "https://boards.greenhouse.io/acme/jobs/1", status="applied", submitted_at=NOW.date().isoformat())
    no = track(store, "Nope", "https://boards.greenhouse.io/nope/jobs/1")
    store.save_company({**no, "do_not_apply": True})
    web.pages[BOARD] = {"jobs": [gh(1), gh(2)]}
    web.pages[BOARD.replace("acme", "nope")] = {"jobs": [gh(9, board="nope")]}
    r = await discover.find_new(store)
    assert (r["checked"], r["new"]) == (1, 1) and store.get("discover_last")["skipped"] == 1
    job, = discover.fresh_jobs(store)
    assert job["company"] == "Acme" and job["applied_recently"] == NOW.date().isoformat() and job["relevant"]


@pytest.mark.asyncio
async def test_a_scan_corrects_old_dates_and_drops_what_the_old_keyword_rule_let_in(store, web):
    c = track(store, "Acme", "https://boards.greenhouse.io/acme/jobs/1")
    base = {"company": "Acme", "company_id": c["id"], "location": "", "posted_at": ago(hours=1), "found_at": ago(days=40), "repost_of": ""}
    link = "https://boards.greenhouse.io/acme/jobs/"
    store.set("discovered", {link + n: {**base, "url": link + n, "title": t} for n, t in (("2", "Firmware Intern"), ("3", "International Tax"), ("4", "RF Intern"))})
    assert {j["posted_at"] for j in discover.fresh_jobs(store)} == {""}  # an update date is not a posting date
    web.pages[BOARD] = {"jobs": [gh(2, first_published=ago(days=90)), gh(3, "International Tax")]}
    assert (await discover.find_new(store))["new"] == 0
    found = store.get("discovered")
    assert set(found) == {link + "2", link + "4"} and found[link + "2"]["posted_at"] == ago(days=90) and found[link + "2"]["found_at"] == base["found_at"]
    assert [j["url"] for j in discover.fresh_jobs(store)] == [link + "2"]  # 4 left the board, so it is no longer shown
    web.pages[BOARD] = 500
    r = await discover.find_new(store)
    assert r["errors"] == ["Acme: HTTP 500"] and not store.get("discovered")[link + "2"]["closed"]  # a failed read closes nothing


@pytest.mark.asyncio
async def test_two_records_for_one_employer_share_a_board(store, web):
    a = track(store, "Acme", "https://boards.greenhouse.io/acme/jobs/1")
    b = store.save_company({**a, "id": "second", "keys": []})
    job, _ = store.add_job("https://boards.greenhouse.io/acme/jobs/9")
    store.update(job["id"], {"company": "Acme", "company_id": b["id"], "status": "applied", "submitted_at": NOW.date().isoformat()}, invalidate=False)
    link = "https://boards.greenhouse.io/acme/jobs/3"
    store.set("discovered", {link: {"url": link, "title": "International Tax", "company": "Acme", "company_id": b["id"], "location": "", "posted_at": ago(), "found_at": ago()}})
    web.pages[BOARD] = {"jobs": [gh(1), gh(2), gh(3, "International Tax")]}
    r = await discover.find_new(store)
    assert (r["checked"], r["new"], r["errors"]) == (1, 1, [])
    job, = discover.fresh_jobs(store)
    assert job["id"] == "greenhouse:2" and job["applied_recently"]  # applied under the other record
    store.save_company({**b, "do_not_apply": True})
    assert discover.fresh_jobs(store) == []


@pytest.mark.asyncio
async def test_company_hosted_greenhouse_links_stay_separate_jobs(store, web):
    track(store, "Acme", "https://boards.greenhouse.io/acme/jobs/1")
    web.pages[BOARD] = {"jobs": [gh(n, absolute_url=f"https://acme.com/careers?gh_jid={n}") for n in (1, 2, 3)]}
    assert (await discover.find_new(store))["new"] == 2  # 1 is already in the list under its greenhouse.io link


def test_fresh_list_is_newest_day_first_then_priority_field_and_unknown_last(store):
    noon = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=2)
    rows = [("a", "Software Engineer Intern", noon + timedelta(hours=3)), ("b", "Firmware Intern", noon), ("c", "RF Intern", noon - timedelta(days=1)), ("d", "FPGA Intern", None)]
    store.set("discovered", {f"https://x.example/{k}": {"url": f"https://x.example/{k}", "title": t, "company": "X", "company_id": "", "location": "Austin, TX",
                             "found_at": ago(), **P.posted(at.isoformat() if at else None, "lever")} for k, t, at in rows})
    jobs = discover.fresh_jobs(store)
    assert [j["url"][-1] for j in jobs] == ["b", "a", "c", "d"] and jobs[3]["hours"] is None and jobs[3]["day"] == ""


# ---- (b) relevance and Simplify ----
@pytest.mark.parametrize("title,category,field,rank", [
    ("Embedded Software Engineer Intern", "", "Embedded", 1), ("Avionics Software Intern", "", "Avionics", 1), ("RF Test Intern", "", "RF", 1),
    ("FPGA Intern", "", "Hardware", 1), ("Electromechanical Design Intern", "", "Electrical", 1), ("Robotics Intern", "", "Robotics", 2),
    ("Software Engineer Intern - Trust and Safety", "", "Software", 3), ("Technology Intern", "Software", "Software", 3),
    ("Product Manager Intern - Hardware", "Hardware", "", 0), ("Mechanical Engineer Intern", "Hardware", "", 0), ("Performance Marketing Intern", "", "", 0)])
def test_field_and_rank(title, category, field, rank):
    assert P.field_of(title, category) == (field, rank)


def test_country_degree_and_term_rules():
    assert all(P.in_us(x) is True for x in ("Austin, TX", "Remote in USA", "Vancouver, WA", "Dublin, OH", "Albuquerque, New Mexico", ["London, UK", "NYC"], "US-TX-Austin"))
    assert all(P.in_us(x) is False for x in ("Toronto, ON, Canada", "London", "Mexico City, Mexico", "Bangalore, IN", ["Oxford, UK"]))
    assert all(P.in_us(x) is None for x in ("", [], "Remote"))
    assert P.degree_of("RF Intern - PhD") == "graduate" and P.degree_of("Intern (BS/MS)") == "bachelor" and P.degree_of("Intern") == ""
    assert P.degree_of("Intern", ["Master's"]) == "graduate" and P.degree_of("Intern", ["Bachelor's", "PhD"]) == "bachelor"
    assert P.degree_of("Intern", text="Currently pursuing a Master's or PhD in EE") == "graduate"
    assert P.degree_of("Intern", text="Pursuing a PhD, or a Bachelor's degree with experience") == "bachelor"
    assert all(P.right_term(t) for t in ("RF Intern", "Summer 2027 Intern", "2027 Intern", "Fall 2026 / Summer 2027 Co-op", "Java Spring Developer Intern 2027"))
    assert not any(P.right_term(t) for t in ("Fall 2026 Intern", "Spring 2027 Co-op", "Summer 2026 Intern", "2027 Winter Intern"))


@pytest.mark.parametrize("text,expected", [
    ("Must be a U.S. citizen.", ["citizenship"]), ("U.S. Citizenship required", ["citizenship"]), ("Requirements\nU.S. citizenship\nPython", ["citizenship"]),
    ("Applicant must be a (i) U.S. citizen or national, (ii) U.S. lawful permanent resident (green card holder), (iii) refugee", ["us_person"]),
    ("Must be a U.S. Person due to export rules.", ["us_person"]),
    ("Ability to obtain and maintain a Secret clearance.", ["clearance"]), ("Active TS/SCI required", ["clearance"]), ("Active Full Scope Poly Level clearance.", ["clearance"]),
    ("U.S. clearance eligibility may be required depending on program.", ["clearance_possible"]),
    ("Security clearance is a plus.", []), ("We hire without regard to race, religion or citizenship status.", []), ("Check mechanical clearances on the PCB.", []),
    ("U.S. citizenship is not required.", []), ("", [])])
def test_citizenship_and_clearance_rules(text, expected):
    assert P.work_status(text) == expected


@pytest.mark.asyncio
async def test_simplify_is_filtered_deduplicated_and_keeps_its_dates(store, web):
    track(store, "Acme", "https://boards.greenhouse.io/acme/jobs/1")
    web.pages[BOARD] = {"jobs": [gh(1), gh(2, first_published=ago(days=30)), gh(4, first_published=None), gh(5, "Hardware Intern")]}
    web.pages[discover.SIMPLIFY] = [
        simplify("https://job-boards.greenhouse.io/acme/jobs/1", company="Acme"),  # already in your list
        simplify("https://job-boards.greenhouse.io/acme/jobs/2", company="Acme"),  # on the tracked board: its date wins
        simplify("https://job-boards.greenhouse.io/acme/jobs/4", company="Acme"),  # the board has no date: Simplify's is used
        simplify("https://acme.example/careers/hw", "Hardware Intern", "Acme Inc."),  # the same role on the company's own site
        simplify("https://beta.example/a"), simplify("https://beta.example/a?utm_source=Simplify", date_posted=int((NOW - timedelta(days=3)).timestamp())),
        simplify("https://beta.example/nodate", date_posted=None),
        simplify("https://beta.example/b", active=False), simplify("https://beta.example/c", is_visible=False), simplify("https://beta.example/d", terms=["Fall 2026"]),
        simplify("https://beta.example/e", locations=["Toronto, ON, Canada"]), simplify("https://beta.example/f", degrees=["PhD"]),
        simplify("https://beta.example/g", "Tax Intern", category="Product"), simplify("https://beta.example/h", sponsorship="U.S. Citizenship is Required", degrees=[])]
    r = await discover.scan_all(store)
    assert r["simplify_ok"] and r["errors"] == []
    jobs = {j["url"]: j for j in discover.fresh_jobs(store)}
    link = "https://boards.greenhouse.io/acme/jobs/"
    assert set(jobs) == {link + "2", link + "4", link + "5", "https://beta.example/a", "https://beta.example/nodate", "https://beta.example/h"}
    assert (jobs[link + "2"]["date_source"], jobs[link + "2"]["posted_at"]) == ("greenhouse", ago(days=30))
    assert jobs[link + "4"]["date_source"] == "simplify" and jobs["https://beta.example/nodate"]["posted_at"] == ""
    assert 71 < jobs["https://beta.example/a"]["hours"] < 73  # listed twice: the first day counts
    assert jobs["https://beta.example/h"]["requires"] == ["citizenship"] and jobs["https://beta.example/h"]["degree"] == ""
    assert (await discover.scan_all(store))["simplify_new"] == 0
    # One more filter turns up later: the company is marked do-not-apply.
    store.save_company({**store.companies()[0], "do_not_apply": True})
    assert all(j["company"] != "Acme" for j in discover.fresh_jobs(store))


@pytest.mark.asyncio
async def test_recent_postings_are_read_for_the_company_date_and_work_status(store, web):
    web.pages[discover.SIMPLIFY] = [simplify("https://boards.greenhouse.io/beta/jobs/7"), simplify("https://beta.example/x"),
                                    simplify(f"https://jobs.ashbyhq.com/gamma/{ASHBY_ID}/application", company="Gamma")]
    web.pages["https://boards-api.greenhouse.io/v1/boards/beta/jobs/7"] = {"first_published": ago(days=20), "content": "&lt;p&gt;Pursuing a Bachelor&#39;s.&lt;/p&gt;&lt;p&gt;Must be a U.S. citizen.&lt;/p&gt;"}
    web.pages["https://api.ashbyhq.com/posting-api/job-board/gamma"] = {"jobs": [{"jobUrl": f"https://jobs.ashbyhq.com/gamma/{ASHBY_ID}", "title": "Embedded Intern",
                                                                                 "publishedAt": ago(hours=5), "descriptionPlain": "Must be a U.S. Person."}]}
    await discover.scan_all(store)
    jobs = {j["id"]: j for j in discover.fresh_jobs(store)}
    a, b, c = jobs["greenhouse:7"], jobs["url:beta.example/x"], jobs["ashby:" + ASHBY_ID]
    assert a["date_source"] == "greenhouse" and a["hours"] > 400 and a["requires"] == ["citizenship"] and a["checked"]
    assert b["date_source"] == "simplify" and not b["checked"]
    assert c["date_source"] == "ashby" and c["requires"] == ["us_person"] and c["relevant"]
    web.pages["https://boards-api.greenhouse.io/v1/boards/beta/jobs/7"] = 500
    await discover.scan_all(store)
    assert store.get("simplify_jobs")["greenhouse:7"]["date_source"] == "greenhouse"  # kept from the first read
    assert "Must be" not in json.dumps(store.get("simplify_jobs"))  # the text itself is not stored


@pytest.mark.asyncio
async def test_a_broken_simplify_list_keeps_what_was_there(store, web):
    web.pages[discover.SIMPLIFY] = [simplify("https://beta.example/a")]
    await discover.scan_all(store)
    for broken in (500, [], {"message": "moved"}):
        web.pages[discover.SIMPLIFY] = broken
        r = await discover.scan_all(store)
        assert not r["simplify_ok"] and r["errors"][0].startswith("Simplify: ") and len(discover.fresh_jobs(store)) == 1


def test_routes_list_dismiss_and_add(tmp_path, web, monkeypatch):
    from jobapplier import app as app_module
    monkeypatch.setattr(app_module.logos, "ensure_logo", AsyncMock())
    web.pages[discover.SIMPLIFY] = [simplify("https://beta.example/a"), simplify("https://beta.example/b"), simplify("https://beta.example/c")]
    with TestClient(create_app(tmp_path)) as client:
        h = {"x-workspace-token": client.get("/api/bootstrap").json()["token"]}
        r = client.post("/api/discover", headers=h).json()
        assert {"checked", "new", "errors"} <= set(r) and r["simplify_new"] == 3
        client.post("/api/discover/dismiss", headers=h, json={"url": "https://beta.example/a"})
        client.post("/api/jobs", headers=h, json={"urls": ["https://beta.example/b"], "mode": "advisor"})
        assert [j["url"] for j in client.get("/api/fresh", headers=h).json()["jobs"]] == ["https://beta.example/c"]
        client.post("/api/discover", headers=h)
        assert [j["url"] for j in client.get("/api/fresh", headers=h).json()["jobs"]] == ["https://beta.example/c"]  # neither comes back
        state = client.get("/api/state", headers=h).json()
        assert state["discovered"] == {}  # the classic panel stays about tracked companies
        assert client.get("/api/fresh").status_code in {200, 401}


# ---- the free screen, the AI check and the email alerts ----
PROFILE = """## Identity
- Graduation: May 2028

## Skills
Python, SDR, PCB design, embedded C, SPI, oscilloscopes
"""
LONG = " We build things and you will learn a lot from the team." * 12


@pytest.fixture
def ai(store, monkeypatch):
    """A made-up AI: `scores` maps a word in the title to strong or missing; every call is counted."""
    store.profile_path.parent.mkdir(parents=True, exist_ok=True)
    store.profile_path.write_text(PROFILE)
    log = SimpleNamespace(calls=[], pages={}, opened=[], weak=set(), broken=False, asked=set())

    class Fake:
        def __init__(self, store, jid=None, on_activity=None, max_calls=None, only=None):
            log.asked.add(only)

        async def json(self, task, data, stable=None, **kw):
            title = (data.get("posting") or (stable or {}).get("posting"))["title"]
            log.calls.append(title)
            if log.broken:
                raise ValueError("Usage limit reached.")
            if "checklist" not in data:
                return {"requirements": [{"text": "Embedded C", "importance": "critical", "tier": "stated", "quote": "required"}]}
            match = "missing" if title in log.weak else "strong"
            return {"verdicts": [{"id": "r1", "match": match, "evidence": "embedded C"}], "summary": "You have the embedded work."}

    async def page(url):
        log.opened.append(url)
        text = log.pages.get(url, "Embedded Software Intern RF. SDR, SPI and PCB design." + LONG)
        if isinstance(text, Exception):
            raise text
        return {"text": text}
    monkeypatch.setattr(firstpass, "Model", Fake)
    monkeypatch.setattr(firstpass, "fetch_text", page)
    return log


@pytest.fixture
def mail(monkeypatch):
    """The tracker sheet's script. `replies` are given in order, then it accepts everything."""
    box = SimpleNamespace(sent=[], replies=[], connected=True)

    async def request(self, method, body=None, link=None):
        box.sent.append(body)
        reply = box.replies.pop(0) if box.replies else {"sent": True}
        if isinstance(reply, Exception):
            raise reply
        return reply
    monkeypatch.setattr(alerts.Tracker, "connected", lambda self: box.connected)
    monkeypatch.setattr(alerts.Tracker, "request", request)
    return box


def test_the_screen_counts_only_your_skills_and_ranks_blockers_low():
    who = Screen(PROFILE)
    rate = lambda title, text, rank=1, **more: who.rate({"title": title, **who.read(title, text), **more}, rank)  # noqa: E731
    top = rate("Embedded Intern", "SDR, SPI and Java")
    assert top["level"] == "high" and "SDR" in top["skills"] and "Java" not in top["skills"]
    assert rate("Software Intern", "Excel and teamwork", 3)["level"] == "low" and rate("Software Intern", "Python", 3)["level"] == "low"
    assert rate("Embedded Intern", "SDR", requires=["citizenship"])["level"] == "low"
    assert rate("Embedded Intern", "SDR. Graduating between December 2026 and August 2027.")["level"] == "low"
    title = who.rate({"title": "Embedded SDR Intern"}, 1)
    assert title["title_only"] and title["level"] == "medium"
    assert Screen(PROFILE).version == who.version != Screen(PROFILE + "\nFPGA, Verilog").version


@pytest.mark.parametrize("text,conflict", [
    ("Expected graduation between December 2027 and June 2028", False), ("Must be graduating between December 2026 and August 2027", True),
    ("Graduation date of Fall 2027 or later", False), ("Graduating by Spring 2027", True), ("Graduating no later than December 2028", False),
    ("Class of 2027", True), ("Expected to graduate in 2029 or later", True), ("Not graduating before December 2027", False),
    ("Are you graduating before September 2027?", False), ("A great program for rising graduates in 2027", False), ("Founded in 2021", False)])
def test_graduation_dates(text, conflict):
    assert bool(graduation_conflict(text, (2028, 5))) is conflict and graduation_conflict(text, None) == ""


@pytest.mark.asyncio
async def test_a_changed_profile_reads_postings_again(store, web, ai):
    web.pages[discover.SIMPLIFY] = [simplify("https://boards.greenhouse.io/beta/jobs/7")]
    web.pages["https://boards-api.greenhouse.io/v1/boards/beta/jobs/7"] = {"first_published": ago(days=40), "content": "SDR and Verilog"}
    await discover.scan_all(store)
    assert store.get("simplify_jobs")["greenhouse:7"]["skills"] == ["SDR", "embedded systems"]
    store.profile_path.write_text(PROFILE + "\nFPGA design in Verilog\n")
    await discover.scan_all(store)
    assert "FPGA" in store.get("simplify_jobs")["greenhouse:7"]["skills"]


@pytest.mark.asyncio
async def test_the_ai_checks_no_more_than_the_daily_limit(store, web, ai):
    store.set("settings", {"daily_scores": 2})
    web.pages[discover.SIMPLIFY] = [simplify(f"https://beta.example/{i}", f"Embedded Intern {i}") for i in range(6)]
    await discover.scan_all(store)
    assert (await firstpass.score_best(store))["scored"] == 2 and len(ai.calls) == 4 and ai.asked == {store.settings()["provider"]}
    assert (await firstpass.score_best(store))["scored"] == 0 and len(ai.calls) == 4  # today's are used up
    assert sum(j["worth"] for j in discover.fresh_jobs(store)) == 2 and store.jobs() == []  # nothing is added to your list
    store.modify("first_pass", {}, lambda s: {**s, "day": {"date": "2020-01-01", "used": 2}})
    assert (await firstpass.score_best(store))["scored"] == 2  # a new day, and other jobs
    assert len(set(ai.calls)) == 4
    store.set("settings", {"daily_scores": 0})
    assert (await firstpass.score_best(store))["scored"] == 0 and len(ai.calls) == 8


@pytest.mark.asyncio
async def test_recent_and_strong_postings_are_checked_first(store, web, ai):
    at = lambda h: int((NOW - timedelta(hours=h)).timestamp())  # noqa: E731
    web.pages[discover.SIMPLIFY] = [simplify("https://beta.example/vague", "Intern, Multiple Teams", date_posted=at(1), category="Software"), simplify("https://beta.example/week", "SDR Intern", date_posted=at(90)),
                                    simplify("https://beta.example/new", "Embedded Intern", date_posted=at(20)), simplify("https://beta.example/old", date_posted=at(200))]
    await discover.scan_all(store)
    assert [j["url"].rsplit("/", 1)[1] for j in firstpass.candidates(store)] == ["new", "week", "vague"]


@pytest.mark.asyncio
async def test_a_posting_its_own_text_rules_out_costs_nothing(store, web, ai):
    web.pages[discover.SIMPLIFY] = [simplify(f"https://beta.example/{x}") for x in ("citizen", "grad", "gone", "closed", "thin", "good")]
    base = "Embedded Software Intern. SDR and SPI." + LONG
    ai.pages.update({"https://beta.example/citizen": base + " You must be a U.S. citizen.", "https://beta.example/grad": base + " Graduating by May 2027.",
                     "https://beta.example/gone": firstpass.PostingGone("gone"), "https://beta.example/closed": "This job is no longer available. " + base,
                     "https://beta.example/thin": "Enable JavaScript"})
    await discover.scan_all(store)
    r = await firstpass.score_best(store)
    assert r == {"scored": 1, "used": 1, "error": ""} and len(ai.calls) == 2
    jobs = {j["url"].rsplit("/", 1)[1]: j for j in discover.fresh_jobs(store)}
    assert jobs["good"]["fit"]["score"] == 5.0 and jobs["citizen"]["level"] == jobs["grad"]["level"] == "low" and "gone" not in jobs and "closed" not in jobs
    assert "We build things" not in json.dumps([store.get("simplify_jobs"), store.get("first_pass")])


@pytest.mark.asyncio
async def test_an_ai_that_is_out_of_credits_stops_early_and_says_so(store, web, ai):
    ai.broken = True
    web.pages[discover.SIMPLIFY] = [simplify(f"https://beta.example/{i}", f"Embedded Intern {i}") for i in range(6)]
    await discover.scan_all(store)
    r = await firstpass.score_best(store)
    assert r["scored"] == 0 and "Usage limit" in r["error"] and len(ai.calls) == 2 and firstpass.status(store)["error"]


def test_adding_a_checked_job_reuses_its_answer(store):
    reuse = {"fit_checklist": {"of": "x", "items": [1]}, "fit_answers": {"codex": {"key": "k"}}}
    firstpass.remember(store, "url:beta.example/a", {"score": 4.5, "decision": "apply", "reuse": reuse})
    job, _ = store.add_job("https://beta.example/a")
    firstpass.carry_over(store, job)
    assert store.job(job["id"])["fit_answers"] == reuse["fit_answers"]


def ready(store):
    store.set("settings", {"alert_machine": scan.machine_id(store)})


@pytest.mark.asyncio
async def test_alerts_skip_the_backlog_then_go_out_once(store, web, ai, mail):
    ready(store)
    feed = web.pages[discover.SIMPLIFY] = [simplify("https://beta.example/old")]
    assert (await scan.run(store))["alerts"]["sent"] == 0 and mail.sent == []  # the first run only takes note
    ai.weak.add("Weak Embedded Intern")
    feed += [simplify("https://beta.example/new", "Embedded\nRF Intern"), simplify("https://beta.example/late", date_posted=int((NOW - timedelta(hours=60)).timestamp())),
             simplify("https://beta.example/undated", date_posted=None), simplify("https://beta.example/citizens", sponsorship="U.S. Citizenship is Required"),
             simplify("https://beta.example/weak", "Weak Embedded Intern")]
    assert (await scan.run(store))["alerts"]["sent"] == 1
    message, = mail.sent
    day = (NOW - timedelta(hours=2)).astimezone()
    assert message["body"] == f"Embedded RF Intern\nBeta Labs\nAustin, TX\nPosted {day:%b} {day.day}, {day.year}\nhttps://beta.example/new"
    assert set(message) == {"action", "subject", "body", "key"} and message["subject"] == "1 new internship worth applying to"
    assert (await scan.run(store))["alerts"]["sent"] == 0 and len(mail.sent) == 1


@pytest.mark.asyncio
async def test_without_ai_checks_high_fits_are_sent_and_never_your_connections(store, web, ai, mail):
    store.set("settings", {"alert_machine": scan.machine_id(store), "daily_scores": 0})
    alerts.mark(store, [], started=ago())
    store.set("connections", {"rows": [{"name": "Zed Quux", "company": "Acme", "position": "Engineer"}]})
    track(store, "Acme", "https://jobs.lever.co/acme/" + LEVER_ID)
    other = LEVER_ID.replace("0", "1")
    web.pages["https://api.lever.co/v0/postings/acme"] = [{"hostedUrl": f"https://jobs.lever.co/acme/{other}", "text": "Embedded Intern", "createdAt": int((NOW - timedelta(hours=3)).timestamp() * 1000),
                                                          "categories": {"location": "Austin, TX"}, "descriptionPlain": "SDR and SPI"}]
    web.pages[discover.SIMPLIFY] = [simplify("https://beta.example/title-only")]
    assert (await scan.run(store))["alerts"]["sent"] == 1 and ai.calls == []
    assert other in mail.sent[0]["body"] and "title-only" not in mail.sent[0]["body"] and "Zed" not in json.dumps(mail.sent)


@pytest.mark.asyncio
async def test_only_the_chosen_mac_alerts(store, web, ai, mail):
    alerts.mark(store, [], started=ago())
    web.pages[discover.SIMPLIFY] = [simplify("https://beta.example/a")]
    assert "off" in (await scan.run(store))["alerts"]["note"]
    store.set("settings", {"alert_machine": "the-other-mac"})
    assert "another Mac" in (await scan.run(store))["alerts"]["note"] and mail.sent == []


@pytest.mark.asyncio
async def test_a_failed_email_is_sent_again_unchanged(store, web, ai, mail):
    ready(store)
    alerts.mark(store, [], started=ago())
    web.pages[discover.SIMPLIFY] = [simplify("https://beta.example/a")]
    mail.replies = [ValueError("The connection dropped."), {"updated": 0, "appended": 0}]
    assert "dropped" in (await scan.run(store))["alert_error"]
    old = await scan.run(store, scheduled=True)  # today's scan is done, but the email still has to go out
    assert "older version" in old["alert_error"] and "new" not in old
    again = await scan.run(store, scheduled=True)
    assert again["alerts"]["sent"] == 1 and not again["alert_error"] and mail.sent[0] == mail.sent[1] == mail.sent[2]
    assert await scan.run(store, scheduled=True) is None


def test_alert_and_limit_settings(tmp_path, web, mail):
    with TestClient(create_app(tmp_path)) as client:
        h = {"x-workspace-token": client.get("/api/bootstrap").json()["token"]}
        mail.connected = False
        assert client.put("/api/daily-scan", headers=h, json={"alerts": True}).status_code == 400
        mail.connected = True
        assert client.put("/api/daily-scan", headers=h, json={"alerts": True}).json()["alerts_here"]
        assert client.post("/api/alerts/test", headers=h).json() == {"sent": True} and len(mail.sent) == 1
        assert not client.put("/api/daily-scan", headers=h, json={"alerts": False}).json()["alerts_here"]
        assert client.put("/api/daily-scan", headers=h, json={"alerts": 1}).status_code == 400
        for bad in ({"scan_hour": 24}, {"daily_scores": 26}, {"daily_scores": -1}):
            assert client.put("/api/settings", headers=h, json=bad).status_code == 400
        assert client.put("/api/settings", headers=h, json={"daily_scores": 3}).status_code == 200
        assert client.get("/api/fresh", headers=h).json()["ai"] == {"used": 0, "limit": 3, "error": "", "running": False}


# ---- (d) the daily scan ----
def test_the_scan_is_due_once_a_day_and_catches_up():
    at = datetime(2026, 12, 23, 9, 5).astimezone()
    done = lambda **kw: (at - timedelta(**kw)).astimezone(timezone.utc).isoformat()  # noqa: E731
    assert scan.is_due(None, 8, at) and scan.is_due(done(hours=20), 8, at) and scan.is_due(done(days=4), 8, at)
    assert not scan.is_due(done(minutes=30), 8, at) and not scan.is_due(done(hours=20), 10, at)  # not yet 10: yesterday's still counts


@pytest.mark.asyncio
async def test_a_scheduled_run_waits_for_its_turn_and_retries_after_being_offline(store, web):
    web.pages[discover.SIMPLIFY] = 503
    assert not (await scan.run(store, scheduled=True))["simplify_ok"]
    web.pages[discover.SIMPLIFY] = [simplify("https://beta.example/a")]
    assert (await scan.run(store, scheduled=True))["simplify_new"] == 1
    assert await scan.run(store, scheduled=True) is None


def test_two_scans_cannot_run_at_once(store):
    with discover.one_scan(store), pytest.raises(ValueError, match="already running"):
        with discover.one_scan(store):
            pass
    with discover.one_scan(store):
        pass


def test_launch_agent_is_written_loaded_and_removed(store, tmp_path, monkeypatch):
    calls, code = [], [0]
    monkeypatch.setattr(scan, "AGENTS", tmp_path / "LaunchAgents")
    monkeypatch.setattr(scan, "launchctl", lambda *a: calls.append(a) or SimpleNamespace(returncode=code[0] if a[0] == "bootstrap" else 0, stderr="no", stdout=""))
    scan.turn_on(store)
    p = plistlib.loads((tmp_path / "LaunchAgents" / f"{scan.LABEL}.plist").read_bytes())
    assert p["RunAtLoad"] and p["StartCalendarInterval"] == {"Minute": 5} and p["ProgramArguments"][1:] == ["-m", "jobapplier.scan", "run", "--scheduled"]
    assert p["EnvironmentVariables"]["JOBAPPLIER_DATA"] == str(store.root) and "/opt/homebrew/bin" in p["EnvironmentVariables"]["PATH"] 
    assert [c[0] for c in calls] == ["bootout", "bootstrap"] and scan.installed()
    scan.turn_off()
    assert not scan.installed()
    code[0] = 5
    with pytest.raises(ValueError, match="did not accept"):
        scan.turn_on(store)
    assert not scan.installed()


def test_scan_results_stay_on_this_mac(store):
    from jobapplier.sync import Sync
    for key in ("simplify_jobs", "scan_state", "alerts", "first_pass"):
        store.set(key, {"x": 1})
    assert not {"simplify_jobs", "scan_state", "alerts", "first_pass"} & set(Sync(store, lambda: None).snapshot()["kv"])
