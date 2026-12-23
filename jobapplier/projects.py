"""The project bank: every project you might show, kept in the profile, with a few chosen for each job.

The bank is the profile's `## Project Bank` section, so it is edited, synced and versioned with everything else:

    ### Taco Rush
    - Dates: Nov 2026 - Dec 2026
    - Tech: C, TI MSPM0
    - Best for: embedded, firmware
    - Link: https://...            (optional)
    - Built ...                    (any other line is a bullet you wrote)

The AI only picks projects and which of their bullets to show. The words on the page are always yours."""
import re

from . import profile as profiledoc
from .documents import NEXT_SECTION, latex_escape

SECTION = "Project Bank"
MAX_PROJECTS, MAX_BULLETS, DEFAULT_BULLETS = 3, 3, 2
FIELDS = {"dates": "dates", "tech": "tech", "best for": "best_for", "link": "link"}
HEADING = re.compile(r"\\section\*?\{\s*(?:(?:selected|personal|engineering|technical)\s+)?projects\s*\}", re.I)
SAFE_LINK = re.compile(r"https?://[\w./?=&-]+")

PICK_RULE = """projects: array of {id, bullets} for the resume's PROJECTS section, chosen from `project_bank`: the 2 or 3 projects that
  best show what this posting asks for, most relevant first (the last is dropped if the page runs over). Leave out one
  that would look out of place for this employer, but always give at least 2 when the bank has them. `bullets`: the numbers of the 2 bullets of that
  project that matter most here, best first; 3 only for a project that is unusually close to the job."""


def bank(profile_text):
    """[{id, name, dates, tech, best_for, link, bullets}] in the order you keep them."""
    out = []
    for part in re.split(r"^###\s+", profiledoc.sections(profile_text).get(SECTION, ""), flags=re.M)[1:]:
        name, _, body = part.partition("\n")
        item = {"id": profiledoc.slug(name), "name": name.strip(), "dates": "", "tech": "", "best_for": "", "link": "", "bullets": []}
        for line in body.splitlines():
            line = re.sub(r"^\s*[-*]\s+", "", line).strip() if re.match(r"^\s*[-*]\s", line) else ""
            field = re.match(r"(dates|tech|best for|link)\s*:\s*(.*)$", line, re.I)
            if field:
                item[FIELDS[field.group(1).lower()]] = field.group(2).strip()
            elif line:
                item["bullets"].append(line)
        if item["id"] and item["bullets"] and item["id"] not in {p["id"] for p in out}:
            out.append(item)
    return out


def slot(source):
    """(start, end) of the resume's PROJECTS section, or None when it has none that can be replaced safely."""
    heading = HEADING.search(source or "")
    after = NEXT_SECTION.search(source, heading.end()) if heading else None
    if not after or source.count(heading.group(0)) != 1:
        return None
    return heading.end(), after.start()


def for_model(items):
    return [{"id": p["id"], "name": p["name"], "tech": p["tech"], "best_for": p["best_for"],
             "bullets": [f"{n}. {b}" for n, b in enumerate(p["bullets"], 1)]} for p in items]


def choose(found, items):
    """The whole bank as choices: the picked projects first and switched on, then the rest. Anything the AI got
    wrong (an unknown project, a bullet that isn't there) is ignored; no usable pick means your first two."""
    by_id, picked = {p["id"]: p for p in items}, []
    for f in found if isinstance(found, list) else []:
        project = by_id.pop(str(f.get("id")), None) if isinstance(f, dict) else None
        if project and len(picked) < MAX_PROJECTS:
            picked.append(_choice(project, f.get("bullets"), True))
    if not picked:
        picked = [_choice(p, None, True) for p in items[:2]]
    on = {c["id"] for c in picked}
    return picked + [_choice(p, None, False) for p in items if p["id"] not in on]


def _choice(project, numbers, on):
    valid = [n for n in dict.fromkeys(numbers if isinstance(numbers, list) else [])
             if type(n) is int and 1 <= n <= len(project["bullets"])][:MAX_BULLETS]
    return {"id": project["id"], "name": project["name"], "on": on,
            "bullets": valid or list(range(1, min(DEFAULT_BULLETS, len(project["bullets"])) + 1))}


def current(choices, items):
    """Earlier choices against the bank as it is now: deleted projects go, new ones are offered."""
    by_id = {p["id"]: p for p in items}
    kept = [_choice(by_id[c["id"]], c.get("bullets"), bool(c.get("on"))) for c in choices or [] if c.get("id") in by_id]
    return kept + [_choice(p, None, False) for p in items if p["id"] not in {c["id"] for c in kept}]


def switch(choices, on):
    """Your own ticks. One you just added goes after those already there."""
    order = [c for c in choices if c["on"] and c["id"] in on] + [c for c in choices if not c["on"] and c["id"] in on]
    return [{**c, "on": True} for c in order] + [{**c, "on": False} for c in choices if c["id"] not in on]


def entries(choices, items):
    """[(id, TeX)] of the switched-on projects, in the resume's own style. All text is escaped."""
    by_id, out = {p["id"]: p for p in items}, []
    for c in choices:
        p = by_id.get(c["id"])
        if not p or not c["on"]:
            continue
        name = f"\\textbf{{{latex_escape(p['name'])}}}"
        if SAFE_LINK.fullmatch(p["link"]):
            link = p["link"].replace("&", r"\&").replace("_", r"\_")
            name = f"\\href{{{link}}}{{{name}}}"
        tech = f" | \\textit{{{latex_escape(p['tech'])}}}" if p["tech"] else ""
        bullets = "\n\n".join("\\item " + latex_escape(p["bullets"][n - 1]) for n in c["bullets"])
        out.append((p["id"], f"{name}{tech}\\hfill {latex_escape(p['dates'])}\\par\n\\begin{{itemize}}\n{bullets}\n\\end{{itemize}}"))
    return out


def put(source, blocks):
    """The resume with exactly these entries in its PROJECTS section."""
    where = slot(source)
    if not where or not blocks:
        return source
    return source[:where[0]] + "\n\n" + "\n\\vspace{1pt}\n\n".join(blocks) + "\n\n" + source[where[1]:]
