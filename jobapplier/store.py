import hashlib
import html
import json
import os
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import profile as profiledoc


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


PASTED = "pasted:"  # the address of a job added from its description alone, with no link


def canonical_url(url, exact=False):
    """The identity of a job link, used to catch the same posting added twice. Tracking parameters are dropped.
    A fragment that looks like a route (#/job/123, #!/req=55) is kept, because single-page career sites put the
    job ID there. `exact` keeps every parameter: used when you say a link really is a different job."""
    p = urlsplit(url.strip().replace("\\&", "&").replace("\\_", "_"))
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        raise ValueError("Use a public HTTP or HTTPS job link.")
    pairs = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=exact)
             if exact or (not k.startswith("utm_") and k not in {"gh_src", "source", "ref", "category", "jex", "target_level", "team"})]
    fragment = p.fragment if exact or re.search(r"[/=]|\d", p.fragment) else ""
    return urlunsplit((p.scheme, p.netloc.lower(), p.path.rstrip("/"), urlencode(sorted(pairs)), fragment))


DEFAULT_SETTINGS = {
    "provider": "anthropic", "model": "claude-opus-5-5", "effort": "low", "ollama_url": "http://127.0.0.1:11434",
    "fallback_enabled": True, "fallback_model": "qwen3.5:9b-q4_K_M", "fast_model": "qwen3.5:4b",
    "ollama_context": 16384, "ollama_timeout": 600,
    "max_model_calls": 35, "max_output_tokens": 4000,
    "sheet_sync_enabled": False, "browser_channel": "chrome",
    "tex_main": "", "skills_start": "", "skills_end": "",
    "core_skills": "Python, C/C++, MATLAB, Linux, Git",  # never cut from a tailored resume, as long as your profile has them
    "always_letter": False, "default_mode": "assisted", "match_enabled": False, "match_github": True,
    "autonomous_daily_cap": 10, "autonomous_delay_minutes": 5,
    "sync_enabled": False, "sync_folder": "", "sync_minutes": 1,
    "discover_keywords": "intern, internship, co-op, new grad, early career",
    "scan_hour": 8, "alert_machine": "", "daily_scores": 5,  # daily scan: from this hour on, the one Mac that emails alerts, new jobs the AI checks a day
    "monitor_minutes": 0, "text_phone": "", "text_gateway": "tmomail.net", "text_kinds": ["interview", "action_required", "offer"],
    "quiet_from": 22, "quiet_to": 8,
    "ui_view": "new", "fast_mode": False, "backup_ai": "", "score_with": ["codex", "claude", "gemini"], "fit_enabled": True, "fit_threshold": 3.5, "reapply_cooldown_days": 90, "followups_enabled": True,
}


class Store:
    def __init__(self, root=None):
        self.root = Path(root or os.environ.get("JOBAPPLIER_DATA", "data")).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.root / "workspace.sqlite"
        self.lock = threading.RLock()
        self._profile_cache = None  # (file stat, text, facts derived from the text)
        with self.connection() as c:
            c.executescript("""
              CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, url TEXT UNIQUE NOT NULL,
                 revision INTEGER NOT NULL, data TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, job_id TEXT,
                 at TEXT NOT NULL, message TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS documents (id TEXT PRIMARY KEY, data TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS companies (id TEXT PRIMARY KEY, data TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS people (id TEXT PRIMARY KEY, data TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS kv_times (key TEXT PRIMARY KEY, updated_at TEXT NOT NULL);
            """)
        os.chmod(self.path, 0o600)
        (self.root / "profile" / "history").mkdir(parents=True, exist_ok=True)
        if not self.profile_path.exists():
            self.save_profile_text(profiledoc.from_legacy(self.get("profile", {})), reason="created")
            if self.get("profile", {}).get("verified"):
                self.set("profile_meta", {**self.get("profile_meta", {}), "verified": True})

        self.number_jobs()
        self.unescape_jobs()

    # ---- master profile document ----
    @property
    def profile_path(self):
        return self.root / "profile" / "profile.md"

    def profile_text(self):
        return self._profile()[0]

    def _profile(self):
        """Profile text plus the facts derived from it, re-read only when the file changed (the UI polls every second)."""
        try:
            st = self.profile_path.stat()
            key = (st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            key = None
        if not self._profile_cache or self._profile_cache[0] != key:
            text = self.profile_path.read_text() if key else profiledoc.empty_doc()
            facts = {"version": profiledoc.version(text), "identity": profiledoc.identity(text),
                     "skills": len(profiledoc.skills_list(text)), "chars": len(text)}
            self._profile_cache = (key, text, facts)
        return self._profile_cache[1], self._profile_cache[2]

    def save_profile_text(self, text, reason="edited"):
        text = text.replace("\r\n", "\n")
        if not text.endswith("\n"):
            text += "\n"
        if self.profile_path.exists() and self.profile_path.read_text() == text:
            return self.profile()
        stamp = profiledoc.stamp()
        (self.root / "profile" / "history" / f"{stamp}-{reason}.md").write_text(text)
        self.profile_path.write_text(text)
        os.chmod(self.profile_path, 0o600)
        meta = self.get("profile_meta", {})
        self.set("profile_meta", {**meta, "version": profiledoc.version(text), "updated_at": now(), "reason": reason})
        return self.profile()

    def profile(self):
        """What the app and UI need to know about the profile (not the text itself)."""
        _, facts = self._profile()
        meta = self.get("profile_meta", {})
        return {**facts, "version": meta.get("version") or facts["version"], "verified": bool(meta.get("verified")),
                "updated_at": meta.get("updated_at")}

    def profile_history(self):
        files = sorted((self.root / "profile" / "history").glob("*.md"), reverse=True)
        return [f.name for f in files[:50]]

    # ---- companies ----
    def companies(self):
        with self.connection() as c:
            rows = c.execute("SELECT data FROM companies ORDER BY rowid").fetchall()
        return [json.loads(r[0]) for r in rows]

    def company(self, cid):
        with self.connection() as c:
            row = c.execute("SELECT data FROM companies WHERE id=?", (cid,)).fetchone()
        if not row:
            raise KeyError("Company not found")
        return json.loads(row[0])

    def save_company(self, company, touch=True):
        """`touch=False` keeps the record's own updated_at (sync stores the other Mac's edit time as-is)."""
        if touch or not company.get("updated_at"):
            company["updated_at"] = now()
        with self.connection() as c:
            c.execute("INSERT OR REPLACE INTO companies VALUES (?,?)", (company["id"], json.dumps(company)))
        return company

    def company_for(self, job, create=True):
        """The company a job belongs to, matched by name (and by hostname for company-run career sites)."""
        host = urlsplit(job["url"]).hostname or ""
        shared = any(host.endswith(h) for h in SHARED_ATS_HOSTS)
        name = job.get("company") or ""
        named = bool(name) and name != host
        # Candidate keys: the researched name, and for shared ATS links the company slug in the URL.
        keys = [k for k in (normalize_company(name) if named else "", normalize_company(ats_slug(job["url"])) if shared else "") if k]
        if not shared and not keys:
            keys = [normalize_company(host)]
        for company in self.companies():
            known = company.get("keys", [])
            if (not shared and host and host == company.get("domain")) or any(
                    k == x or (len(k) >= 4 and len(x) >= 4 and (x.startswith(k) or k.startswith(x))) for k in keys for x in known):
                for k in keys:
                    if k not in known:
                        known.append(k)
                        self.save_company({**company, "keys": known})
                if named and company["name"] != name and normalize_company(company["name"]) != normalize_company(name):
                    company = self.save_company({**company, "name": name, "aliases": list({*company.get("aliases", []), company["name"]})})
                return company
        if not create:
            return None
        display = name if named else (ats_slug(job["url"]) if shared else host.removeprefix("www."))
        company = {"id": str(uuid.uuid4()), "name": display, "keys": keys, "aliases": [],
                   "domain": "" if shared else host, "portal": portal_from_url(job["url"]), "signin_method": "unknown",
                   "account_email": "", "has_account": False, "google_signin": False, "credential": False,
                   "questions": [], "notes": "", "research": None, "contacts": [], "do_not_apply": False, "do_not_apply_reason": "",
                   "created_at": now(), "updated_at": now()}
        return self.save_company(company)

    def link_job_company(self, jid):
        job = self.job(jid)
        company = self.company_for(job)
        if job.get("company_id") != company["id"]:
            job = self.update(jid, {"company_id": company["id"]}, invalidate=False)
        return company

    def setup_questions(self, cid, job_id=None):
        """The up-front questions asked once per company before the applier signs in anywhere."""
        company = self.company(cid)
        if company.get("setup_asked"):
            return []
        name = company["name"]
        asked = [self.add_question(cid, f"How do you sign in at {name}'s careers site?", job_id, field="signin_method",
                                   choices=list(SIGNIN_CHOICES))]
        company = self.company(cid)
        company["setup_asked"] = True
        self.save_company(company)
        return asked

    def setup_pending(self, cid):
        return [q for q in self.company(cid)["questions"] if q.get("field") and not q.get("answer")]

    def add_question(self, cid, question, job_id=None, field=None, choices=None):
        company = self.company(cid)
        for q in company["questions"]:
            if q["question"].strip().lower() == question.strip().lower():
                return q
        q = {"id": str(uuid.uuid4()), "question": question.strip(), "answer": "", "asked_at": now(),
             "answered_at": None, "job_id": job_id, "field": field, "choices": choices or []}
        company["questions"].append(q)
        self.save_company(company)
        return q

    def answer_question(self, cid, qid, answer):
        company = self.company(cid)
        for q in company["questions"]:
            if q["id"] == qid:
                q.update(answer=str(answer).strip(), answered_at=now())
                if q.get("field") == "signin_method":  # a setup answer also fills in the company record
                    value = SIGNIN_CHOICES.get(q["answer"], "unknown")
                    company.update(signin_method=value, has_account=value not in {"unknown", "none"} or company.get("has_account", False),
                                   google_signin=value == "google" or company.get("google_signin", False))
                    if value == "email_password" and not company.get("credential"):
                        self.add_question(cid, f"Add your {company['name']} password under Companies → Saved login so the assistant can sign in "
                                               "(or sign in yourself in the Chrome window when it pauses). Type 'ok' when done.", q.get("job_id"))
                        company = self.company(cid)
                        company.update(signin_method=value, has_account=True)
                        for qq in company["questions"]:
                            if qq["id"] == qid:
                                qq.update(answer=str(answer).strip(), answered_at=now())
                break
        else:
            raise KeyError("Question not found")
        self.save_company(company)
        return company

    # ---- networking list ----
    def people(self):
        with self.connection() as c:
            rows = c.execute("SELECT data FROM people ORDER BY rowid").fetchall()
        return [json.loads(r[0]) for r in rows]

    def person(self, pid):
        with self.connection() as c:
            row = c.execute("SELECT data FROM people WHERE id=?", (pid,)).fetchone()
        if not row:
            raise KeyError("Person not found")
        return json.loads(row[0])

    def save_person(self, person):
        with self.connection() as c:
            c.execute("INSERT OR REPLACE INTO people VALUES (?,?)", (person["id"], json.dumps(person)))
        return person

    def delete_person(self, pid, tombstone=True):
        with self.connection() as c:
            c.execute("DELETE FROM people WHERE id=?", (pid,))
        if tombstone:  # so the deletion reaches the other Macs instead of the person coming back
            self.set("tombstones", {**self.get("tombstones", {}), pid: now()})

    def new_person_id(self):
        """person-001, person-002, ... — a counter that never reuses an ID, so IDs stay stable across reruns and deletions."""
        seq = int(self.get("person_seq", 0)) + 1
        self.set("person_seq", seq)
        return f"person-{seq:03d}"

    @contextmanager
    def connection(self):
        with self.lock:
            c = sqlite3.connect(self.path, timeout=15)
            c.row_factory = sqlite3.Row
            try:
                yield c
                c.commit()
            except Exception:
                c.rollback()
                raise
            finally:
                c.close()

    def get(self, key, default=None):
        with self.connection() as c:
            row = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key, value, at=None):
        with self.connection() as c:
            c.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, json.dumps(value)))
            c.execute("INSERT OR REPLACE INTO kv_times VALUES (?,?)", (key, at or now()))

    def modify(self, key, default, change):
        """Read, change and write one kv value as a single step, so the app and the daily scan (a separate process)
        cannot overwrite each other. `change` gets the current value and returns the new one."""
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
            value = change(json.loads(row[0]) if row else default)
            c.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, json.dumps(value)))
            c.execute("INSERT OR REPLACE INTO kv_times VALUES (?,?)", (key, now()))
        return value

    def kv_items(self):
        with self.connection() as c:
            rows = c.execute("SELECT key, value FROM kv").fetchall()
        return [(r[0], json.loads(r[1])) for r in rows]

    def kv_times(self):
        """When each kv key was last written (for sync's newest-wins merge)."""
        with self.connection() as c:
            return {r[0]: r[1] for r in c.execute("SELECT key, updated_at FROM kv_times").fetchall()}

    def put_job(self, job):
        """Raw upsert used by sync: no revision bump, no approval invalidation, no sheet flag."""
        with self.connection() as c:
            c.execute("INSERT OR REPLACE INTO jobs VALUES (?,?,?,?)", (job["id"], job["url"], job["revision"], json.dumps(job)))
        return job

    def events_all(self, limit=500):
        with self.connection() as c:
            rows = c.execute("SELECT job_id, at, message FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def add_event_if_missing(self, at, job_id, message):
        with self.connection() as c:
            if c.execute("SELECT 1 FROM events WHERE at=? AND message=? AND (job_id IS ? OR job_id=?)", (at, message, job_id, job_id)).fetchone():
                return False
            c.execute("INSERT INTO events(job_id,at,message) VALUES (?,?,?)", (job_id, at, message))
        return True

    def settings(self):
        saved = dict(self.get("settings", {}))
        for old in ("openai_project", "sheet_id", "google_email", "sheet_tab", "sheet_mapping", "sheet_header_row"):
            saved.pop(old, None)  # Settings from removed integrations (OpenAI, Google OAuth Sheets).
        if saved.get("provider") == "openai":  # OpenAI support was removed; Claude replaces it.
            saved.update(provider=DEFAULT_SETTINGS["provider"], model=DEFAULT_SETTINGS["model"])
        return {**DEFAULT_SETTINGS, **saved}

    def jobs(self):
        with self.connection() as c:
            rows = c.execute("SELECT data FROM jobs ORDER BY rowid DESC").fetchall()
        return [json.loads(r[0]) for r in rows]

    def job(self, jid):
        with self.connection() as c:
            row = c.execute("SELECT data FROM jobs WHERE id=?", (jid,)).fetchone()
        if not row:
            raise KeyError("Application not found")
        return json.loads(row[0])

    def add_pasted(self, text, url=""):
        """A job added from its description. Its link may be missing, or shared by several jobs (a general careers
        page), so the description is what identifies it. A listed job with that link that was never read is filled in."""
        mark = hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode()).hexdigest()[:12]
        if not url:
            return self._insert_job(PASTED + mark, "Unknown company")
        url = canonical_url(url)
        with self.connection() as c:
            old = c.execute("SELECT data FROM jobs WHERE url=?", (url,)).fetchone()
        old = json.loads(old[0]) if old else None
        if old and (old.get("fit_score") is not None or len(old.get("description") or "") >= 400):
            url += ("&" if "#" in url else "#") + "pasted=" + mark
        return self._insert_job(url)

    def add_job(self, url, exact=False):
        return self._insert_job(canonical_url(url, exact=exact))

    def _insert_job(self, url, company=""):
        with self.connection() as c:
            old = c.execute("SELECT data FROM jobs WHERE url=?", (url,)).fetchone()
            if old:
                return json.loads(old[0]), False
            job = {"id": str(uuid.uuid4()), "url": url, "revision": 1,
                   "company": company or urlsplit(url).hostname, "title": "Untitled opportunity",
                   "status": "new", "referral_status": "not_sought", "referral_url": "",
                   "referral_contact": "", "referral_notes": "", "review_notes": "",
                   "signin_method": "unknown", "account_email": "", "account_created": False,
                   "portal_url": "", "status_url": "", "requisition_id": "", "location": "",
                   "deadline": "", "posting_kind": "opening", "posting_status": "unverified", "posting_checked_at": "",
                   "fit_flags": [], "fit_acknowledged": False, "fit": None, "fit_score": None, "fit_decision": "",
                   "follow_ups": [], "followup_draft": None, "status_suggestion": None,
                   "created_at": now(), "updated_at": now(), "package": None, "approval": None,
                   "sync_status": "pending", "sync_error": "", "last_sync_at": None,
                   "error": "", "submitted_at": None, "confirmation": "", "description": "",
                   "mode": "", "action_required": None, "last_email": None, "company_id": None}
            job.update(number=self._next_number(c), number_claim=[0, now()])
            c.execute("INSERT INTO jobs VALUES (?,?,?,?)", (job["id"], url, 1, json.dumps(job)))
        return job, True

    @staticmethod
    def _next_number(c):
        """The next posting number. Numbers only go up: a deleted posting's number is never given to another one."""
        row = c.execute("SELECT value FROM kv WHERE key='job_seq'").fetchone()
        top = c.execute("SELECT MAX(json_extract(data, '$.number')) FROM jobs").fetchone()[0]
        number = max(json.loads(row[0]) if row else 0, top or 0) + 1
        c.execute("INSERT OR REPLACE INTO kv VALUES ('job_seq',?)", (json.dumps(number),))
        c.execute("INSERT OR REPLACE INTO kv_times VALUES ('job_seq',?)", (now(),))
        return number

    def number_jobs(self):
        """Every posting has a number of its own, oldest first. Two Macs adding jobs while apart can hand out the same
        one: whichever was numbered first keeps it and the other gets a new one. `number_claim` is [times renumbered,
        when], which is how both Macs settle on the same answer (see `same_number`)."""
        with self.connection() as c:
            jobs = [json.loads(r[0]) for r in c.execute("SELECT data FROM jobs").fetchall()]
            seen = set()
            for job in sorted(jobs, key=lambda j: (not j.get("number"), (j.get("number_claim") or [0, ""])[1] if j.get("number") else j.get("created_at") or "", j["id"])):
                if job.get("number") and job["number"] not in seen:
                    seen.add(job["number"])
                    continue
                times = job["number_claim"][0] + 1 if job.get("number") else 0
                job.update(number=self._next_number(c), number_claim=[times, now()])
                seen.add(job["number"])
                c.execute("UPDATE jobs SET data=? WHERE id=?", (json.dumps(job), job["id"]))

    def unescape_jobs(self):
        """Jobs read before titles were unescaped still say "R&amp;D". Only the wording shown changes, so nothing is
        invalidated and no edit time moves."""
        with self.connection() as c:
            for row in c.execute("SELECT id, data FROM jobs WHERE data LIKE '%&%;%'").fetchall():
                job = json.loads(row["data"])
                fixed = {k: html.unescape(job[k]) for k in ("title", "company", "location") if isinstance(job.get(k), str)}
                if any(job[k] != v for k, v in fixed.items()):
                    c.execute("UPDATE jobs SET data=? WHERE id=?", (json.dumps({**job, **fixed}), row["id"]))

    def keep_number(self, jid, kept):
        with self.connection() as c:
            c.execute("UPDATE jobs SET data=json_set(data, '$.number', ?, '$.number_claim', json(?)) WHERE id=?",
                      (kept["number"], json.dumps(kept["number_claim"]), jid))

    @staticmethod
    def same_number(mine, theirs):
        """The {number, number_claim} both Macs keep for one job: renumbered most often, then numbered first."""
        claims = [j for j in (mine, theirs) if j and j.get("number")]
        if not claims:
            return {}
        best = min(claims, key=lambda j: (-j["number_claim"][0], j["number_claim"][1], j["number"]))
        return {k: best[k] for k in ("number", "number_claim")}

    def update(self, jid, changes, *, invalidate=True, expected_revision=None):
        with self.connection() as c:
            row = c.execute("SELECT data FROM jobs WHERE id=?", (jid,)).fetchone()
            if not row:
                raise KeyError("Application not found")
            job = json.loads(row[0])
            if expected_revision is not None and expected_revision != job["revision"]:
                raise ValueError("This application changed. Refresh and review the latest version.")
            if invalidate:
                job["approval"] = None
                if job["status"] in {"approved", "ready"}:
                    job["status"] = "needs_attention"
            job.update(changes)
            job["revision"] += 1
            job["updated_at"] = now()
            if not set(changes).issubset({"sync_status", "sync_error", "last_sync_at"}):
                job["sync_status"] = "pending"
            c.execute("UPDATE jobs SET revision=?,data=? WHERE id=?", (job["revision"], json.dumps(job), jid))
        return job

    def delete_job(self, jid, tombstone=True):
        """Remove a job and its log lines. A tombstone makes the deletion reach your other Macs."""
        with self.connection() as c:
            c.execute("DELETE FROM jobs WHERE id=?", (jid,))
            c.execute("DELETE FROM events WHERE job_id=?", (jid,))
        if tombstone:
            self.set("tombstones", {**self.get("tombstones", {}), jid: now()})

    def event(self, jid, message):
        with self.connection() as c:
            c.execute("INSERT INTO events(job_id,at,message) VALUES (?,?,?)", (jid, now(), message))

    def events(self, jid=None):
        with self.connection() as c:
            rows = c.execute("SELECT * FROM events WHERE (? IS NULL OR job_id=?) ORDER BY id DESC LIMIT 100",
                             (jid, jid)).fetchall()
        return [dict(r) for r in rows]

    def save_document(self, doc):
        with self.connection() as c:
            c.execute("INSERT OR REPLACE INTO documents VALUES (?,?)", (doc["id"], json.dumps(doc)))

    def documents(self, with_text=True):
        """`with_text=False` leaves the extracted text (up to 100k characters per upload) in the database."""
        column = "data" if with_text else "json_remove(data, '$.text')"
        with self.connection() as c:
            rows = c.execute(f"SELECT {column} FROM documents ORDER BY rowid DESC").fetchall()
        return [json.loads(r[0]) for r in rows]

    def document(self, did):
        with self.connection() as c:
            row = c.execute("SELECT data FROM documents WHERE id=?", (did,)).fetchone()
        return json.loads(row[0]) if row else None

    def delete_document(self, did):
        with self.connection() as c:
            c.execute("DELETE FROM documents WHERE id=?", (did,))

    def document_by_kind(self, kind):
        """The most recent upload of one kind (latex, resume, transcript, cover_template), or None."""
        return next((d for d in self.documents() if d["kind"] == kind), None)

    def recover(self):
        for job in self.jobs():
            if not job.get("company_id"):
                self.link_job_company(job["id"])
            if job["status"] == "submitting":
                self.update(job["id"], {"status": "uncertain", "error": "Interrupted during submission. Check the portal before retrying."})
            elif job["status"] == "preparing" and (job.get("undecided") or job.get("kept")):  # simple view: nothing was open in a browser
                self.update(job["id"], {"status": "saved" if job.get("kept") else "new", "error": "Interrupted. Try again."})
            elif job["status"] in {"preparing", "approved", "ready"}:
                self.update(job["id"], {"status": "needs_attention", "error": "Browser session restarted. Resume preparation to verify the form."})


SIGNIN_CHOICES = {"No account needed / I don't have one": "none", "Sign in with Google": "google", "Email and password": "email_password",
                  "Sign in with Apple": "apple", "Other / not sure": "other"}
SHARED_ATS_HOSTS = ("greenhouse.io", "lever.co", "myworkdayjobs.com", "icims.com", "ashbyhq.com", "smartrecruiters.com",
                    "taleo.net", "workable.com", "jobvite.com", "bamboohr.com", "successfactors.com", "applytojob.com")
PORTALS = {"greenhouse": "greenhouse", "lever.co": "lever", "myworkday": "workday", "icims": "icims", "ashbyhq": "ashby",
           "smartrecruiters": "smartrecruiters", "taleo": "taleo", "workable": "workable", "jobvite": "jobvite",
           "bamboohr": "bamboohr", "successfactors": "successfactors"}


def portal_from_url(url):
    host = (urlsplit(url).hostname or "").lower()
    return next((v for k, v in PORTALS.items() if k in host), "other")


def ats_slug(url):
    """The company part of a shared ATS link, e.g. job-boards.greenhouse.io/andurilindustries -> andurilindustries."""
    parts = [p for p in urlsplit(url).path.split("/") if p]
    host = urlsplit(url).hostname or ""
    if "myworkdayjobs" in host or "icims" in host or "successfactors" in host:
        return host.split(".")[0]
    return parts[0] if parts and parts[0] not in {"jobs", "job", "careers", "o", "en-us", "en"} else (parts[1] if len(parts) > 1 else host)


def normalize_company(name):
    text = re.sub(r"[^a-z0-9 ]+", " ", str(name or "").lower())
    text = re.sub(r"\b(corporation|corp|incorporated|inc|llc|ltd|limited|co|company|industries|holdings|group|plc|technologies|technology)\b", " ", text)
    return re.sub(r"\s+", "", text).strip()


def package_hash(job):
    return digest({"url": job["url"], "package": job["package"], "referral_url": job["referral_url"]})


# Where an application you already sent stands. `applied` is still waiting for an answer.
OUTCOMES = {"interview", "offer", "rejected", "withdrawn"}
SENT = {"submitted", "applied"} | OUTCOMES


def submission_block(job):
    if job["status"] in SENT:
        return "This application is already submitted."
    if job["referral_status"] == "pending":
        return "Pending referral: release the hold before submitting."
    if job.get("fit_flags") and not job.get("fit_acknowledged"):
        return "Review the fit concerns first."
    p = job.get("package") or {}
    if not p or not p.get("form_ready"):
        return "Prepare and verify the final application form first."
    if p.get("unresolved"):
        return "Resolve the outstanding application questions first."
    if not p.get("visual_reviewed"):
        return "Review the exact resume PDF and confirm its layout."
    if job["status"] not in {"ready", "approved"}:
        return "This application is not ready for submission."
    return None
