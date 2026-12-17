"""The simple view: links scored on paste, resumes that always fit one page, checked bullets, the ATS percentage."""
import asyncio
import shutil

import pytest
from fastapi.testclient import TestClient

from jobapplier import ai, documents, tailoring, voice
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


async def test_match_score_is_the_average_of_the_ais_that_answer(store, monkeypatch):
    async def answer(self, task, data, stable=None, **kw):
        if self.only == "codex":
            raise ValueError("Your ChatGPT limit is used up until 6:59 PM.")
        return {"score": {"claude": 4.0, "gemini": 3.5}[self.only], "requirements": [], "summary": self.only}
    monkeypatch.setattr(ai.Model, "json", answer)
    monkeypatch.setattr(wf_module, "TOOLS", {k: lambda: "/usr/bin/x" for k in ("codex", "claude", "gemini")})
    store.set("settings", {**store.settings(), "provider": "claude", "model": "claude-opus-5-5"})
    wf = Workflow(store, None, None)
    jid = store.add_job("https://jobs.example.com/avg")[0]["id"]
    store.update(jid, {"description": POSTING})
    await wf.run(jid, "score")
    job = store.job(jid)
    assert job["fit_score"] == 3.8 and job["fit"]["summary"] == "claude"
    assert [(s["name"], s["score"]) for s in job["fit"]["scores"]] == [("Claude", 4.0), ("ChatGPT", None), ("Gemini", 3.5)]
    assert "6:59 PM" in job["fit"]["scores"][1]["error"]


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
