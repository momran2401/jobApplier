<p align="center">
  <img src="frontend/public/favicon.svg" width="72" height="72" alt="JobApplier logo">
</p>
<h1 align="center">JobApplier</h1>
<p align="center">A personal job-application assistant that runs on your Mac.</p>

## Description

JobApplier keeps one master profile about you, reads job postings you give it, tailors your resume's skills
section to each role (one page, always), drafts cover letters when a posting asks for one, fills application
forms in its own Chrome window, and submits only after you approve. It tracks every application in a Google
Sheet, watches your inbox for employer replies, and builds a networking list with evidence-backed first-message drafts you send yourself.

Everything stays local: your data in `data/`, passwords and the sheet link in your Mac's Keychain. The AI runs
through your ChatGPT Plus login (Codex), your Claude plan login (Claude Code), your Google login (Gemini, through the Antigravity CLI), a Claude API key, or a local model with Ollama.

## Install

Requires macOS and Python 3.11+. The launcher downloads a project-local Node.js runtime and browser automation
runtime on first start, so it does not require Homebrew or a system-wide Node installation. [Tectonic](https://tectonic-typesetting.github.io)
is required for LaTeX resumes (`brew install tectonic`). Optional: [Ollama](https://ollama.com) for the local fallback model,
[Codex CLI](https://github.com/openai/codex) for the ChatGPT login (`brew install codex && codex login`).

```bash
git clone https://github.com/momran2401/jobapplier.git JobApplier && cd JobApplier
mkdir -p "$HOME/.local/bin"
ln -sfn "$PWD/bin/jobapplier" "$HOME/.local/bin/jobapplier"
```

If `jobapplier` is not found afterwards, add this line to `~/.zprofile`, open a new terminal, and run it again:

```bash
export PATH="$HOME/.local/bin:$PATH"
```

## Run

```bash
jobapplier
```

Opens http://127.0.0.1:8765. `jobapplier stop` stops it. Keep the server private to this machine.

## Two views

The app opens in the **new view**: paste one link or a list, and each job gets a 1 to 5 match score and an ATS
keyword percentage. Open a job and choose **Apply** or **Don't apply**. Apply saves it and offers **Tailor my resume**
(always one page when your master is, with every reworded bullet shown and reversible) and **Generate cover letter**. You apply on the
company's site and click **Mark as applied**. If a site blocks reading, choose **Description** and
paste the text instead; the link is optional. A job whose page was misread also has a box for pasting the real description.

**New postings** lists fresh Summer 2027 internships from the job boards of companies you track and the SimplifyJobs list, with where each date came
from. A free screen ranks them by how well they match your profile, and your AI checks only the best few each day
(5 unless you change it). Settings can scan every day with the app closed and email you the ones that score 4 or higher. See [the manual](docs/MANUAL.md#10-new-postings).

Under **Applied**, each job has a status you can change: Waiting, Interview, Offer, Rejected or Withdrawn. The buttons above the list filter by it,
and the tracker sheet gets the same status.

**Sort by** puts To decide, Saved and Applied in order of match score, ATS keywords, company, job title or date added. To decide and Saved can also
sort by deadline, and Applied by date applied or status. Each list remembers its own choice.

Every posting has its own number (#12), which never changes or gets reused when you delete one. Search for it to jump to the job. The tailored
resume saves as `First Last - Company-12.pdf`.

Before the first tailoring you see the posting's keywords: the ones in your profile are already picked, and you can click any others you have, so
one run is enough. The skills listed under Settings → Resume (Python, C/C++, MATLAB, Linux, Git) are never cut, and what is left of a line goes to
other skills from your own resume.

**The match score** is computed, not guessed. The posting becomes one checklist, every AI you ticked judges you against that same list, and a fixed
formula turns the verdicts into the score. Scoring again gives the same number unless your profile or the posting changed, or an AI that had not
answered now does. If an AI refuses your account, **Reconnect** in Settings opens its sign-in.

**Projects** on the resume change with the job. Keep every project you might show under `## Project Bank` in your
profile: a `###` heading, `Dates`, `Tech`, `Best for`, an optional `Link`, and your bullets. Tailoring picks the 2 or 3
projects and the bullets that fit the posting, in your words, and puts them in the `PROJECTS` section of your LaTeX.
Tick others on the job's **Projects** panel to swap them, or ask for it under **Change something**.

Posting keywords that your profile has always go on the tailored resume, if they fit on one page. Under **Posting keywords**,
click any that are missing to add them; one your profile doesn't have is saved there too, since you are saying you have it.
Use the **Change something** box for anything else, in your own words.

The **classic view** keeps everything else: form filling, autonomous mode, tracker, companies, networking and all
settings. Switch under **Settings > View**; both use the same data.

## Quick guide (classic view)

1. **Profile** — upload your resume PDF, LaTeX source, LinkedIn export and transcript, click **Add to profile**
   on each, review what the assistant proposes, append. Edit the text directly to correct anything. Tick
   **Verified** when it's right.
2. **Settings** — pick the AI provider; set the LaTeX main file and skills markers; connect the tracker sheet
   (paste the provided script into a Google Sheet once).
3. **AI Applier** — click **Add job links** and choose a mode per batch:
   - **Advisor**: tailored skills (Overleaf text + PDF), cover letter, likely questions. You apply yourself.
   - **AI Applier**: fills the form and stops at Review. You approve; it submits.
   - **Autonomous**: submits without review; parks anything uncertain for you. Skills only, daily cap.
   Every tailored resume gets a **Match** report: requirement coverage, plus (opt-in) HackerRank's intern-triage rubric.
   Every job has a **Cover letter** tab with a Generate button.
4. **Questions** on the Dashboard — answer what the assistant can't infer (sign-in method per company,
   eligibility questions). Answers are saved to your profile and reused.
5. **Tracker** mode — **Log application** for jobs you applied to yourself; the mail icon checks your inbox
   for replies and flags what needs action.
6. **Networking** — import your LinkedIn Connections.csv (people you know then show beside each job) or paste profile links, research people with a source
   behind every claim, and get first-message drafts (one real question, no pitch) that you review and send yourself.

The full guide is in [docs/USER_GUIDE.md](docs/USER_GUIDE.md). Tests: `.venv/bin/python -m pytest -q`.

## Disclaimer

Copyright © 2026 Mustafa Omran. All rights reserved. Personal software, provided as is, without warranty of
any kind. You are responsible for every application it submits on your behalf and for complying with the terms
of the job portals, LinkedIn, Google, OpenAI and Anthropic services you connect to it. It never invents
qualifications; check its output before you rely on it.

## Manual

The complete manual, screen by screen, is [docs/MANUAL.md](docs/MANUAL.md).
