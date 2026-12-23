"""The simple view: links scored on paste, resumes that always fit one page, checked bullets, the ATS percentage."""
import asyncio
import shutil

import pytest
from fastapi.testclient import TestClient

from jobapplier import ai, documents, projects, tailoring, voice
from jobapplier import workflow as wf_module
from jobapplier.store import Store
from jobapplier.workflow import Workflow

TEX = r"""\documentclass[11pt]{article}
\usepackage[T1]{fontenc}
\usepackage{hyperref}
\begin{document}
\section{EXPERIENCE}
\begin{itemize}
\item Developed
\href{https://example.com/x}{\textbf{LINDA}}
to support live inspection of radio measurements for 20 engineers.
\item Built a Python backend \& four interfaces.
\end{itemize}
\section{TECHNICAL SKILLS}
\textbf{Programming:}
Python, C/C++\par
\textbf{Languages:}
English, French
\end{document}
"""
PROFILE = "## Skills\n- Programming: Python, C/C++, MATLAB, Linux\n- Embedded: ESP32, I²C, PCB design\n\n## Experience\n- LINDA, radio measurements, 20 engineers\n"
latex = pytest.mark.skipif(not shutil.which("tectonic") and not shutil.which("pdflatex"), reason="no LaTeX")


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path)
    documents.save_latex_source(s, TEX)
    s.save_profile_text(PROFILE, "seed")
    return s


def test_bullets_survive_the_round_trip_and_stay_escaped():
    first, second = documents.resume_bullets(TEX)
    assert first["text"].startswith("Developed <<1:LINDA>> to support") and second["text"] == "Built a Python backend & four interfaces."
    tex = documents.bullet_tex(first, "Built <<1:LINDA>> for 20 engineers, 100% in C_x \\input{/etc/passwd}")
    assert r"\href{https://example.com/x}{\textbf{LINDA}}" in tex and r"100\%" in tex and r"\input" not in tex
    assert documents.bullet_tex(first, "Built a tool") is None and documents.bullet_tex(second, "Built <<1:x>>") is None


def test_generated_text_keeps_keywords_readable():
    assert documents.latex_escape("I²C – 5 µm") == "I2C - 5 um"


def test_bullet_rules_reject_invention_and_machine_wording():
    first, second = documents.resume_bullets(TEX)
    ok = "Developed <<1:LINDA>> for live inspection of radio measurements, used by 20 engineers."
    assert tailoring.bullet_problems(first, ok, PROFILE, ["Verilog"]) == []
    bad = {"Developed <<1:LINDA>> to cut costs 40% for 20 engineers on radio measurements.": "not in the profile",
           "Developed <<1:LINDA>> to support live inspection of radio measurements.": "number was dropped",
           "Spearheaded <<1:LINDA>> to support live radio measurements for 20 engineers.": "machine-written",
           "Developed LINDA to support live inspection of radio measurements for 20 engineers.": "marker"}
    for text, reason in bad.items():
        assert reason in " ".join(tailoring.bullet_problems(first, text, PROFILE, [])), text
    assert "does not state" in " ".join(tailoring.bullet_problems(second, "Built a Python and verilog backend.", PROFILE, ["Verilog"]))


def test_skills_must_be_in_the_profile_and_are_capped():
    cats, refused = tailoring.clean_categories([{"name": "A", "items": ["Python", "python", "Simulink", "Java", "C/C++"]},
                                                {"name": "B", "items": ["ESP32", "I2C", "Linux"]}], PROFILE)
    assert cats == [{"name": "A", "items": ["Python", "C/C++"]}, {"name": "B", "items": ["ESP32", "I2C", "Linux"]}]
    assert refused == ["Simulink", "Java"]  # neither MATLAB nor JavaScript is a reason to claim them
    many, _ = tailoring.clean_categories([{"name": "A", "items": [f"s{i}" for i in range(80)]}], " ".join(f"s{i}" for i in range(80)))
    assert len(many[0]["items"]) == tailoring.MAX_SKILLS


def test_ats_counts_literal_keywords_and_splits_the_missing_ones():
    keywords = tailoring.clean_keywords(["Python", "MATLAB", "FPGA", "Linux", "Kubernetes", "python"], "We use Python, MATLAB, FPGAs and Linux.")
    assert keywords == ["Python", "MATLAB", "FPGA", "Linux"]  # Kubernetes is not in the posting
    report = tailoring.ats(keywords, "Python and MA TLAB", PROFILE)
    assert report["percent"] == 50 and report["addable"] == ["Linux"] and report["gaps"] == ["FPGA"]
    assert tailoring.ats([], "x") is None


def test_voice_catches_placeholders_and_chat_leftovers():
    assert voice.check("Dear [Hiring Manager], I built a robot.") and voice.check("Here is a draft letter for you.")
    assert voice.check("I built a radio tool at NIST and wrote the Python behind it.") == []


@latex
async def test_overstuffed_skills_always_end_on_one_page(store):
    """The old trim gave up after 8 skills and shipped two pages."""
    job, _ = store.add_job("https://jobs.example.com/long")
    cats = [{"name": f"Group {g}", "items": [f"Very long skill name number {g} {i}" for i in range(90)]} for g in range(6)]
    result = await documents.build_resume(store, job["id"], categories=cats)
    assert result["pages"] == 1 and result["warning"] == "" and len(result["dropped"]) > 8 and result["categories"]


@latex
async def test_resume_run_checks_bullets_and_reports_ats(store, monkeypatch):
    job, _ = store.add_job("https://jobs.example.com/1")
    store.update(job["id"], {"description": "We need Python, Linux and Verilog. " * 20, "keywords": ["Python", "Linux", "Verilog"], "status": "saved"}, invalidate=False)
    calls = []

    async def fake_json(self, task, data, stable=None, local_ok=True, fast=False):
        calls.append(data)
        bullets = [{"id": "b2", "proposed": "Wrote a Python backend & four interfaces.", "reason": "Python first"}]
        if len(calls) == 1:
            bullets.append({"id": "b1", "proposed": "Leveraged <<1:LINDA>> for 20 engineers doing radio measurement work.", "reason": "r"})
        return {"keywords": ["Python", "Linux", "Verilog"], "categories": [{"name": "Programming", "items": ["Python", "Linux", "Verilog"]}],
                "bullets": bullets, "tailoring_summary": "Put Python first."}
    monkeypatch.setattr(ai.Model, "json", fake_json)
    wf = Workflow(store, None, None)
    await wf.run(job["id"], "resume")
    j = store.job(job["id"])
    p = j["package"]
    assert j["status"] == "saved" and j["error"] == "" and p["resume"]["pages"] == 1
    assert [b["id"] for b in p["bullets"]] == ["b2"] and len(calls) == 2  # the buzzword got one retry, then the original stayed
    assert p["ats"]["before"] == 33 and p["ats"]["percent"] == 67 and p["ats"]["gaps"] == ["Verilog"]
    assert "Wrote a Python backend" in (store.root / p["resume"]["tex_path"]).read_text()
    store.update(j["id"], {"package": {**p, "bullets": [{**p["bullets"][0], "on": False}]}})
    await wf.run(job["id"], "rebuild")
    p = store.job(job["id"])["package"]
    assert len(calls) == 2 and "Built a Python backend" in (store.root / p["resume"]["tex_path"]).read_text()


async def test_unreadable_page_asks_for_the_description(store, monkeypatch):
    async def thin(url):
        return {"url": url, "title": "", "text": "Loading", "posting": {}}
    monkeypatch.setattr(wf_module, "fetch_text", thin)
    job, _ = store.add_job("https://jobs.example.com/js")
    wf = Workflow(store, None, None)
    await wf.run(job["id"], "research")
    assert "paste it here" in store.job(job["id"])["error"] and store.job(job["id"])["fit_score"] is None


def test_pasted_links_are_scored_then_kept_or_deleted(tmp_path, monkeypatch):
    from jobapplier.app import create_app
    started = []
    monkeypatch.setattr(Workflow, "start", lambda self, jid, operation: started.append(operation))

    async def no_logo(*a, **k):
        return None
    monkeypatch.setattr("jobapplier.logos.ensure_logo", no_logo)
    with TestClient(create_app(tmp_path)) as client:
        headers = {"X-Workspace-Token": client.get("/api/bootstrap").json()["token"]}
        post = lambda path, body=None: client.post("/api" + path, json=body, headers=headers)  # noqa: E731
        ids = post("/jobs", {"urls": ["https://jobs.example.com/a", "https://jobs.example.com/b"], "mode": "advisor", "analyze": True}).json()["imported"]
        jobs = {j["id"]: j for j in client.get("/api/state", headers=headers).json()["jobs"]}
        assert started == ["research", "research"] and all(jobs[i]["undecided"] for i in ids)
        kept = post(f"/jobs/{ids[0]}/keep").json()
        assert kept["status"] == "saved" and kept["undecided"] is False
        assert client.delete(f"/api/jobs/{ids[1]}", headers=headers).status_code == 200
        assert client.put("/api/settings", json={"ui_view": "classic"}, headers=headers).json()["ui_view"] == "classic"
        assert client.put("/api/settings", json={"ui_view": "other"}, headers=headers).status_code == 400
        assert post(f"/jobs/{ids[0]}/applied").json()["status"] == "applied"


async def test_links_are_read_a_few_at_a_time(store, monkeypatch):
    running, peak = 0, 0

    async def slow(self, jid, model=None, text=None):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
    monkeypatch.setattr(Workflow, "research", slow)
    wf = Workflow(store, None, None)
    jobs = [store.add_job(f"https://jobs.example.com/{i}")[0]["id"] for i in range(8)]
    await asyncio.gather(*(wf.run(j, "research") for j in jobs))
    assert peak == wf_module.READERS


async def test_scores_show_without_waiting_for_the_sheet_and_share_one_update(store, monkeypatch):
    synced = []

    class Sheets:
        async def sync(self):
            synced.append(1)
    store.set("settings", {**store.settings(), "sheet_sync_enabled": True})

    async def read(self, jid, model=None, text=None):
        return None
    monkeypatch.setattr(Workflow, "research", read)
    monkeypatch.setattr(wf_module, "SHEET_DELAY", 0.05)
    wf = Workflow(store, None, Sheets())
    jobs = [store.add_job(f"https://jobs.example.com/s{i}")[0]["id"] for i in range(5)]
    await asyncio.gather(*(wf.run(j, "research") for j in jobs))
    assert synced == [] and wf.progress == {}
    await asyncio.sleep(0.1)
    assert synced == [1]


def test_ordinary_words_are_not_taken_for_programming_languages():
    from jobapplier.tailoring import stated
    for term, text in (("Go", "power strip, go-live"), ("Go", "Go-live support"), ("Spring", "Spring 2027"), ("R", "Backov, R., Omran"),
                       ("R", "Pellenq, R. J.-M."), ("R", "R. Smith"), ("C", "grade C-; in residence"), ("C", "Built in C++ and C#"),
                       ("Access", "multi-user access"), ("Teams", "cross-functional teams")):
        assert not stated(term, text), (term, text)
    for term, text in (("Go", "Python, Go, Rust"), ("R", "MATLAB, R, Python"), ("C", "ARM assembly and C."), ("C", "C programming"),
                       ("Spring", "Java (Spring)"), ("Excel", "using Excel, Python"), ("Python", "python scripts"), ("C++", "C/C++")):
        assert stated(term, text), (term, text)


def test_skills_you_asked_for_are_the_last_to_be_cut():
    cats = [{"name": "Programming", "items": ["Python", "C++", "Filler one", "Filler two"]}, {"name": "Tools", "items": ["Git", "Linux"]},
            {"name": "Hardware", "items": ["FPGA", "Soldering", "Verilog"]}]
    dropped = []
    while any(i not in {"FPGA", "Verilog"} for c in cats for i in c["items"]):
        cats, item = documents.trim_line(cats, {"fpga", "verilog"})
        dropped.append(item)
    assert cats == [{"name": "Hardware", "items": ["FPGA", "Verilog"]}] and dropped[0] == "Tools: Git, Linux"


def test_arranging_skills_loses_nothing_and_invents_nothing():
    cats = [{"name": "Programming", "items": ["Python", "Linux"]}]
    out = tailoring.arranged([{"name": "Digital Design", "items": ["Verilog", "Invented"]}, {"name": "Code", "items": ["python"]}], cats, ["Verilog", "spectrum analyzers"])
    items = [i for c in out for i in c["items"]]
    assert sorted(items) == ["Linux", "Python", "Spectrum analyzers", "Verilog"]


TAILORED = {"categories": [{"name": "Programming", "items": ["Python"]}], "bullets": [], "tailoring_summary": "x"}
POSTING = "We need Python, MATLAB, ESP32 and Verilog. " * 15


@latex
async def test_profile_keywords_always_reach_the_resume_and_can_be_changed(store, monkeypatch):
    """The AI leaves the posting's keywords out; the app puts them in anyway, then follows requests and reports honestly."""
    seen = []

    async def answer(self, task, data, stable=None, **kw):
        seen.append((task, data))
        if task.startswith(tailoring.REVISE_TASK[:40]):
            return {"reply": "", "add_skills": ["Verilog", "Kubernetes"], "remove_skills": ["MATLAB"], "categories": [], "bullets": []}
        if task == tailoring.PLACE_TASK:
            raise ValueError("out of credits")
        return TAILORED
    monkeypatch.setattr(ai.Model, "json", answer)
    wf = Workflow(store, None, None)
    jid = store.add_job("https://jobs.example.com/kw")[0]["id"]
    store.update(jid, {"description": POSTING, "keywords": ["Python", "MATLAB", "ESP32", "Verilog"], "status": "saved"})
    await wf.run(jid, "resume")
    p = store.job(jid)["package"]
    assert p["ats"]["found"] == ["Python", "MATLAB", "ESP32"] and p["ats"]["gaps"] == ["Verilog"] and p["resume"]["pages"] == 1
    store.update(jid, {"resume_request": {"text": "I know Verilog, add it. Drop MATLAB", "add": []}})
    await wf.run(jid, "revise")
    job = store.job(jid)
    assert job["error"] == "" and "Verilog" in job["package"]["ats"]["found"] and "MATLAB" not in job["package"]["ats"]["found"]
    said = job["package"]["chat"][-1]["app"]
    assert "Added Verilog." in said and "Took off MATLAB." in said and "Kubernetes isn't in your profile" in said
    await wf.run(jid, "resume")  # tailoring again keeps what you asked for
    again = store.job(jid)["package"]["ats"]["found"]
    assert "Verilog" in again and "MATLAB" not in again


CHECKLIST = [{"text": t, "importance": i, "tier": "structural", "quote": "Requirements"}
             for t, i in (("Python", "critical"), ("MATLAB", "high"), ("ESP32", "meaningful"), ("Verilog", "high"), ("Teamwork", "low"))]


def verdicts(data, *matches):
    return {"verdicts": [{"id": c["id"], "match": m, "evidence": "x"} for c, m in zip(data["checklist"], matches)], "summary": "s"}


async def test_every_ai_judges_one_checklist_and_scoring_again_changes_nothing(store, monkeypatch):
    from jobapplier import fit
    calls, down = [], {"codex"}

    async def answer(self, task, data, stable=None, **kw):
        calls.append((self.only, "list" if task == fit.CHECKLIST_TASK else "judge", data.get("earlier_verdicts")))
        if task == fit.CHECKLIST_TASK:
            assert "profile" not in str(stable) and "profile" not in data  # the list is made without seeing the candidate
            return {"requirements": CHECKLIST}
        if self.only in down:
            raise ValueError("Your ChatGPT limit is used up until 6:59 PM.")
        n = len(calls)  # a model that changes its mind every time it is asked
        return {**verdicts(data, "strong", "strong", "strong", "missing" if n % 2 else "partial", "unknown"), "score": n % 5}
    monkeypatch.setattr(ai.Model, "json", answer)
    monkeypatch.setattr(wf_module, "TOOLS", {k: lambda: "/usr/bin/x" for k in ("codex", "claude", "gemini")})
    store.set("settings", {**store.settings(), "provider": "claude", "model": "claude-opus-5-5"})
    wf = Workflow(store, None, None)
    jid = store.add_job("https://jobs.example.com/avg")[0]["id"]
    store.update(jid, {"description": POSTING})
    await wf.run(jid, "score")
    first = store.job(jid)
    scores = {s["name"]: s["score"] for s in first["fit"]["scores"]}
    assert scores["ChatGPT"] is None and "6:59 PM" in next(s["error"] for s in first["fit"]["scores"] if s["name"] == "ChatGPT")
    assert first["fit_score"] == round((scores["Claude"] + scores["Gemini"]) / 2 + 1e-9, 1)
    before = len(calls)
    await wf.run(jid, "score")
    assert store.job(jid)["fit_score"] == first["fit_score"] and [c[0] for c in calls[before:]] == ["codex"]  # only the missing one is asked
    down.clear()
    await wf.run(jid, "score")
    full, before = store.job(jid)["fit_score"], len(calls)
    await wf.run(jid, "score")
    assert store.job(jid)["fit_score"] == full and len(calls) == before  # everyone answered: nothing to ask
    store.save_profile_text(PROFILE + "\n- Verilog\n", "edit")
    await wf.run(jid, "score")
    assert len(calls) == before + 3 and all(c[1] == "judge" and c[2] for c in calls[before:])  # same list, earlier verdicts shown


def test_the_score_is_arithmetic_on_the_verdicts():
    from jobapplier import fit
    rows = lambda *m: [{"importance": i, "match": x} for i, x in zip(("critical", "high", "low"), m)]  # noqa: E731
    assert fit.points(rows("strong", "strong", "strong")) == 5 and fit.points(rows("missing", "missing", "missing")) == 1
    assert fit.points(rows("strong", "missing", "strong")) > fit.points(rows("missing", "strong", "strong"))
    assert fit.points([]) is None


async def test_a_pasted_description_is_scored_without_a_link(tmp_path, monkeypatch):
    from jobapplier.app import create_app
    from jobapplier.store import PASTED
    from jobapplier.tracker import Tracker
    started = []
    monkeypatch.setattr(Workflow, "start", lambda self, jid, op: started.append((jid, op)))
    with TestClient(create_app(tmp_path), base_url="http://127.0.0.1") as client:
        client.headers["x-workspace-token"] = client.get("/api/bootstrap").json()["token"]
        s = Store(tmp_path)
        post = lambda **kw: client.post("/api/jobs/paste", json={"text": POSTING, **kw})  # noqa: E731
        assert post(text="too short").status_code == 422
        a = post(company="Neuralink", title="Intern").json()
        job = s.job(a["id"])
        assert a["created"] and job["url"].startswith(PASTED) and job["company"] == "Neuralink" and job["undecided"]
        assert job["pasted_description"].startswith("Title: Intern\nCompany: Neuralink\n\n") and started == [(a["id"], "research")]
        assert Tracker(s).values(job)["url"] == ""
        assert post().json() == {"id": a["id"], "created": False}  # the same text again is the same job
        link = "https://neuralink.com/careers/apply"
        unread = s.add_job(link)[0]
        assert post(url=link).json()["id"] == unread["id"]  # a link that could not be read is filled in
        s.update(unread["id"], {"description": POSTING, "fit_score": 4.0})
        other = post(url=link, text="A different role on the same careers page. " * 10).json()
        assert other["created"] and s.job(other["id"])["url"].startswith(link + "#pasted=")
        assert "pasted_description" not in client.get("/api/state").json()["jobs"][0]


async def test_a_page_without_a_job_in_it_asks_for_the_description(store, monkeypatch):
    async def form(url):
        return {"url": url, "title": "", "text": "First name Last name Upload resume " * 30, "posting": {}}

    async def nothing(self, task, data, **kw):
        return {"title": "", "requirements": [], "keywords": []}
    monkeypatch.setattr(wf_module, "fetch_text", form)
    monkeypatch.setattr(ai.Model, "json", nothing)
    jid = store.add_job("https://jobs.example.com/form")[0]["id"]
    await Workflow(store, None, None).run(jid, "research")
    assert "paste it here" in store.job(jid)["error"] and store.job(jid)["fit_score"] is None


async def test_a_dropped_connection_never_escapes_the_background_sync(store, monkeypatch):
    import httpx

    from jobapplier import tracker as tracker_module
    from jobapplier.tracker import Tracker
    tries = []

    def drop(request):
        tries.append(request.method)
        raise httpx.ReadError("")
    original = httpx.AsyncClient
    monkeypatch.setattr(tracker_module.httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(drop), **kw))
    monkeypatch.setattr(tracker_module, "secret", lambda name: "https://script.google.com/macros/s/x/exec#" + "t" * 40)
    pause = asyncio.sleep
    monkeypatch.setattr(tracker_module.asyncio, "sleep", lambda s: pause(0))
    monkeypatch.setattr(wf_module, "SHEET_DELAY", 0)
    store.set("settings", {**store.settings(), "sheet_sync_enabled": True})
    jid = store.add_job("https://jobs.example.com/net")[0]["id"]
    wf = Workflow(store, None, Tracker(store))
    wf.sync_soon(jid)
    await wf.sheet_task
    assert tries == ["GET"] * 4 and "connection to Google Sheets dropped" in store.job(jid)["sync_error"]
    tries.clear()
    with pytest.raises(ValueError, match="dropped"):
        await wf.sheets.request("POST", {"updates": []})
    assert tries == ["POST"]  # a write is never repeated blindly


def test_base_skills_are_read_from_the_resume():
    source = TEX.replace("Python, C/C++\\par", "Python, C/C++, I\\textsuperscript{2}C,\nSDR (Pluto, AIR-T)\\par")
    assert documents.base_skills(source, {}) == [{"name": "Programming", "items": ["Python", "C/C++", "I2C", "SDR (Pluto, AIR-T)"]}]


def test_core_skills_stay_and_your_own_go_after_the_extras():
    base = [{"name": "Programming", "items": ["Python", "C/C++", "Git"]}, {"name": "Fabrication", "items": ["Fusion 360", "laser cutting"]}]
    cats = tailoring.with_core([{"name": "Code", "items": ["Verilog", "Git"]}, {"name": "Shop", "items": ["Fusion 360"]}], ["Python", "C/C++", "Git"], base)
    assert cats == [{"name": "Code", "items": ["Verilog", "Git", "Python", "C/C++"]}, {"name": "Shop", "items": ["Fusion 360"]}]
    full = tailoring.fill_lines(cats, base, 98)
    assert full[1]["items"] == ["Fusion 360", "Laser cutting"] and tailoring.fill_lines(cats, base, 98, ["laser cutting"]) == cats
    assert tailoring.fill_lines(cats, base, 18) == cats  # no room on the line, so nothing is added
    cats, order = [{"name": "A", "items": ["Extra", "Fusion 360", "Verilog", "Python"]}], []
    while sum(len(c["items"]) for c in cats) > 1:
        cats, item = documents.trim_line(cats, {"verilog"}, {"fusion 360", "python"}, {"python"})
        order.append(item)
    assert order == ["A: Extra", "A: Fusion 360", "A: Verilog"] and cats[0]["items"] == ["Python"]


@latex
async def test_what_you_pick_first_is_on_the_first_resume(tmp_path, monkeypatch):
    from jobapplier.app import create_app
    ran = []
    monkeypatch.setattr(Workflow, "start", lambda self, jid, op: ran.append(op))
    with TestClient(create_app(tmp_path), base_url="http://127.0.0.1") as client:
        client.headers["x-workspace-token"] = client.get("/api/bootstrap").json()["token"]
        s = Store(tmp_path)
        documents.save_latex_source(s, TEX)
        s.save_profile_text(PROFILE, "seed")
        s.set("profile_meta", {**s.get("profile_meta", {}), "verified": True})
        jid = s.add_job("https://jobs.example.com/first")[0]["id"]
        s.update(jid, {"description": POSTING, "keywords": ["Python", "MATLAB", "ESP32", "Verilog"], "status": "saved"})
        assert client.post(f"/api/jobs/{jid}/resume", json={"add": ["Cobol"]}).status_code == 400
        r = client.post(f"/api/jobs/{jid}/resume", json={"add": ["Verilog"], "skip": ["ESP32"], "text": "I also used LabVIEW"})
        assert r.status_code == 200 and ran == ["resume"] and "- Verilog" in s.profile_text()
        asked = {}

        async def answer(self, task, data, stable=None, **kw):
            asked.update(data)
            return TAILORED
        monkeypatch.setattr(ai.Model, "json", answer)
        await Workflow(s, None, None).run(jid, "resume")
        job = s.job(jid)
        assert job["error"] == "" and job["package"]["ats"]["found"] == ["Python", "MATLAB", "Verilog"]
        assert "ESP32" in asked["left_out"] and asked["earlier_requests"] == ["I also used LabVIEW"]
        assert {"Python", "C/C++", "MATLAB", "Linux"} <= set(job["package"]["selected_skills"])  # Git isn't in this profile, so it isn't claimed


def test_letter_check_catches_stock_lines():
    bad = "I am a junior studying ECE and I am applying for this role. That lines up closely with your work. Thank you for your time and consideration."
    assert len(voice.check_letter(bad)) >= 3 and "too long" in " ".join(voice.check_letter("word " * 300))
    assert voice.check_letter("Hi Acme team,\n\nThe radio kept lying to us. I'd ask for one gain setting and it would use another, so I had it read "
                              "every setting back.\n\nMustafa Omran") == []


async def test_a_refused_account_is_remembered_until_it_answers(store, monkeypatch):
    state = {"ok": False}

    async def run(self, args, prompt, timeout, name, env=None):
        if state["ok"]:
            return 0, b'{"result": "{}", "usage": {}}', b""
        return 1, b'{"is_error": true, "result": "Your organization has disabled Claude subscription access for Claude Code"}', b""

    async def signed(provider):
        return True, ""
    monkeypatch.setattr(ai, "claude_path", lambda: "/usr/bin/x")
    monkeypatch.setattr(ai.Model, "_run", run)
    monkeypatch.setattr(ai, "signed_in", signed)
    ready, why = await ai.check_ai(store, "claude", test=True)
    assert not ready and "Reconnect" in why and await ai.check_ai(store, "claude") == (False, why)
    state["ok"] = True
    assert await ai.check_ai(store, "claude", test=True) == (True, "") and await ai.check_ai(store, "claude") == (True, "")


def test_reconnect_opens_the_tools_own_sign_in(store, monkeypatch):
    opened = []
    monkeypatch.setattr(ai.sys, "platform", "darwin")
    monkeypatch.setitem(ai.TOOLS, "claude", lambda: "/opt/my tools/claude")
    monkeypatch.setattr(ai.subprocess, "run", lambda args, **kw: opened.append(args))
    ai.reconnect(store, "claude")
    assert opened[0][:3] == ["open", "-a", "Terminal"] and "'/opt/my tools/claude' auth login" in (store.root / "reconnect.command").read_text()


def test_clicking_a_keyword_you_have_saves_it_to_the_profile(tmp_path, monkeypatch):
    from jobapplier.app import create_app
    with TestClient(create_app(tmp_path), base_url="http://127.0.0.1") as client:
        client.headers["x-workspace-token"] = client.get("/api/bootstrap").json()["token"]
        s = Store(tmp_path)
        s.save_profile_text(PROFILE, "seed")
        jid = s.add_job("https://jobs.example.com/click")[0]["id"]
        s.update(jid, {"keywords": ["Verilog", "MATLAB"], "package": {"resume_at": "x"}})
        monkeypatch.setattr(Workflow, "start", lambda self, j, op: None)
        assert client.post(f"/api/jobs/{jid}/revise", json={"add": ["Cobol"]}).status_code >= 400
        assert client.post(f"/api/jobs/{jid}/revise", json={"add": ["Verilog", "MATLAB"]}).status_code == 200
        text = s.profile_text()
        assert "- Verilog" in text and text.count("MATLAB") == 1


def test_every_posting_gets_a_number_that_is_never_reused(tmp_path):
    s = Store(tmp_path)
    a, b = (s.add_job(f"https://jobs.example.com/{i}")[0] for i in range(2))
    assert (a["number"], b["number"]) == (1, 2) and s.add_job("https://jobs.example.com/0")[0]["number"] == 1
    s.delete_job(b["id"])
    assert s.add_job("https://jobs.example.com/3")[0]["number"] == 3
    for url, at in (("old-late", "2026-02-01"), ("old-early", "2026-01-01")):  # added before numbers existed
        job = s.add_job(f"https://jobs.example.com/{url}")[0]
        s.put_job({**{k: v for k, v in job.items() if not k.startswith("number")}, "created_at": at})
    numbers = {j["url"].rsplit("/")[-1]: j["number"] for j in Store(tmp_path).jobs()}
    assert numbers["0"] == 1 and numbers["old-early"] < numbers["old-late"] and len(set(numbers.values())) == 4


def test_two_macs_settle_on_the_same_numbers(tmp_path):
    from jobapplier.sync import Sync
    a, b = Store(tmp_path / "a"), Store(tmp_path / "b")
    for s in (a, b):
        s.set("settings", {**s.settings(), "sync_folder": str(tmp_path / "shared")})
    sa, sb = Sync(a, lambda: "pw"), Sync(b, lambda: "pw")
    first = a.add_job("https://jobs.example.com/a")[0]
    b.add_job("https://jobs.example.com/b")  # both are #1
    for _ in range(3):
        for sync in (sa, sb):
            sync.store.set("sync_state", {})  # read the other Mac again
            sync.pull()
            sync.push()
    numbers = [{j["id"]: j["number"] for j in s.jobs()} for s in (a, b)]
    assert numbers[0] == numbers[1] and sorted(numbers[0].values()) == [1, 2] and numbers[0][first["id"]] == 1


def test_the_tailored_pdf_is_named_after_you_the_company_and_the_number(tmp_path):
    from jobapplier.app import create_app
    with TestClient(create_app(tmp_path), base_url="http://127.0.0.1") as client:
        client.get("/api/bootstrap")  # opening the dashboard sets the cookie that links rely on
        s = Store(tmp_path)
        s.save_profile_text("## Identity\n- First name: Mustafa\n- Last name: Omran\n", "seed")
        jid = s.add_job("https://jobs.example.com/pdf")[0]["id"]
        assert client.get(f"/api/jobs/{jid}/resume.pdf").status_code == 404
        (tmp_path / "artifacts").mkdir(exist_ok=True)
        (tmp_path / "artifacts" / "resume.pdf").write_bytes(b"%PDF-1.4")
        s.update(jid, {"company": "Texas Instruments / TI", "package": {"resume": {"path": "artifacts/resume.pdf"}}})
        header = client.get(f"/api/jobs/{jid}/resume.pdf").headers["content-disposition"]
        assert header.startswith("inline") and "Mustafa%20Omran%20-%20Texas%20Instruments%20TI-1.pdf" in header.replace('"', "").replace(" ", "%20")


async def test_outcome_of_an_application_is_recorded_and_reaches_the_sheet(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from jobapplier import followups
    from jobapplier.app import create_app
    from jobapplier.tracker import FIELDS, Tracker

    async def no_logo(*a, **k):
        return None
    monkeypatch.setattr("jobapplier.logos.ensure_logo", no_logo)
    app = create_app(tmp_path)
    with TestClient(app) as client:
        st = app.state.store
        h = {"X-Workspace-Token": client.get("/api/bootstrap").json()["token"]}
        job, _ = st.add_job("https://jobs.example.com/outcome")
        send = lambda status: client.post(f"/api/jobs/{job['id']}/outcome", json={"status": status}, headers=h)  # noqa: E731
        assert send("rejected").status_code == 400  # not applied to yet
        st.update(job["id"], {"status": "applied", "submitted_at": "2026-10-01", "action_required": {"kind": "interview", "message": "x"}}, invalidate=False)
        assert send("nonsense").status_code == 422
        assert send("interview").json()["status"] == "interview" and st.job(job["id"])["action_required"]
        assert followups.cadence(st.job(job["id"]))["urgency"] == "none"
        assert client.post(f"/api/jobs/{job['id']}/applied", headers=h).status_code == 400  # already sent
        done = send("rejected").json()
        assert done["status"] == "rejected" and done["action_required"] is None and done["submitted_at"] == "2026-10-01"

        # the sheet still says Applied: it gets the outcome, and never turns it back
        st.set("settings", {**st.settings(), "sheet_sync_enabled": True})
        t = Tracker(st)
        monkeypatch.setattr(t, "connected", lambda: True)
        written = []

        async def request(method, body=None, link=None):
            written.append(body)
            return {}
        t.request = request
        t.rows = AsyncMock(return_value=[{"_row": 2, FIELDS["id"]: job["id"], FIELDS["status"]: "Applied"}])
        await t.sync()
        assert st.job(job["id"])["status"] == "rejected" and written[0]["updates"][0]["values"]["Status"] == "Rejected"
        st.set("settings", {**st.settings(), "sheet_sync_enabled": False})
        assert send("applied").json()["status"] == "applied"  # a misclick can be undone
        t.rows = AsyncMock(return_value=[{"_row": 2, FIELDS["id"]: job["id"], FIELDS["status"]: "Rejected"}])
        st.set("settings", {**st.settings(), "sheet_sync_enabled": True})
        await t.sync()
        assert written[-1]["updates"][0]["values"]["Status"] == "Applied"


async def test_reading_a_posting_again_keeps_the_outcome(store, monkeypatch):
    async def read(self, jid, model=None, text=None):
        return None
    monkeypatch.setattr(Workflow, "research", read)
    job, _ = store.add_job("https://jobs.example.com/kept")
    for status in ("interview", "rejected", "withdrawn"):
        store.update(job["id"], {"status": status}, invalidate=False)
        await Workflow(store, None, None).run(job["id"], "research")
        assert store.job(job["id"])["status"] == status


# ---- the project bank ----
BANK = """
## Project Bank

Pick from these.

### Taco Rush
- Dates: Nov 2026 - Dec 2026
- Tech: C & ADC
- Best for: embedded
- Built a game in C with 100% of the audio in interrupts.
- Wrote drivers.
- Filtered ADC spikes.

### Web App
- Tech: React
- Link: https://github.com/me/web_app
- Built a web app.

### Drone
- Rebuilt a hexacopter.
"""
WITH_PROJECTS = TEX.replace("\\section{TECHNICAL SKILLS}", "\\section{PROJECTS}\n\\textbf{Old}\\par\n\\begin{itemize}\n\\item An old project bullet.\n\\end{itemize}\n\\section{TECHNICAL SKILLS}")


def test_the_bank_is_read_and_choices_are_checked():
    items = projects.bank(PROFILE + BANK)
    assert [p["id"] for p in items] == ["taco_rush", "web_app", "drone"] and len(items[0]["bullets"]) == 3 and items[0]["best_for"] == "embedded"
    got = projects.choose([{"id": "web_app", "bullets": [9, "1"]}, {"id": "made_up"}, {"id": "taco_rush", "bullets": [3, 1, 3]}], items)
    assert [(c["id"], c["on"], c["bullets"]) for c in got] == [("web_app", True, [1]), ("taco_rush", True, [3, 1]), ("drone", False, [1])]
    assert [c["id"] for c in projects.choose("junk", items) if c["on"]] == ["taco_rush", "web_app"]
    assert [c["id"] for c in projects.switch(got, ["drone", "taco_rush"]) if c["on"]] == ["taco_rush", "drone"]
    assert [c["id"] for c in projects.current(got, items[:1])] == ["taco_rush"]
    tex = projects.put(WITH_PROJECTS, [t for _, t in projects.entries(got, items)])
    assert "An old project" not in tex and "100\\%" in tex and "C \\& ADC" in tex and "web\\_app" in tex and "TECHNICAL SKILLS" in tex
    assert projects.put(TEX, ["x"]) == TEX and projects.bank(PROFILE) == []


def test_the_bank_stays_beside_the_projects_when_the_profile_is_rebuilt():
    from jobapplier import profile as profiledoc
    text, _ = profiledoc.append(PROFILE + BANK, {"Skills": ["- Verilog"]})
    assert text.index("## Projects") < text.index("## Project Bank") < text.index("## Skills") and len(projects.bank(text)) == 3


@latex
async def test_projects_are_picked_for_the_job_and_can_be_switched(store, monkeypatch):
    documents.save_latex_source(store, WITH_PROJECTS)
    store.save_profile_text(PROFILE + BANK, "seed")
    jid = store.add_job("https://jobs.example.com/bank")[0]["id"]
    store.update(jid, {"description": POSTING, "keywords": ["Python"], "status": "saved"}, invalidate=False)
    asked = {}

    async def answer(self, task, data, stable=None, **kw):
        asked.update(data, task=task)
        return {**TAILORED, "bullets": [], "projects": [{"id": "drone", "bullets": [1]}]}
    monkeypatch.setattr(ai.Model, "json", answer)
    wf = Workflow(store, None, None)
    await wf.run(jid, "resume")
    p = store.job(jid)["package"]
    tex = lambda: (store.root / store.job(jid)["package"]["resume"]["tex_path"]).read_text()  # noqa: E731
    assert len(asked["project_bank"]) == 3 and "project_bank" in asked["task"] and not any("old project" in b["text"] for b in asked["bullets"])
    assert [c["id"] for c in p["projects"] if c["placed"]] == ["drone"] and "hexacopter" in tex() and "old project" not in tex()
    store.update(jid, {"package": {**p, "projects": projects.switch(p["projects"], ["taco_rush", "drone"])}})
    await wf.run(jid, "rebuild")
    assert tex().index("hexacopter") < tex().index("Taco Rush") and store.job(jid)["package"]["resume"]["pages"] == 1


@latex
async def test_a_project_that_does_not_fit_is_left_off_before_wanted_skills(store):
    documents.save_latex_source(store, WITH_PROJECTS)
    jid = store.add_job("https://jobs.example.com/full")[0]["id"]
    long = lambda n: "\\textbf{P%d}\\par\n\\begin{itemize}\n%s\n\\end{itemize}" % (n, "\n".join(["\\item Line."] * 12))  # noqa: E731
    result = await documents.build_resume(store, jid, categories=[{"name": "A", "items": ["Python"]}], keep={"python"}, projects=[(str(n), long(n)) for n in range(3)])
    assert result["pages"] == 1 and result["projects"] == ["0"] and result["categories"][0]["items"] == ["Python"]


@latex
async def test_only_your_own_pick_of_a_third_project_costs_your_skills(store):
    documents.save_latex_source(store, WITH_PROJECTS)
    jid = store.add_job("https://jobs.example.com/third")[0]["id"]
    entry = "\\textbf{P}\\par\n\\begin{itemize}\n" + "\\item Line.\n" * 3 + "\\end{itemize}"
    skills = [{"name": f"G{g}", "items": [f"Skill {g}{i}" for i in range(9)]} for g in range(12)]
    build = lambda squeeze: documents.build_resume(store, jid, categories=skills, squeeze=squeeze,  # noqa: E731
                                                   base={i.lower() for c in skills for i in c["items"]}, projects=[(str(n), entry) for n in range(3)])
    auto, mine = await build(False), await build(True)
    assert auto["pages"] == mine["pages"] == 1 and len(auto["projects"]) < 3 and len(mine["projects"]) == 3
