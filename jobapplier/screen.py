"""The free first screen: how likely a new posting is to score well, from plain rules on its text. No AI.

It looks for skills that say something about fit (SDR and PCB design count more than Python) and counts only those your
profile mentions, so it follows your profile when that changes. It ranks postings and gives its reasons; it hides nothing.
Checked against 126 postings the AI had scored, 4 or more went to 77% of its "high" ones, 63% of "medium" and 41% of
"low". That makes it a way to choose what the AI reads first, not a verdict."""
import re

from . import profile as profilemod
from .store import digest

HIGH, MEDIUM = 6, 2
TITLE_POINTS = {1: 3, 2: 1}  # by field rank: a "Firmware Intern" with a two-line description is still a firmware job
RULES = 1  # raise it when the patterns change, so postings are read again

SKILLS = [(name, weight, re.compile(pattern, re.I)) for name, weight, pattern in [
    ("SDR", 3, r"software[- ]defined radios?|\bsdrs?\b|gnu ?radio"),
    ("RF", 3, r"\brf\b|radio[- ]frequency|antennas?|\brfic\b|microwave|spectrum analy[sz]\w*|network analy[sz]ers?"),
    ("signal processing", 3, r"signal processing|\bdsp\b|modulation|demodulat\w*|\bfft\b"),
    ("wireless", 2, r"\b5g\b|\blte\b|wireless|\bwi-?fi\b|bluetooth|\bble\b"),
    ("embedded systems", 3, r"embedded"),
    ("firmware", 3, r"firmware|bare[- ]metal|bootloaders?"),
    ("microcontrollers", 3, r"micro-?controllers?|\bmcus?\b|\besp32\b|\bstm32\b|\barduino\b|cortex"),
    ("real-time systems", 2, r"\brtos\b|freertos|real[- ]time (operating )?systems?"),
    ("I2C, SPI, UART", 3, r"\bi[2²]c\b|\bspi\b|\buart\b|\bcan bus\b|\bserial (protocols?|communication)"),
    ("PCB design", 3, r"\bpcbs?\b|\bpcbas?\b|printed circuit|schematics?|altium|kicad"),
    ("circuits", 2, r"circuits?\b|analog|mixed[- ]signal|\bspice\b"),
    ("lab equipment", 2, r"oscilloscopes?|logic analy[sz]ers?|multimeters?|lab equipment|test equipment|signal generators?|bench ?top"),
    ("soldering", 2, r"solder\w*"),
    ("FPGA", 2, r"\bfpgas?\b|verilog|\bvhdl\b"),
    ("sensors", 2, r"\bsensors?\b|\bimus?\b|lidar"),
    ("motor control", 2, r"motor (control|driver)s?|actuators?|\bpid\b|servos?"),
    ("drones", 3, r"\buavs?\b|\buas\b|drones?|unmanned|autopilots?|ardupilot|\bpx4\b"),
    ("flight testing", 2, r"flight test(s|ing)?\b"),
    ("avionics", 2, r"avionics"),
    ("robotics", 2, r"robot\w*"),
    ("hardware testing", 2, r"hardware[- ]in[- ]the[- ]loop|\bhil\b|test (fixtures?|benches|stands?|automation)|hardware test\w*|bring[- ]?up|calibration"),
    ("C and C++", 2, r"\bc\+\+|\bembedded c\b|\bc (programming|language)|\bc,\s"),
    ("Python", 1, r"\bpython\b"),
    ("MATLAB", 1, r"\bmatlab\b|simulink"),
    ("Linux", 1, r"\blinux\b"),
    ("Git", 1, r"\bgit\b|github|gitlab"),
    ("CAD", 1, r"\bcad\b|solidworks|fusion 360"),
    ("system integration", 1, r"systems? integration"),
    ("computer vision", 1, r"computer vision|opencv|image processing"),
    ("path planning", 1, r"path planning|motion planning|\bslam\b"),
    ("computer architecture", 1, r"computer architecture|memory management"),
    ("networking", 1, r"\btcp/?ip\b|sockets?\b|networking protocols?"),
    ("web services", 1, r"\bfastapi\b|\brest(ful)? apis?\b|websockets?"),
    ("JavaScript", 1, r"javascript|typescript"),
    ("Java", 1, r"\bjava\b"),
    ("machine learning", 1, r"machine learning|pytorch|deep learning"),
    ("SQL", 1, r"\bsql\b|databases?"),
]]
WEIGHT = {name: weight for name, weight, _ in SKILLS}

# ---- graduation ----
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
SEASONS = {"spring": (4, 6), "summer": (6, 8), "fall": (11, 12), "autumn": (11, 12), "winter": (11, 12)}
WHEN = re.compile(r"\b(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?|(spring|summer|fall|autumn|winter))?(?:\s*(?:of|,)?\s*)(20[2-3]\d)\b", re.I)
GRADUATING = re.compile(r"\bgraduat(?:ing|ion)\b|\bgraduate (?:in|by|between|before|after|no|on|from)\b|\bclass of\b|\bdegree (?:completion|conferral)\b", re.I)


def graduation(profile_text):
    """(year, month) you graduate, from the profile's Identity section, else None."""
    m = WHEN.search(str(profilemod.answer_bank(profile_text).get("identity.graduation", "")))
    return (int(m[3]), MONTHS.get((m[1] or "may").lower(), 5)) if m else None


def span(m):
    """A date in a posting as (first, last) month numbers, one month wide on each side for wording like "May/June"."""
    first, last = (MONTHS[m[1].lower()],) * 2 if m[1] else SEASONS[m[2].lower()] if m[2] else (1, 12)
    return int(m[3]) * 12 + first - 1, int(m[3]) * 12 + last + 1


def graduation_conflict(text, when):
    """The posting's own words when every graduation date it asks for leaves yours out, else "". Unclear wording is no conflict."""
    if not when:
        return ""
    mine, conflict = when[0] * 12 + when[1], ""
    for sentence in re.split(r"(?<=[A-Za-z0-9)])[.;](?=\s|$)|\n+", str(text or "")):
        start = GRADUATING.search(sentence)
        near = sentence[max(0, start.start() - 60):start.end() + 140] if start else ""
        dates = [span(m) for m in WHEN.finditer(near)]
        if not dates or "?" in sentence:  # a question on the application form is not a rule
            continue
        low, high = min(d[0] for d in dates), max(d[1] for d in dates)
        words = near.lower()
        latest = re.search(r"no later than|or (earlier|before|sooner)|\bby\b|\bbefore\b|prior to|on or before", words)
        earliest = re.search(r"no (earlier|sooner) than|or (later|after|beyond)|\bafter\b|\bbeyond\b|onwards?|(?<!no )later than|\bfrom\b(?!.*\b(to|through|until)\b)", words)
        if re.search(r"\bnot\b[^,]*\b(before|by|prior to)\b", words):  # "not graduating before December 2027"
            earliest, latest = True, None
        if len(dates) == 1 and earliest:
            high = 9999 * 12
        if len(dates) == 1 and latest:
            low = 0
        if low <= mine <= high:
            return ""
        conflict = conflict or re.sub(r"\s+", " ", near).strip()[:160]
    return conflict


# ---- the screen ----
class Screen:
    """Your side of the comparison, taken from the profile once per scan."""
    def __init__(self, profile_text):
        self.skills = [(name, pattern) for name, _, pattern in SKILLS if pattern.search(profile_text or "")]
        self.graduates = graduation(profile_text or "")
        self.version = digest([RULES, [name for name, _ in self.skills], self.graduates])[:12]

    def read(self, title, text):
        """What to keep about a posting once its text was read. The text itself is not kept."""
        whole = f"{title}\n{text}"
        return {"skills": [name for name, pattern in self.skills if pattern.search(whole)],
                "graduation": graduation_conflict(whole, self.graduates), "screened": self.version}

    def rate(self, entry, rank):
        """{"level", "points", "skills", "title_only"} for a stored entry; `rank` is its field's rank from postings.verdict."""
        read = "skills" in entry
        skills = entry["skills"] if read else [name for name, pattern in self.skills if pattern.search(entry.get("title") or "")]
        skills = sorted(skills, key=lambda s: -WEIGHT.get(s, 0))
        points = sum(WEIGHT.get(s, 0) for s in skills) + TITLE_POINTS.get(rank, 0)
        level = "high" if points >= HIGH else "medium" if points >= MEDIUM or not read else "low"
        if not read and level == "high":
            level = "medium"  # a title alone is never enough for "high"
        if {"citizenship", "clearance"} & set(entry.get("requires") or []) or entry.get("graduation"):
            level = "low"
        return {"level": level, "points": points, "skills": skills, "title_only": not read, "graduation": entry.get("graduation") or ""}
