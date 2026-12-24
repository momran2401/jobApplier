import asyncio
import json
import re
import secrets
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import alerts, connections, firstpass, followups, logos, projects, scan
from . import profile as profiledoc
from .ai import (
    HOSTED,
    TOOLS,
    check_ai,
    claude_path,
    codex_path,
    gemini_path,
    local_base,
    model_list,
    ollama_models,
    reconnect,
    start_ollama,
)
from .browser import Browser
from .discover import drop, fresh_jobs, scan_all
from .documents import MAX_FILE, latex_source, save_latex_source, save_upload
from .monitor import Monitor
from .networking import Networking
from .security import save_secret, secret
from .store import SENT, Store, normalize_company, now
from .sync import Sync
from .tailoring import flat, supported
from .tracker import FIELDS, SCRIPT, Tracker
from .workflow import Workflow, fetch_text


class ImportJobs(BaseModel):
    urls: list[str] = Field(max_length=100)
    mode: Literal["assisted", "advisor", "autonomous"] = "assisted"
    analyze: bool = False  # the simple view: read and score each link right away


class Pasted(BaseModel):
    text: str = Field(min_length=200, max_length=40000)


class PastedJob(Pasted):
    url: str = Field(default="", max_length=2000)  # optional: the posting's link, to open it later
    title: str = Field(default="", max_length=200)
    company: str = Field(default="", max_length=200)


class Bullets(BaseModel):
    on: list[str] = Field(max_length=100)  # ids of the reworded bullets to use


class ResumeChange(BaseModel):
    text: str = Field(default="", max_length=2000)  # a request in your own words
    add: list[str] = Field(default=[], max_length=30)  # keywords clicked in the keyword panel


class TailorChoices(ResumeChange):
    skip: list[str] = Field(default=[], max_length=30)  # keywords you have but don't want on this resume


class LetterNote(BaseModel):
    note: str | None = Field(default=None, max_length=2000)  # why this job, in your own words


class Reconnect(BaseModel):
    provider: Literal["codex", "claude", "gemini"]


class Revision(BaseModel):
    revision: int


class Outcome(BaseModel):
    status: Literal["applied", "interview", "offer", "rejected", "withdrawn"]


class Batch(BaseModel):
    ids: list[str] = Field(max_length=100)


class JobLog(BaseModel):
    url: str
    stage: Literal["applied", "saved"] = "applied"  # saved = stored to apply later
    applied_at: str = ""
    signin_method: Literal["unknown", "google", "apple", "email_password", "other"] = "unknown"
    account_email: str = ""
    password: str = ""  # saved to the Keychain for the company; never stored on the job
    account_created: bool = False
    referral_status: Literal["not_sought", "pending", "received", "proceed_without"] = "not_sought"
    referral_contact: str = ""
    notes: str = ""
    title: str = ""
    company: str = ""
    force: bool = False  # "Log anyway": the link matched a job you have, but it is a different job


class JobEdit(BaseModel):
    revision: int
    company: str | None = None
    title: str | None = None
    referral_status: Literal["not_sought", "pending", "received", "proceed_without"] | None = None
    referral_url: str | None = None
    referral_contact: str | None = None
    referral_notes: str | None = None
    review_notes: str | None = None
    signin_method: Literal["unknown", "google", "apple", "email_password", "other"] | None = None
    account_email: str | None = None
    account_created: bool | None = None
    fit_acknowledged: bool | None = None


def public_company(company):
    """A company record for the UI: never the Keychain secret, just whether one is saved."""
    return {k: v for k, v in company.items() if k != "keys"}


def public_doc(doc):
    return {k: v for k, v in doc.items() if k != "text"}


def public_job(job):
    """A job for the dashboard, without the posting text and the form snapshot it never shows (the state is
    polled every second while something runs, so the payload matters)."""
    job = {k: v for k, v in job.items() if k not in {"description", "pasted_description", "fit_answers", "fit_checklist"}}
    if job.get("package") and "snapshot" in job["package"]:
        job["package"] = {k: v for k, v in job["package"].items() if k != "snapshot"}
    return job


def resume_name(store, job):
    """What a tailored resume is called when you save it: "First Last - Company-12.pdf"."""
    identity = profiledoc.identity(store.profile_text())
    name = " ".join(filter(None, (identity.get("first_name"), identity.get("last_name")))) or "Resume"
    company = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", job.get("company") or "")
    return re.sub(r"\s+", " ", f"{name} - {company.strip() or 'Company'}-{job['number']}").strip() + ".pdf"


async def optional_json(request):
    return await request.json() if int(request.headers.get("content-length") or 0) else {}


_tools = {}


def tool_available(name, probe, ttl=60):
    """Whether a command-line tool is installed, re-checked at most once a minute (the state is polled every second)."""
    found = _tools.get(name)
    if not found or found[0] < time.monotonic():
        found = _tools[name] = (time.monotonic() + ttl, bool(probe()))
    return found[1]


def create_app(data_dir=None):
    store = Store(data_dir)
    browser = Browser(store)
    sheets = Tracker(store)
    monitor = Monitor(store, sheets)
    workflow = Workflow(store, browser, sheets)
    networking = Networking(store, browser, workflow)
    sync = Sync(store, lambda: secret("sync_passphrase"))
    token = secrets.token_urlsafe(40)

    def sync_later(jid):
        """Update the sheet in the background. A failure is recorded on the job, never left as an unhandled error."""
        if store.settings()["sheet_sync_enabled"]:
            workflow.sync_soon(jid)

    @asynccontextmanager
    async def lifespan(app):
        store.recover()
        monitor.start_background(store.settings().get("monitor_minutes") or 0)
        asyncio.create_task(logos.fill_missing(store))
        sync.start_background()
        yield
        sync.stop()
        await sync.flush()
        await workflow.stop()

    app = FastAPI(title="JobApplier", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.store, app.state.workflow, app.state.sheets = store, workflow, sheets
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])

    @app.middleware("http")
    async def local_access(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"detail": "Cross-origin access is disabled."}, status_code=403)
        exempt = request.url.path in {"/api/bootstrap", "/oauth/callback"}
        if request.url.path.startswith("/api/") and not exempt:
            candidate = request.headers.get("x-workspace-token", "")
            if request.method == "GET":
                candidate = candidate or request.cookies.get("workspace", "")
            if not secrets.compare_digest(candidate, token):
                return JSONResponse({"detail": "Open the local dashboard to authenticate."}, status_code=401)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-src 'self'; object-src 'none'; frame-ancestors 'self'"
        return response

    @app.exception_handler(ValueError)
    async def value_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(KeyError)
    async def not_found(request, exc):
        return JSONResponse({"detail": "Item not found."}, status_code=404)

    @app.get("/api/bootstrap")
    async def bootstrap():
        response = JSONResponse({"token": token})
        response.set_cookie("workspace", token, httponly=True, samesite="strict")
        return response

    @app.get("/api/state")
    async def state():
        docs = store.documents(with_text=False)
        ingested = store.get("profile_sources", {})
        for d in docs:
            d["ingested"] = ingested.get(d["id"], {}).get("sha256") == d.get("sha256")
        proposals = [store.get("ingest:" + d["id"]) for d in docs]
        jobs = store.jobs()
        return {"jobs": [public_job(j) for j in jobs], "documents": docs, "profile": store.profile(), "followups": followups.board(jobs),
                "proposals": [p for p in proposals if p],
                "companies": [{**public_company(c), "history": followups.company_history(c, jobs)} for c in store.companies()],
                "settings": store.settings(),
                "tracker": store.get("tracker"), "usage": store.get("usage", {}),
                "last_inference": store.get("last_inference"), "progress": workflow.progress, "monitor": monitor.state(),
                "batch_running": bool(workflow.batch_task and not workflow.batch_task.done()),
                "events": store.events(), "sheet_fields": FIELDS, "networking": networking.summary(), "sync": sync.state(),
                "discovered": {k: e for k, e in store.get("discovered", {}).items() if not e.get("closed")}, "discover_last": store.get("discover_last"),
                "capabilities": {"latex": tool_available("latex", lambda: shutil.which("tectonic") or shutil.which("pdflatex")),
                                 "anthropic_key": bool(secret("anthropic_key")), "sync_passphrase": bool(secret("sync_passphrase")),
                                 "codex": tool_available("codex", codex_path), "claude": tool_available("claude", claude_path),
                                 "gemini": tool_available("gemini", gemini_path), "tracker_connected": sheets.connected()}}

    @app.post("/api/jobs")
    async def import_jobs(body: ImportJobs):
        imported, duplicates, errors = [], [], []
        for url in body.urls:
            try:
                job, created = store.add_job(url)
                if created or not job.get("mode"):
                    store.update(job["id"], {"mode": body.mode}, invalidate=False)
                    company = store.link_job_company(job["id"])
                    asyncio.create_task(logos.ensure_logo(store, company))
                    if body.mode in {"assisted", "autonomous"}:
                        store.setup_questions(company["id"], job["id"])
                if body.analyze:
                    if created:
                        store.update(job["id"], {"undecided": True}, invalidate=False)
                        firstpass.carry_over(store, job)
                    if job.get("fit_score") is None and job["status"] in {"new", "saved", "needs_attention", "advised"}:
                        try:
                            workflow.start(job["id"], "research")
                        except ValueError:
                            pass  # already being read
                (imported if created else duplicates).append(job["id"])
                drop(store, [url])  # added from the new-postings list
            except ValueError as exc:
                errors.append({"url": url, "error": str(exc)})
        return {"imported": imported, "duplicates": duplicates, "errors": errors}

    @app.post("/api/jobs/paste")
    async def paste_job(body: PastedJob):
        """Add a job from its description, for sites whose links cannot be read. The link is optional."""
        text, title, company = body.text.strip(), body.title.strip(), body.company.strip()
        if len(text) < 200:
            raise ValueError("Paste the whole job description.")
        job, created = store.add_pasted(text, body.url.strip())
        if job.get("fit_score") is not None and job.get("pasted_description"):
            return {"id": job["id"], "created": False}  # the same description again
        head = "\n".join(f"{k}: {v}" for k, v in (("Title", title), ("Company", company)) if v)
        changes = {"pasted_description": (head + "\n\n" + text).strip(), "error": "",
                   **({"title": title} if title else {}), **({"company": company} if company else {})}
        if created:
            changes.update(undecided=True, mode="advisor")
        store.update(job["id"], changes, invalidate=False)
        workflow.start(job["id"], "research")
        return {"id": job["id"], "created": created}

    @app.post("/api/jobs/log")
    async def log_job(body: JobLog):
        """Tracker mode: record an application you submitted yourself, or store a job to apply to later."""
        job, created = store.add_job(body.url, exact=body.force)
        if not created:
            what = f"{job.get('company') or 'a job'} · {job.get('title') or 'untitled'}, added {job['created_at'][:10]}"
            if body.force:
                raise ValueError(f"This exact link is already in your list ({what}). Open that one instead.")
            raise ValueError(f"DUPLICATE: This link matches one you already have: {what}. If that's the same job, open it there "
                             "(Mark as applied lives in its drawer). If it's a different job, use Log anyway.")
        applied_at = body.applied_at.strip() or now()[:10]
        stage = {"status": "applied", "submitted_at": applied_at, "confirmation": "Applied myself"} if body.stage == "applied" \
            else {"status": "saved", "submitted_at": None, "confirmation": ""}
        changes = {**stage, "mode": "manual",
                   "signin_method": body.signin_method, "account_email": body.account_email.strip(),
                   "account_created": body.account_created, "referral_status": body.referral_status,
                   "referral_contact": body.referral_contact.strip(), "review_notes": body.notes.strip(), "error": "",
                   "package": None, "approval": None}
        if body.title.strip():
            changes["title"] = body.title.strip()
        if body.company.strip():
            changes["company"] = body.company.strip()
        job = store.update(job["id"], changes, invalidate=False)
        company = store.link_job_company(job["id"])
        asyncio.create_task(logos.ensure_logo(store, company))
        # What you tell us about how you signed in is remembered for the company, not just this job.
        updates = {}
        if body.signin_method != "unknown" and company.get("signin_method") == "unknown":
            updates["signin_method"] = body.signin_method
        if body.account_email.strip() and not company.get("account_email"):
            updates["account_email"] = body.account_email.strip()
        if body.account_created or body.signin_method != "unknown":
            updates["has_account"] = True
        if body.signin_method == "google":
            updates["google_signin"] = True
        if body.password and body.signin_method in {"email_password", "other"}:
            if not body.account_email.strip():
                raise ValueError("Enter the account email with the password.")
            save_secret("company:" + company["id"], json.dumps({"email": body.account_email.strip(), "password": body.password}))
            updates.update(credential=True, account_email=body.account_email.strip(), has_account=True)
        if updates:
            store.save_company({**company, **updates})
        store.event(job["id"], f"Recorded as applied on {applied_at}." if body.stage == "applied" else "Saved to apply later.")
        if not job.get("description"):
            workflow.start(job["id"], "research")  # fills title, company and deadline in the background
        else:
            sync_later(job["id"])
        return store.job(job["id"])

    @app.patch("/api/jobs/{jid}")
    async def edit_job(jid: str, body: JobEdit):
        job = store.job(jid)
        if job["status"] in {"preparing", "submitting"}:
            raise ValueError("Pause preparation before editing. Submission already in progress cannot be edited.")
        fields = body.model_dump(exclude_none=True, exclude={"revision"})
        if job["status"] == "submitted" and set(fields) - {"review_notes", "referral_notes", "referral_contact", "signin_method", "account_email", "account_created"}:
            raise ValueError("Submitted applications are immutable; update notes or account details only.")
        if job["revision"] != body.revision:
            raise ValueError("This application changed. Refresh before editing.")
        if any(k.startswith("referral_") for k in fields):
            await sheets.write_referral(job, fields)
        if "referral_url" in fields and fields["referral_url"] != job.get("referral_url"):
            page = browser.pages.pop(jid, None)
            if page:
                await page.close()
            browser.reviews.pop(jid, None)
            if job.get("package"):
                fields["package"] = {**job["package"], "form_ready": False}
        result = store.update(jid, fields, expected_revision=body.revision)
        store.event(jid, "Application details updated; any previous approval was cleared.")
        return result

    @app.delete("/api/jobs/{jid}")
    async def delete_job(jid: str):
        """Delete a job you added by mistake or for testing. Removed on your other Macs too; its row in the tracker
        sheet stays until you delete it there."""
        job = store.job(jid)
        task = workflow.tasks.get(jid)
        if (task and not task.done()) or job["status"] in {"preparing", "submitting"}:
            raise ValueError("Stop or pause this job before deleting it.")
        page = browser.pages.pop(jid, None)
        if page:
            await page.close()
        browser.reviews.pop(jid, None)
        store.delete_job(jid)
        shutil.rmtree(store.root / "artifacts" / jid, ignore_errors=True)
        store.event(None, f"Deleted {job.get('company') or 'a job'} · {job.get('title') or job['url']}.")
        return {"deleted": jid}

    @app.post("/api/jobs/{jid}/keep")
    async def keep(jid: str):
        """"Apply" in the simple view: the job moves to your saved list, where its resume and letter are made."""
        job = store.job(jid)
        if job["status"] in SENT | {"submitting", "uncertain", "preparing"}:
            raise ValueError("This job is being worked on or is already recorded as applied.")
        job = store.update(jid, {"status": "saved", "undecided": False, "kept": True, "mode": job.get("mode") or "advisor"}, invalidate=False)
        store.event(jid, "Saved to apply.")
        sync_later(jid)
        return public_job(job)

    @app.post("/api/jobs/{jid}/describe")
    async def describe(jid: str, body: Pasted):
        """The description pasted by hand, for pages the app cannot read."""
        store.update(jid, {"pasted_description": body.text.strip(), "error": ""}, invalidate=False)
        workflow.start(jid, "research")
        return {"started": True}

    def claim_skills(jid, add):
        """Picking a keyword your profile doesn't have is you saying you have it, so your profile's Skills get it too."""
        profile = store.profile_text()
        new = [a for a in add if not supported(a, profile)]
        if new:
            changed, count = profiledoc.append(profile, {"Skills": ["- " + ", ".join(new)]})
            if count:
                store.save_profile_text(changed, reason="keywords")
                store.event(jid, "Added to your profile's skills: " + ", ".join(new) + ".")

    @app.post("/api/jobs/{jid}/resume")
    async def tailor_resume(jid: str, body: TailorChoices | None = None):
        """Tailor the resume. The keywords and wishes picked beforehand go in on the first try."""
        if not store.profile().get("verified"):
            raise ValueError("Verify your profile first; the resume can only use facts from it.")
        if not latex_source(store)["text"]:
            raise ValueError("Paste your resume's LaTeX source on the Profile page first; that is what gets tailored.")
        if jid in workflow.progress:
            raise ValueError("Wait for the current run to finish.")
        if body:
            job, text = store.job(jid), body.text.strip()
            add = [a.strip() for a in body.add if a.strip()]
            skip = [s.strip() for s in body.skip if s.strip() and s not in add]
            if (set(add) | set(skip)) - set(job.get("keywords") or []):
                raise ValueError("Pick keywords from this posting.")
            claim_skills(jid, add)
            chosen = {flat(k) for k in [*add, *skip]}
            keep = lambda key: [k for k in job.get(key) or [] if flat(k) not in chosen]  # noqa: E731
            notes = job.get("resume_notes") or []
            store.update(jid, {"must_skills": keep("must_skills") + add, "skip_skills": keep("skip_skills") + skip,
                               "resume_notes": ([*notes, text] if text and text not in notes else notes)[-10:]}, invalidate=False)
        workflow.start(jid, "resume")
        return {"started": True}

    @app.post("/api/jobs/{jid}/bullets")
    async def choose_bullets(jid: str, body: Bullets):
        """Use these reworded bullets and your own wording for the rest, then rebuild the PDF."""
        package = dict(store.job(jid).get("package") or {})
        if not package.get("bullets"):
            raise ValueError("Tailor the resume first.")
        if jid in workflow.progress:
            raise ValueError("Wait for the current run to finish.")
        package["bullets"] = [{**b, "on": b["id"] in body.on} for b in package["bullets"]]
        store.update(jid, {"package": package})
        workflow.start(jid, "rebuild")
        return {"started": True}

    @app.post("/api/jobs/{jid}/projects")
    async def choose_projects(jid: str, body: Bullets):
        """Show these projects from your bank on this resume, then rebuild the PDF."""
        package = dict(store.job(jid).get("package") or {})
        if not package.get("projects"):
            raise ValueError("Tailor the resume first.")
        if jid in workflow.progress:
            raise ValueError("Wait for the current run to finish.")
        if not set(body.on) & {c["id"] for c in package["projects"]}:
            raise ValueError("Keep at least one project.")
        package.update(projects=projects.switch(package["projects"], body.on), own_projects=True)
        store.update(jid, {"package": package})
        workflow.start(jid, "rebuild")
        return {"started": True}

    @app.post("/api/jobs/{jid}/revise")
    async def revise_resume(jid: str, body: ResumeChange):
        """Change the tailored resume: add clicked keywords or follow a typed request. A clicked keyword your profile
        doesn't have is you saying you have it, so it is saved to your profile's Skills too."""
        job = store.job(jid)
        text, add = body.text.strip(), [a.strip() for a in body.add if a.strip()]
        if not text and not add:
            raise ValueError("Type what to change, or pick keywords to add.")
        if not (job.get("package") or {}).get("resume_at"):
            raise ValueError("Tailor the resume first.")
        if jid in workflow.progress:
            raise ValueError("Wait for the current run to finish.")
        if set(add) - set(job.get("keywords") or []):
            raise ValueError("Pick keywords from this posting.")
        claim_skills(jid, add)
        store.update(jid, {"resume_request": {"text": text, "add": add}}, invalidate=False)
        workflow.start(jid, "revise")
        return {"started": True}

    @app.post("/api/jobs/{jid}/score")
    async def score_again(jid: str):
        """Score the stored posting again with every AI chosen in Settings, without reading the page again."""
        if len(store.job(jid).get("description") or "") < 200:
            workflow.start(jid, "research")
        else:
            workflow.start(jid, "score")
        return {"started": True}

    @app.post("/api/jobs/{jid}/research")
    async def research(jid: str):
        workflow.start(jid, "research")
        return {"started": True}

    @app.post("/api/jobs/{jid}/applied")
    async def mark_applied(jid: str):
        """A stored (to apply) job you've now applied to yourself; keeps its notes and sign-in details."""
        job = store.job(jid)
        if job["status"] in SENT | {"submitting"}:
            raise ValueError("This job is already recorded as applied.")
        job = store.update(jid, {"status": "applied", "mode": job.get("mode") or "manual", "submitted_at": now()[:10],
                                 "confirmation": "Applied myself", "error": "", "undecided": False}, invalidate=False)
        store.event(jid, f"Recorded as applied on {job['submitted_at']}.")
        sync_later(jid)
        return job

    @app.post("/api/jobs/{jid}/outcome")
    async def set_outcome(jid: str, body: Outcome):
        """What came of an application you sent: interview, offer, rejected, withdrawn, or back to waiting (applied)."""
        job = store.job(jid)
        if job["status"] not in SENT:
            raise ValueError("Mark this job as applied first.")
        if job["status"] == body.status:
            return public_job(job)
        changes = {"status": body.status, "outcome_at": now(), "status_suggestion": None}
        if body.status in {"rejected", "withdrawn"}:
            changes["action_required"] = None  # nothing left to reply to
        job = store.update(jid, changes, invalidate=False)
        store.event(jid, "Back to waiting for an answer." if body.status == "applied" else f"You recorded: {body.status}.")
        sync_later(jid)
        return public_job(job)

    @app.post("/api/jobs/{jid}/answer")
    async def answer_job_question(jid: str, request: Request):
        """Answer the question an application paused on. The answer is saved under Answers in your profile
        (reused for every application) and the job becomes resumable."""
        body = await request.json()
        answer = str(body.get("answer", "")).strip()
        job = store.job(jid)
        p = dict(job.get("package") or {})
        question = (p.get("unresolved") or [None])[0] or str(body.get("question", "")).strip()
        if not answer or not question:
            raise ValueError("Nothing to answer.")
        if body.get("save_to_profile", True):
            key = question.rstrip("?.: ").replace(":", " -")[:160]
            text, changed = profiledoc.append(store.profile_text(), {"Answers": [f"- {key}: {answer}"]})
            if changed:
                store.save_profile_text(text, reason="answer")
        p.update(unresolved=[], suggested_answer="")
        store.event(jid, f"Answered: {question[:80]}")
        return store.update(jid, {"package": p, "error": ""}, invalidate=False)

    @app.post("/api/jobs/{jid}/edits")
    async def accept_edits(jid: str, request: Request):
        """Accept experience wording suggestions; they are applied to the tailored copy on the next preparation."""
        body = await request.json()
        job = store.job(jid)
        if job["status"] in SENT | {"preparing", "submitting"}:
            raise ValueError("Pause preparation before changing accepted edits.")
        p = dict(job.get("package") or {})
        chosen = [int(i) for i in body.get("accepted", []) if isinstance(i, int)]
        suggestions = p.get("suggested_edits") or []
        p["accepted_edits"] = [suggestions[i] for i in chosen if 0 <= i < len(suggestions)]
        p["resume"] = None  # forces a rebuild with the accepted edits applied
        p.update(form_ready=False, visual_reviewed=False)
        return store.update(jid, {"package": p}, expected_revision=body.get("revision"))

    @app.post("/api/jobs/{jid}/advise")
    async def advise(jid: str):
        workflow.start(jid, "advise")
        return {"started": True}

    @app.post("/api/jobs/{jid}/letter")
    async def letter(jid: str, body: LetterNote | None = None):
        """Draft or redraft the cover letter alone (the Cover letter tab's button). Needs a verified profile."""
        if not store.profile().get("verified"):
            raise ValueError("Verify your profile first; the letter can only use facts from it.")
        if body and body.note is not None:
            store.update(jid, {"letter_note": body.note.strip()}, invalidate=False)
        workflow.start(jid, "letter")
        return {"started": True}

    @app.post("/api/jobs/{jid}/autonomous")
    async def autonomous(jid: str):
        """Prepare and, if every check passes, submit without a review step. Anything uncertain parks the job instead."""
        store.update(jid, {"mode": "autonomous"}, invalidate=False)
        workflow.start(jid, "autonomous")
        return {"started": True}

    @app.post("/api/jobs/{jid}/prepare")
    async def prepare(jid: str):
        workflow.start(jid, "prepare")
        return {"started": True}

    @app.post("/api/jobs/{jid}/pause")
    async def pause(jid: str):
        workflow.cancelled.add(jid)
        task = workflow.tasks.get(jid)
        if task and not task.done():
            task.cancel()
        job = store.job(jid)
        if job["status"] == "approved":
            store.update(jid, {"status": "ready"})
        return {"paused": True}

    @app.post("/api/jobs/{jid}/review")
    async def reviewed(jid: str, body: Revision):
        job = store.job(jid)
        if job["status"] not in {"ready", "needs_attention"} or not job.get("package"):
            raise ValueError("Prepare the application before reviewing it.")
        p = {**job["package"], "visual_reviewed": True}
        return store.update(jid, {"package": p, "status": "ready" if p.get("form_ready") else "needs_attention"}, expected_revision=body.revision)

    @app.post("/api/jobs/{jid}/approve")
    async def approve(jid: str, body: Revision):
        return await workflow.approve(jid, body.revision)

    @app.post("/api/submit")
    async def submit(body: Batch):
        workflow.submit_batch(body.ids)
        return {"queued": len(body.ids)}

    @app.post("/api/jobs/{jid}/resolve-outcome")
    async def resolve(jid: str, request: Request):
        body = await request.json()
        job = store.job(jid)
        if job["status"] != "uncertain" or body.get("outcome") not in {"submitted", "not_submitted"}:
            raise ValueError("Only uncertain outcomes can be resolved here.")
        submitted = body["outcome"] == "submitted"
        store.event(jid, "User checked the portal and confirmed: " + body["outcome"])
        return store.update(jid, {"status": "submitted" if submitted else "needs_attention",
                                  "submitted_at": now() if submitted else None,
                                  "confirmation": "Confirmed manually in candidate portal" if submitted else "",
                                  "error": ""}, expected_revision=body.get("revision"))

    @app.post("/api/documents")
    async def upload(kind: str = Form(...), file: UploadFile = File(...)):
        data = await file.read(MAX_FILE + 1)
        return public_doc(save_upload(store, file.filename or "upload.txt", kind, data))

    @app.get("/api/documents/latex")
    async def latex_get():
        """The resume's LaTeX source as the Profile page edits it, with the skills markers that will be used."""
        return latex_source(store)

    @app.put("/api/documents/latex")
    async def latex_put(request: Request):
        body = await request.json()
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Paste your resume's LaTeX source first.")
        if len(text) > 400_000:
            raise ValueError("The LaTeX source is too large (400k character limit).")
        result = save_latex_source(store, text)
        store.event(None, "Resume LaTeX source saved." + ("" if result["start"] else " No skills section was found; set the markers in Settings."))
        return result

    @app.get("/api/documents/{did}/text")
    async def document_text(did: str):
        doc = store.document(did)
        if not doc:
            raise KeyError(did)
        return {"text": doc["text"]}

    @app.post("/api/portfolio")
    async def portfolio(request: Request):
        body = await request.json()
        page = await fetch_text(body["url"])
        return public_doc(save_upload(store, "portfolio.txt", "supporting", (page["url"] + "\n" + page["text"]).encode()))

    @app.get("/api/profile/doc")
    async def profile_doc():
        return {"text": store.profile_text(), **store.profile(), "history": store.profile_history()}

    @app.put("/api/profile/doc")
    async def save_profile_doc(request: Request):
        body = await request.json()
        text = body.get("text")
        if not isinstance(text, str) or "## " not in text:
            raise ValueError("The profile must keep its section headings.")
        if len(text) > 400_000:
            raise ValueError("The profile is too large (400k character limit).")
        if any(j["status"] in {"preparing", "submitting"} for j in store.jobs()):
            raise ValueError("Pause active preparation before changing your profile.")
        meta = store.get("profile_meta", {})
        if "verified" in body:
            store.set("profile_meta", {**meta, "verified": bool(body["verified"])})
        return store.save_profile_text(text, reason="edited")

    @app.get("/api/profile/history/{name}")
    async def profile_history(name: str):
        path = (store.root / "profile" / "history" / name).resolve()
        if not path.is_relative_to(store.root / "profile" / "history") or not path.is_file():
            raise KeyError(name)
        return {"name": name, "text": path.read_text()}

    @app.post("/api/documents/{did}/ingest")
    async def ingest(did: str):
        workflow.start_ingest(did)
        return {"started": True}

    @app.post("/api/profile/append")
    async def profile_append(request: Request):
        body = await request.json()
        did = body.get("doc_id", "")
        additions = body.get("additions") or {}
        identity = body.get("identity") or {}
        if not isinstance(additions, dict) or not isinstance(identity, dict):
            raise ValueError("Nothing to append.")
        text, changed = profiledoc.append(store.profile_text(), additions, identity)
        if changed:
            store.save_profile_text(text, reason="append")
        doc = store.document(did)
        if doc:
            sources = store.get("profile_sources", {})
            sources[did] = {"sha256": doc.get("sha256"), "at": now(), "lines": changed}
            store.set("profile_sources", sources)
            store.set("ingest:" + did, None)
            store.event(None, f"Added {changed} line(s) from {doc['name']} to your profile.")
        return {"changed": changed, **store.profile()}

    @app.delete("/api/profile/proposal/{did}")
    async def dismiss_proposal(did: str):
        store.set("ingest:" + did, None)
        return {"dismissed": True}

    @app.patch("/api/companies/{cid}")
    async def edit_company(cid: str, request: Request):
        body = await request.json()
        company = store.company(cid)
        allowed = {"name": str, "signin_method": str, "account_email": str, "has_account": bool, "google_signin": bool,
                   "notes": str, "portal": str, "domain": str, "do_not_apply": bool, "do_not_apply_reason": str}
        for key, kind in allowed.items():
            if key in body:
                if not isinstance(body[key], kind):
                    raise ValueError(f"Invalid value for {key}.")
                company[key] = body[key]
        if company.get("signin_method") not in {"unknown", "none", "google", "apple", "email_password", "other"}:
            raise ValueError("Unknown sign-in method.")
        if "name" in body:
            key = normalize_company(body["name"])
            if key and key not in company["keys"]:
                company["keys"].append(key)
        return public_company(store.save_company(company))

    @app.get("/api/logo/{cid}")
    async def company_logo(cid: str):
        company = store.company(cid)
        if not company.get("logo"):
            raise HTTPException(404)
        path = (store.root / "logos" / company["logo"]).resolve()
        if not path.is_relative_to(store.root / "logos") or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/api/companies/{cid}/logo")
    async def refresh_logo(cid: str):
        company = await logos.ensure_logo(store, store.company(cid), force=True)
        return {"logo": bool(company.get("logo"))}

    @app.post("/api/companies/{cid}/credential")
    async def company_credential(cid: str, request: Request):
        body = await request.json()
        company = store.company(cid)
        email, password = str(body.get("email", "")).strip(), str(body.get("password", ""))
        if password and not email:
            raise ValueError("Enter the login email with the password.")
        save_secret("company:" + cid, json.dumps({"email": email, "password": password}) if password else "")
        company.update(credential=bool(password), account_email=email or company.get("account_email", ""),
                       has_account=company.get("has_account") or bool(password))
        if password and company.get("signin_method") == "unknown":
            company["signin_method"] = "email_password"
        return public_company(store.save_company(company))

    @app.post("/api/companies/{cid}/questions")
    async def add_company_question(cid: str, request: Request):
        body = await request.json()
        question = str(body.get("question", "")).strip()
        if not question:
            raise ValueError("Write the question first.")
        q = store.add_question(cid, question)
        if body.get("answer"):
            store.answer_question(cid, q["id"], body["answer"])
        return public_company(store.company(cid))

    @app.post("/api/companies/{cid}/questions/{qid}")
    async def answer_company_question(cid: str, qid: str, request: Request):
        body = await request.json()
        company = store.answer_question(cid, qid, body.get("answer", ""))
        return public_company(company)

    @app.put("/api/settings")
    async def save_settings(request: Request):
        changes = await request.json()
        allowed = {"provider", "model", "ollama_url", "max_model_calls", "max_output_tokens", "tex_main", "skills_start", "skills_end", "fallback_enabled", "fallback_model", "ollama_context", "ollama_timeout", "effort", "fast_model", "always_letter", "match_enabled", "match_github", "default_mode", "autonomous_daily_cap", "autonomous_delay_minutes",
                   "monitor_minutes", "text_phone", "text_gateway", "text_kinds", "quiet_from", "quiet_to",
                   "sync_enabled", "sync_folder", "sync_minutes", "discover_keywords", "scan_hour", "daily_scores",
                   "fit_enabled", "fit_threshold", "reapply_cooldown_days", "followups_enabled", "ui_view", "fast_mode", "backup_ai", "score_with", "core_skills"}
        if set(changes) - allowed:
            raise ValueError("Unknown settings.")
        settings = {**store.settings(), **changes}
        if settings["provider"] not in {"ollama", *HOSTED}:
            raise ValueError("Choose ChatGPT, Claude, or Ollama.")
        if settings["backup_ai"] not in {"", *HOSTED}:
            raise ValueError("Choose ChatGPT or Claude as the backup, or none.")
        if not isinstance(settings["score_with"], list) or set(settings["score_with"]) - set(TOOLS):
            raise ValueError("Choose ChatGPT, Claude or Gemini for the match score.")
        if not isinstance(settings["core_skills"], str) or len(settings["core_skills"]) > 200:
            raise ValueError("List the skills that always stay, separated by commas.")
        if not isinstance(settings["fast_mode"], bool):
            raise ValueError("Fast mode is an on/off switch.")
        if settings["ui_view"] not in {"new", "classic"}:
            raise ValueError("Choose the new or the classic view.")
        if settings["effort"] not in {"low", "medium", "high"}:
            raise ValueError("Effort must be low, medium, or high.")
        if settings["default_mode"] not in {"assisted", "advisor", "autonomous"} or not all(isinstance(settings[k], bool) for k in ("always_letter", "match_enabled", "match_github")):
            raise ValueError("Invalid mode settings.")
        if not isinstance(settings["fit_enabled"], bool) or not isinstance(settings["followups_enabled"], bool):
            raise ValueError("Fit scoring and follow-ups are on/off switches.")
        if not isinstance(settings["fit_threshold"], (int, float)) or isinstance(settings["fit_threshold"], bool) or not 1 <= settings["fit_threshold"] <= 5:
            raise ValueError("The fit threshold is a number between 1 and 5.")
        settings["fit_threshold"] = round(float(settings["fit_threshold"]), 1)
        for field, low, high in [("autonomous_daily_cap", 1, 50), ("autonomous_delay_minutes", 0, 120), ("monitor_minutes", 0, 240),
                                 ("quiet_from", 0, 23), ("quiet_to", 0, 23), ("sync_minutes", 1, 60), ("reapply_cooldown_days", 0, 365), ("scan_hour", 0, 23), ("daily_scores", 0, 25)]:
            if type(settings[field]) is not int or not low <= settings[field] <= high:
                raise ValueError(f"{field} must be an integer between {low} and {high}.")
        if not isinstance(settings["fallback_enabled"], bool) or not isinstance(settings["fallback_model"], str) or not settings["fallback_model"].strip():
            raise ValueError("Provide a fallback model and a valid fallback switch.")
        if not isinstance(settings["fast_model"], str):
            raise ValueError("Fast local model must be a model name, or empty to always use the main model.")
        for field, low, high in [("ollama_context", 4096, 32768), ("ollama_timeout", 120, 1800)]:
            if type(settings[field]) is not int or not low <= settings[field] <= high:
                raise ValueError(f"{field} must be an integer between {low} and {high}.")
        local_base(settings)  # raises unless the Ollama address is local
        if not 1 <= int(settings["max_model_calls"]) <= 100 or not 256 <= int(settings["max_output_tokens"]) <= 16000:
            raise ValueError("Model limits are outside the supported range.")
        phone = re.sub(r"\D", "", str(settings["text_phone"]))
        if phone and len(phone) != 10:
            raise ValueError("Enter a 10-digit US phone number, or leave it empty.")
        settings["text_phone"] = phone
        if settings["text_gateway"] not in {"tmomail.net", "vtext.com", "txt.att.net", "messaging.sprintpcs.com", "msg.fi.google.com"}:
            raise ValueError("Unknown text gateway.")
        if not isinstance(settings["text_kinds"], list) or set(settings["text_kinds"]) - {"interview", "assessment", "action_required", "offer", "rejection", "confirmation"}:
            raise ValueError("Invalid text notification kinds.")
        if not isinstance(settings.get("discover_keywords", ""), str):
            raise ValueError("Keywords must be text.")
        if not isinstance(settings["sync_enabled"], bool) or not isinstance(settings["sync_folder"], str):
            raise ValueError("Invalid sync settings.")
        settings["sync_folder"] = settings["sync_folder"].strip()
        store.set("settings", settings)
        monitor.start_background(settings["monitor_minutes"])
        sync.start_background()
        return settings

    @app.post("/api/secrets")
    async def save_credentials(request: Request):
        body = await request.json()
        if body.get("name") not in {"anthropic_key", "sync_passphrase"}:
            raise ValueError("Unknown credential type.")
        save_secret(body["name"], body["value"])
        return {"saved": True}

    @app.post("/api/ollama/start")
    async def ollama_start():
        settings = store.settings()
        if not await start_ollama(local_base(settings)):
            raise ValueError("Ollama could not be started. Install it from ollama.com, then try again.")
        return {"models": await ollama_models(settings)}

    @app.get("/api/ai/status")
    async def ai_status(provider: Literal["ollama", "anthropic", "codex", "claude", "gemini"], test: bool = False):
        ready, message = await check_ai(store, provider, test)
        return {"ready": ready, "message": message}

    @app.post("/api/ai/reconnect")
    async def ai_reconnect(body: Reconnect):
        await asyncio.to_thread(reconnect, store, body.provider)
        return {"opened": True}

    @app.get("/api/models")
    async def models(provider: Literal["ollama", "anthropic", "codex", "claude", "gemini"] | None = None):
        settings = store.settings()
        return await model_list({**settings, "provider": provider or settings["provider"]})

    @app.post("/api/linkedin/open")
    async def linkedin_open():
        """Open LinkedIn in the app's own Chrome window so you can log in there once (the session is kept)."""
        await browser.open_site("https://www.linkedin.com/login")
        return {"opened": True}

    @app.put("/api/networking/setup")
    async def networking_setup(request: Request):
        return networking.save_setup(await request.json())

    @app.post("/api/networking/connections")
    async def networking_connections(file: UploadFile = File(...)):
        """Your LinkedIn Connections.csv (or the archive zip, from which only that file is read)."""
        data = await file.read(60_000_000 + 1)
        if len(data) > 60_000_000:
            raise ValueError("That file is too large to be Connections.csv.")
        return networking.import_connections(data)

    @app.get("/api/connections")
    async def connections_list(q: str = "", unknown: bool = False):
        """Your saved connections, to look someone up or fill in where they work."""
        return {**connections.search(store, q[:120], unknown), "info": networking.connections_info()}

    @app.patch("/api/connections")
    async def connections_edit(request: Request):
        body = await request.json()
        return connections.edit(store, str(body.get("url", "")), str(body.get("company", "")), str(body.get("position", "")))

    @app.post("/api/networking/people")
    async def networking_add(request: Request):
        body = await request.json()
        urls = [u.strip() for u in str(body.get("urls", "")).split() if u.strip()] if isinstance(body.get("urls"), str) else [str(u) for u in body.get("urls", [])]
        if not urls:
            raise ValueError("Paste at least one profile link.")
        return networking.add_links(urls, str(body.get("company", ""))[:120])

    @app.post("/api/networking/discover")
    async def networking_discover(request: Request):
        body = await request.json()
        ids = [i for i in body.get("company_ids", []) if isinstance(i, str)]
        if not ids:
            raise ValueError("Choose at least one company.")
        return await networking.discover(ids)

    @app.post("/api/networking/research")
    async def networking_research(request: Request):
        body = await optional_json(request)
        ids = [i for i in body.get("ids", []) if isinstance(i, str)] or None
        return {"started": workflow.start_networking("research", ids)}

    @app.post("/api/networking/drafts")
    async def networking_drafts(request: Request):
        body = await optional_json(request)
        ids = [i for i in body.get("ids", []) if isinstance(i, str)] or None
        return {"started": workflow.start_networking("drafts", ids)}

    @app.patch("/api/networking/people/{pid}")
    async def networking_edit(pid: str, request: Request):
        return networking.update_person(pid, await request.json())

    @app.delete("/api/networking/people/{pid}")
    async def networking_delete(pid: str):
        store.person(pid)
        store.delete_person(pid)
        return {"deleted": pid}

    @app.get("/api/networking/export")
    async def networking_export(kind: Literal["csv", "drafts"] = "csv"):
        if kind == "csv":
            return PlainTextResponse(networking.list_csv(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="networking-list.csv"'})
        return PlainTextResponse(networking.drafts_md(), media_type="text/markdown", headers={"Content-Disposition": 'attachment; filename="drafts.md"'})

    checks = []  # the running AI check of new postings, if any

    def start_checks():
        async def run():
            try:
                await firstpass.score_best(store)
            except ValueError:
                pass  # the daily scan is already doing it
        if not checks or checks[0].done():
            checks[:] = [asyncio.create_task(run())]

    @app.post("/api/discover")
    async def discover_jobs():
        """Check the public feeds for new postings: tracked companies' boards and the Simplify list (no AI, no scraping).
        What is left of today's AI checks then runs in the background."""
        result = await scan_all(store)
        start_checks()
        return result

    @app.get("/api/daily-scan")
    async def daily_scan():
        return scan.status(store)

    @app.put("/api/daily-scan")
    async def set_daily_scan(request: Request):
        """Turn the macOS background job (`on`) or its email alerts (`alerts`) on or off. It runs with the app closed."""
        body = await request.json()
        if len(body) != 1 or set(body) - {"on", "alerts"} or not isinstance(on := next(iter(body.values())), bool):
            raise ValueError("The daily scan and its alerts are on/off switches.")
        if "alerts" in body:
            if on and not sheets.connected():
                raise ValueError("Connect your tracker sheet first; its script sends the email.")
            scan.set_alerts(store, on)
            return scan.status(store)
        await asyncio.to_thread(*((scan.turn_on, store) if on else (scan.turn_off,)))
        return scan.status(store)

    @app.post("/api/alerts/test")
    async def test_alert():
        await alerts.send_test(store)
        return {"sent": True}

    @app.get("/api/fresh")
    async def fresh():
        """The new-postings list of the simple view. Its own route: too long for the state that is polled every second."""
        jobs = fresh_jobs(store)
        names = {j["company"] for j in [*jobs, *store.jobs()] if j.get("company")}
        return {"jobs": jobs, "connections": connections.by_company(store, names), "last": store.get("discover_last"), "ai": {**firstpass.status(store), "running": bool(checks and not checks[0].done())}}

    @app.post("/api/discover/dismiss")
    async def discover_dismiss(request: Request):
        body = await request.json()
        url = str(body.get("url", ""))
        if url.startswith("http"):
            drop(store, [url], dismiss=True)
        return {"dismissed": url}

    @app.post("/api/sync/now")
    async def sync_now():
        """Pull the other Macs' changes and push ours, right now."""
        return await sync.run_once()

    @app.post("/api/stop")
    async def stop_everything():
        """Stop button: cancels running preparations, advice, ingests, networking runs, the email check and the AI check of new postings."""
        n = workflow.stop_all() + monitor.stop()
        if checks and not checks[0].done():
            checks[0].cancel()
            n += 1
        store.event(None, f"Stopped {n} running operation(s)." if n else "Nothing was running.")
        return {"stopped": n}

    @app.post("/api/monitor/run")
    async def monitor_run(request: Request):
        body = await optional_json(request)
        return await monitor.run(days=int(body.get("days", 7)) if body.get("days") else None)

    @app.post("/api/jobs/{jid}/action-done")
    async def action_done(jid: str):
        return store.update(jid, {"action_required": None}, invalidate=False)

    @app.post("/api/jobs/{jid}/status-suggestion")
    async def status_suggestion(jid: str, request: Request):
        """An email matched the company but not clearly this role: you confirm or dismiss the suggested status."""
        body = await request.json()
        job = store.job(jid)
        suggestion = job.get("status_suggestion")
        if not suggestion:
            raise ValueError("Nothing is suggested for this application.")
        changes = {"status_suggestion": None}
        if body.get("accept"):
            changes["status"] = suggestion["status"]
            store.event(jid, f"You confirmed the email: status set to {suggestion['status']}.")
        else:
            store.event(jid, "You dismissed the suggested status change.")
        job = store.update(jid, changes, invalidate=False)
        if body.get("accept"):
            sync_later(jid)
        return job

    @app.post("/api/jobs/{jid}/followup/draft")
    async def followup_draft(jid: str):
        if not store.settings().get("followups_enabled", True):
            raise ValueError("Follow-ups are turned off in Settings.")
        workflow.start_followup(jid)
        return {"started": True}

    @app.post("/api/jobs/{jid}/followup/sent")
    async def followup_sent(jid: str, request: Request):
        """Record a follow-up you sent yourself (the app never sends). The next due date moves accordingly."""
        body = await request.json()
        job = store.job(jid)
        text = str(body.get("text") or (job.get("followup_draft") or {}).get("body") or "").strip()[:2500]
        at = str(body.get("at") or now()[:10])[:10]
        entry = {"at": at, "channel": str(body.get("channel") or "email")[:40], "text": text}
        sent = [*(job.get("follow_ups") or []), entry]
        job = store.update(jid, {"follow_ups": sent, "followup_draft": None, "last_contact_at": at,
                                 "followup_at": followups.cadence({**job, "follow_ups": sent})["next_at"]}, invalidate=False)
        store.event(jid, f"Follow-up {len(sent)} recorded as sent on {at}.")
        sync_later(jid)
        return job

    @app.get("/api/tracker/script")
    async def tracker_script():
        return {"script": SCRIPT.read_text()}

    @app.post("/api/tracker/connect")
    async def tracker_connect(request: Request):
        return await sheets.connect((await request.json()).get("link", ""))

    @app.post("/api/tracker/disconnect")
    async def tracker_disconnect():
        sheets.disconnect()
        return {"disconnected": True}

    @app.post("/api/sheets/sync")
    async def sync_sheet():
        return await sheets.sync()

    @app.get("/api/export")
    async def export():
        # Stable interchange contract for the future networking app; no secrets or document bodies.
        return {"schema_version": 1, "exported_at": now(), "applications": [
            {k: j.get(k, "") for k in FIELDS} for j in store.jobs()]}

    @app.get("/api/jobs/{jid}/resume.pdf")
    async def resume_pdf(jid: str):
        """The tailored resume under its own name, whether you download it or save it from the PDF viewer."""
        job = store.job(jid)
        path = ((job.get("package") or {}).get("resume") or {}).get("path")
        target = (store.root / path).resolve() if path else None
        if not target or not target.is_relative_to(store.root) or not target.is_file():
            raise HTTPException(404)
        return FileResponse(target, filename=resume_name(store, job), content_disposition_type="inline")

    @app.get("/api/file/{path:path}")
    async def file(path: str):
        target = (store.root / path).resolve()
        if not target.is_relative_to(store.root) or not target.is_file() or target.suffix.lower() not in {".pdf", ".png", ".txt", ".tex"}:
            raise HTTPException(404)
        if target.parts[len(store.root.parts)] not in {"documents", "artifacts"}:
            raise HTTPException(404)
        return FileResponse(target)

    dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="dashboard")
    else:
        @app.get("/")
        async def missing_frontend():
            return HTMLResponse("<h1>JobApplier</h1><p>Build the frontend with npm run build in frontend/.</p>")
    return app


app = create_app()
