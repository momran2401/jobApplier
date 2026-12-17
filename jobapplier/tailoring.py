"""Tailoring for the simple view: pick the skills, reword the experience bullets, count the posting's keywords.

An ATS ranks resumes by the posting's own words, and then a person reads the page. So the keywords are the
posting's exact terms, a term only goes in when the profile backs it up, and every reworded bullet has to pass the
checks below or the original stays. The model proposes; this file decides."""
import difflib
import re
import unicodedata

from . import voice
from .documents import bullet_tex, bullet_text, plain_ascii
from .factcheck import check as fact_check

MAX_SKILLS, MAX_CATEGORIES, MAX_KEYWORDS = 30, 4, 20
GROWTH = 4  # characters a bullet may gain: the page is full, so a longer bullet costs a line of skills
LOWERCASE_NAMES = {"pytest", "npm", "numpy", "pandas", "git", "bash", "iOS"}

KEYWORDS_RULE = """keywords: the 8 to 20 hard terms a recruiter would search for with this posting: tools, languages, methods,
  hardware, domain terms, certifications. Copy each one exactly as the posting spells it, in its shortest
  searchable form ("RTL", not "high-performance RTL"; "oscilloscopes", not "experience with oscilloscopes"), 1 to 3
  words, most important first. No filler such as "hardware", "testing" or "data analysis" on its own. No soft skills, no degree or year requirements, no benefits, no company or product names."""

RESUME_TASK = """Tailor this resume to the job. It must stay on one page. Return JSON:
""" + KEYWORDS_RULE + """
categories: array of {name, items} for the TECHNICAL SKILLS section: exactly 4 categories, each with 5 to 8
  items that fit on one line (under 90 characters with its name). Pick only what matters for this posting, most relevant category and item first (the last items are cut if
  the page runs over). Use the posting's spelling when the profile supports the same skill. Short names such as
  "Python" or "PCB design", never sentences. `usable_keywords` are posting terms the profile backs up and the resume
  is missing: include each one that is a real skill, in the posting's spelling, or work it into a bullet. Only skills the profile states. No spoken languages.
bullets: array of {id, proposed, reason} for the experience bullets worth rewording for this job, usually 3 to 6 of
  them. Leave out bullets that are already good. Rules for `proposed`:
  - Same facts, same numbers, same scope. Reorder or reword so the part this employer cares about comes first, and
    use the posting's term where the bullet already describes that thing. Never add a tool, result, number or
    responsibility that the bullet or the profile does not state.
  - No longer than the original.
  - Keep every <<n:label>> marker exactly as it is, once.
  - Start with a plain verb for what was done (built, tested, wrote, measured, designed). Say the concrete thing.
  reason: under 12 words, why this helps for this job.
tailoring_summary: one plain sentence on what you emphasized for this job. Do not mention these rules.
Write like a real person describing their own work to a smart friend: clear, direct, professional. No buzzwords, no
corporate jargon, no em dashes, nothing that sounds like a press release. Never use spearheaded, leveraged,
utilized, cross-functional, robust, seamless, cutting-edge or similar words."""

RESUME_WORDS = re.compile(r"\b(spearhead\w*|cross-functional\w*|utiliz\w+|orchestrat\w+|championed|synerg\w*|best-in-class|world-class|"
                          r"responsible for|robust|comprehensive|innovative|dynamic|impactful|passionate|streamlin\w+)\b", re.I)


def flat(text):
    """Lowercase, ligatures undone, whitespace collapsed: what a parser compares."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(text or "")).lower().replace("’", "'"))


def stated(term, text):
    """The term itself (or its plural or singular) is in the text, on word boundaries. No synonyms: this decides
    what may be claimed, and most trackers match the literal word."""
    term, text = flat(term).strip(), flat(text)
    if not term:
        return False
    forms = {term, term[:-1]} if term.endswith("s") and len(term) > 4 else {term, term + "s"}
    forms |= {f.replace("-", " ") for f in forms}
    text2 = text.replace("-", " ")
    return any(re.search(r"(?<![a-z0-9+#])" + re.escape(f) + r"(?![a-z0-9+#])", t) for f in forms for t in (text, text2))


def supported(skill, profile):
    """The profile says it: as written, or each half of "C/C++" or "Linux/UNIX"."""
    if stated(skill, profile):
        return True
    bare = re.sub(r"\s*\([^)]*\)", "", skill).strip()
    if bare != skill and stated(bare, profile):
        return True
    parts = [p.strip() for p in bare.split("/") if p.strip()]
    return len(parts) > 1 and all(stated(p, profile) for p in parts)


def clean_keywords(found, posting):
    """The model's keywords that really are in the posting, short, without repeats."""
    out = []
    for k in found if isinstance(found, list) else []:
        k = re.sub(r"\s+", " ", str(k)).strip(" .,;:")
        if isinstance(k, str) and 1 <= len(k.split()) <= 4 and stated(k, posting) and flat(k) not in {flat(x) for x in out}:
            out.append(k)
    return out[:MAX_KEYWORDS]


def ats(keywords, resume_text, profile=""):
    """Share of the posting's keywords the resume contains. `addable`: missing, but your profile has it.
    `gaps`: missing from both, so it is never added."""
    if not keywords:
        return None
    squeezed = re.sub(r"\s", "", flat(resume_text))  # PDF text can split a word at a kerning gap ("MA TLAB")
    hit = [k for k in keywords if stated(k, resume_text) or len(k) >= 5 and re.sub(r"\s", "", flat(k)) in squeezed]
    missing = [k for k in keywords if k not in hit]
    return {"percent": round(100 * len(hit) / len(keywords)), "found": hit, "total": len(keywords),
            "addable": [k for k in missing if supported(k, profile)], "gaps": [k for k in missing if not supported(k, profile)]}


def clean_categories(found, profile, keywords=()):
    """At most MAX_SKILLS skills the profile states, in the model's order but with the posting's keywords first, so
    they are the last to be cut. Returns (categories, skills left out)."""
    out, seen, refused = [], set(), []
    for c in (found if isinstance(found, list) else []):
        if not isinstance(c, dict) or not str(c.get("name") or "").strip() or len(out) == MAX_CATEGORIES:
            continue
        items = []
        for item in c.get("items") or []:
            item = plain_ascii(re.sub(r"\s+", " ", str(item)).strip(" .,;"))
            if item[:1].islower() and item not in LOWERCASE_NAMES:
                item = item[0].upper() + item[1:]
            if not item or flat(item) in seen:
                continue
            if len(item) > 40 or not supported(item, profile):
                refused.append(item)
                continue
            seen.add(flat(item))
            items.append(item)
        if items:
            items.sort(key=lambda i: not any(stated(k, i) for k in keywords))
            out.append({"name": str(c["name"]).strip(), "items": items})
    while sum(len(c["items"]) for c in out) > MAX_SKILLS:
        max(out, key=lambda c: len(c["items"]))["items"].pop()
    return out, refused


def bullet_problems(bullet, proposed, profile, keywords):
    """Why a reworded bullet cannot be used; empty when it can."""
    before, after = bullet_text(bullet["text"]), bullet_text(proposed)
    problems = []
    if bullet_tex(bullet, proposed) is None:
        problems.append("a <<n:label>> marker was changed")
    if len(after) > len(before) + GROWTH:
        problems.append(f"too long: {len(after)} characters, the limit is {len(before) + GROWTH}")
    if len(after) < len(before) * 0.5:
        problems.append("too much was cut")
    facts = fact_check(after, [profile, before])  # the posting is not a source: its numbers are not yours
    if facts["blocking"] or facts["warnings"]:
        problems.append("not in the profile: " + ", ".join(facts["blocking"] + facts["warnings"]))
    lost = [n for n in re.findall(r"\d[\d,.]*\+?", before) if n.rstrip(".,") not in after]
    if lost:
        problems.append("a number was dropped: " + ", ".join(lost))
    claimed = [k for k in keywords if stated(k, after) and not stated(k, before) and not supported(k, profile)]
    if claimed:
        problems.append("claims something the profile does not state: " + ", ".join(claimed))
    tone = [t for t in voice.check(after) if t not in voice.check(before)]
    tone += [f'"{m.group(0)}"' for m in RESUME_WORDS.finditer(after) if m.group(0).lower() not in before.lower()]
    if tone:
        problems.append("sounds machine-written: " + ", ".join(tone))
    return problems


def review_bullets(found, bullets, profile, keywords):
    """(usable changes, rejected ones with the reasons) from the model's proposals."""
    by_id, good, bad = {b["id"]: b for b in bullets}, [], []
    for item in found if isinstance(found, list) else []:
        bullet = by_id.pop(str(item.get("id")), None) if isinstance(item, dict) else None
        proposed = re.sub(r"\s+", " ", str((item or {}).get("proposed") or "")).strip() if bullet else ""
        if not proposed or difflib.SequenceMatcher(None, flat(proposed), flat(bullet["text"])).ratio() > 0.95:
            continue  # nothing really changed: a swapped verb is not worth a review
        problems = bullet_problems(bullet, proposed, profile, keywords)
        if problems:
            bad.append({"id": bullet["id"], "original": bullet["text"], "proposed": proposed, "problems": problems})
        else:
            good.append({"id": bullet["id"], "before": bullet_text(bullet["text"]), "after": bullet_text(proposed), "proposed": proposed,
                         "reason": str(item.get("reason") or "")[:160], "on": True})
    return good, bad


def edits_for(changes, bullets):
    """The switched-on changes as source edits."""
    by_id, out = {b["id"]: b for b in bullets}, []
    for c in changes or []:
        b = by_id.get(c["id"])
        tex = bullet_tex(b, c["proposed"]) if b and c.get("on") and bullet_text(b["text"]) == c["before"] else None
        if tex:
            out.append({"original": b["raw"], "proposed": tex})
    return out
