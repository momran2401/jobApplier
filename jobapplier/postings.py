"""What the job feeds have in common: which posting a link is, when it was posted and who says so, and whether the
role fits (field, country, degree, term, work status). Plain rules on the feed's own text: no AI and no network."""
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from .store import ats_slug, canonical_url

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"

# Where a posting date came from, as shown in the app. An empty source means the date is unknown.
DATE_SOURCES = {"greenhouse": "Greenhouse, first published", "lever": "Lever, created", "ashby": "Ashby, published",
                "simplify": "Simplify, listed"}


# ---- identity ----
def on(host, domain):
    return host == domain or host.endswith("." + domain)


def posting_id(url):
    """One ID per posting, whichever link leads to it: the job board's own number where there is one, else the
    cleaned link. '' when the link is not a web address."""
    try:
        p = urlsplit(str(url or "").strip())
        host, query = (p.hostname or "").lower(), parse_qs(p.query)
        if not host or p.scheme not in {"http", "https"}:
            return ""
        path = p.path.rstrip("/")
        gh = query.get("gh_jid") or (query.get("token") if on(host, "greenhouse.io") else None)
        found = re.search(r"/jobs/(\d+)", path) if on(host, "greenhouse.io") else None
        if found or (gh and gh[0].isdigit()):
            return "greenhouse:" + (found[1] if found else gh[0])
        if on(host, "lever.co") and (found := re.search(UUID, path, re.I)):
            return "lever:" + found[0].lower()
        ashby = re.search(UUID, path if on(host, "ashbyhq.com") else (query.get("ashby_jid") or [""])[0], re.I)
        if ashby:
            return "ashby:" + ashby[0].lower()
        if on(host, "myworkdayjobs.com"):
            # .../job/Austin-TX/Firmware-Intern_JR123-1/apply: the same opening can sit on several of a company's sites.
            for part in reversed(path.split("/")):
                found = re.search(r"_([A-Za-z0-9-]*\d[A-Za-z0-9-]*)$", part)
                if found:  # the trailing -1 only numbers the copies
                    return f"workday:{host.split('.')[0]}:" + re.sub(r"(?<=\d)-\d{1,2}$", "", found[1].lower())
        c = urlsplit(canonical_url(url))
        return "url:" + c.netloc.removeprefix("www.") + c.path + ("?" + c.query if c.query else "") + ("#" + c.fragment if c.fragment else "")
    except ValueError:
        return ""


def clean_link(url):
    """The link to keep: without tracking, and without the /apply step on boards where the ID is in the path."""
    p = urlsplit(url.strip())
    host = (p.hostname or "").lower()
    direct = (on(host, "greenhouse.io") and re.search(r"/jobs/\d+", p.path)) or \
        ((on(host, "lever.co") or on(host, "ashbyhq.com")) and re.search(UUID, p.path, re.I))
    if direct:
        return re.sub(r"/(apply|application)$", "", url.strip().split("?")[0].split("#")[0].rstrip("/"))
    return canonical_url(url)


def board_of(url):
    """(portal, slug) of the public job board a link belongs to, else None."""
    p = urlsplit(url or "")
    host = (p.hostname or "").lower()
    for portal, domain in (("greenhouse", "greenhouse.io"), ("lever", "lever.co"), ("ashby", "ashbyhq.com")):
        if on(host, domain):
            slug = (parse_qs(p.query).get("for") or [""])[0] or ats_slug(url)
            if not re.fullmatch(r"[\w.%-]+", slug) or slug in {"embed", host}:
                return None
            return portal, ("eu:" if ".eu." in host else "") + slug
    return None


# ---- dates ----
def posted(value, source):
    """{"posted_at", "date_source"} from a feed's own date (ISO text, or seconds/milliseconds since 1970). A date
    that is missing, unreadable or in the future is unknown: both are empty, never a guess."""
    unknown = {"posted_at": "", "date_source": ""}
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            at = datetime.fromtimestamp(value / 1000 if value > 1e11 else value, timezone.utc)
        elif isinstance(value, str) and value.strip():
            at = datetime.fromisoformat(value.strip())
            at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        else:
            return unknown
        at = at.astimezone(timezone.utc)
    except (ValueError, OverflowError, OSError):
        return unknown
    if at > datetime.now(timezone.utc) + timedelta(days=1):
        return unknown
    return {"posted_at": at.isoformat(), "date_source": source}


def age_hours(entry, at=None):
    """Hours since the posting date, or None when it is unknown."""
    if not entry.get("posted_at") or not entry.get("date_source"):
        return None
    return ((at or datetime.now(timezone.utc)) - datetime.fromisoformat(entry["posted_at"])).total_seconds() / 3600


# ---- keywords ----
def matches(title, keywords):
    """Whole words only: "intern" finds "Intern" and "Interns", not "Internal" or "International". "New
    grad" also finds "New Graduate"."""
    words = [w.strip().lower() for w in re.split(r"[,\n]", keywords or "") if w.strip()]
    return not words or any(re.search(r"(?<![a-z0-9])" + r"[\s-]*".join("grad(uate)?" if x == "grad" else re.escape(x) for x in re.split(r"[\s-]+", w) if x) + r"s?(?![a-z0-9])",
                                      str(title or "").lower()) for w in words)


# ---- field ----
FIELDS = [  # (label, rank, pattern): rank 1 is listed above 2 and 3 on the same day
    ("Firmware", 1, r"firmware"),
    ("Embedded", 1, r"embedded|micro-?controllers?|\brtos\b|\bbsp\b|device drivers?"),
    ("RF", 1, r"\brf\b|\brfic\b|radio|antennas?|microwave|radar|mm-?wave|wireless|electromagnetics?|signal processing|\bdsp\b"),
    ("Avionics", 1, r"avionics|flight (software|computers?|controls?)|\bgnc\b|guidance,? navigation"),
    ("Hardware", 1, r"hardware|\bfpgas?\b|\basics?\b|\brtl\b|\bvlsi\b|silicon|\bsoc\b|\bpcba?s?\b|circuits?|analog|mixed[ -]signal|"
                    r"digital design|design verification|physical design|design for test|\bdft\b|\bic\b|semiconductors?|photonics?|chip design"),
    ("Electrical", 1, r"electrical|electro-?mechanical|electronics?|\bece\b|computer engineer(ing)?|power systems"),
    ("Robotics", 2, r"robot\w*|autonomy|autonomous|mechatronics?|controls? (systems? )?engineer\w*|perception"),
    ("Software", 3, r"software|\bswe\b|\bsde\b|back[- ]?end|front[- ]?end|full[- ]?stack|(web|mobile|ios|android|application|game) (engineer|develop)\w*|"
                    r"dev-?ops|site reliability|\bsre\b|computer science|programmer|(platform|infrastructure|systems|cloud|network) (software )?engineer\w*"),
]
FIELDS = [(name, rank, re.compile(p, re.I)) for name, rank, p in FIELDS]
NOT_ENGINEERING = re.compile(r"\b(product|program|project|account|category|marketing) manage\w*|\bsales\b|\bproduct design|\bux\b|\bui/ux\b|\brecruit(er|ing)\b|"
                             r"technical writ\w*|\bcommodity\b", re.I)
BUSINESS = re.compile(r"marketing|account(ant|ing)|\blegal\b|counsel|financ\w*|human resources|\bhr\b|business (development|operations|analyst)|"
                      r"supply chain|procurement|\bbuyer\b|communications? (intern|specialist)|\bpolicy\b|\bpeople\b", re.I)
OTHER_ENGINEERING = re.compile(r"mechanical|civil|chemical|structural|manufacturing|industrial|environmental|\bprocess\b|materials|biomedical|"
                               r"quality|facilities|construction|nuclear|propulsion|aerodynamic", re.I)
BUILDS = re.compile(r"engineer|develop|software|firmware|design verification", re.I)


def field_of(title, category=""):
    """(field, rank) for a title, or ("", 0) when it is outside your fields. `category` is Simplify's own label, used
    when the title alone does not say."""
    title = str(title or "")
    if NOT_ENGINEERING.search(title) or (BUSINESS.search(title) and not BUILDS.search(title)):
        return "", 0
    for name, rank, pattern in FIELDS:
        if pattern.search(title):
            return name, 2 if name == "Software" and category == "Hardware" else rank
    if OTHER_ENGINEERING.search(title):
        return "", 0
    if category == "Hardware":
        return "Hardware", 2
    return ("Software", 3) if category in {"Software", "Software Engineering"} else ("", 0)


# ---- kind and term ----
INTERN = re.compile(r"\bintern(s|ships?)?\b|\bco[- ]?ops?\b|\bstudents?\b", re.I)
SEASON = r"(spring|summer|fall|autumn|winter)"


def is_internship(title):
    return bool(INTERN.search(str(title or "")))


def right_term(title, year="2027"):
    """False when the title names only other terms ("Fall 2026", "Spring 2027"). No term named is fine."""
    t = re.sub(r"(class of|graduat\w*( in| by)?)\s+(\w+\s+)?20\d\d", " ", str(title or "").lower())
    years = set(re.findall(r"\b(20[2-3]\d)\b", t))
    seasons = set(re.findall(r"\b" + SEASON + r"\b(?=[\s,/&()-]*(?:20\d\d|intern|co-?op|semester|term|spring|summer|fall|autumn|winter|$))", t))
    seasons |= set(re.findall(r"\b20\d\d[\s,-]*" + SEASON + r"\b", t))
    return (not years or year in years) and (not seasons or "summer" in seasons)


# ---- country ----
STATES = ("Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|"
          "Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|"
          "New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|"
          "Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming|District of Columbia|Puerto Rico")
ABBR = ("AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|IA|ID|IL|IN|KS|KY|LA|MA|MD|ME|MI|MN|MO|MS|MT|NC|ND|NE|NH|NJ|NM|NV|NY|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VA|VT|"
        "WA|WI|WV|WY|DC|PR")
US_WORD = re.compile(r"\bUSA?\b|\bU\.S\.|\bUnited States\b|\bNYC\b|\bSF\b")
US_STATE = re.compile(rf"\b({STATES})\b|(?:^|,\s*|\s-\s*)({ABBR})\b(?!\w)")
US_CITY = re.compile(r"\b(San Francisco|Bay Area|Los Angeles|San Diego|San Jose|Palo Alto|Mountain View|Sunnyvale|Santa Clara|Seattle|Austin|Dallas|Houston|"
                     r"Boston|Chicago|Denver|Boulder|Atlanta|Phoenix|Pittsburgh|Philadelphia|Portland|Hawthorne|Starbase|Cape Canaveral)\b", re.I)
ABROAD = re.compile(r"\b(Canada|United Kingdom|UK|England|Scotland|Wales|Ireland|Germany|France|Spain|Portugal|Italy|Netherlands|Belgium|Switzerland|"
                    r"Austria|Sweden|Norway|Denmark|Finland|Poland|Czech\w*|Romania|Hungary|Greece|Turkey|Ukraine|Serbia|Estonia|Israel|"
                    r"United Arab Emirates|UAE|Saudi Arabia|Qatar|Egypt|South Africa|Nigeria|Kenya|India|Pakistan|China|Hong Kong|Taiwan|Japan|"
                    r"South Korea|Korea|Singapore|Malaysia|Thailand|Vietnam|Philippines|Indonesia|Australia|New Zealand|Brazil|Argentina|Chile|Colombia|"
                    r"Costa Rica|Luxembourg|Bulgaria|Croatia|Lithuania|Latvia|Slovakia|Slovenia|Ontario|Quebec|British Columbia|Alberta|"
                    r"Bangalore|Bengaluru|Hyderabad|Pune|Chennai|Mumbai|Gurgaon|Tel Aviv|Munich|Shenzhen|Shanghai|Beijing|Tokyo|Seoul|Taipei|Hsinchu|"
                    r"Toronto|Montreal|Ottawa|Zurich|Stockholm|Amsterdam|EMEA|APAC)\b|(?<!New )\bMexico\b|,\s*(ON|BC|QC|AB|MB|NS|SK|NB)\b", re.I)
ABROAD_CITY = re.compile(r"^\s*(London|Paris|Dublin|Berlin|Cambridge|Vancouver|Madrid|Milan|Sydney|Melbourne|Warsaw|Oxford)\b", re.I)


def in_us(locations):
    """True when any location is in the U.S., False when all are abroad, None when the feed does not make it clear."""
    parts = [x for loc in ([locations] if isinstance(locations, str) else locations or []) for x in re.split(r"[;|\n•]| or | / ", str(loc)) if x.strip()]
    seen = set()
    for part in parts:
        seen.add(True if US_WORD.search(part) else False if ABROAD.search(part) else True if US_STATE.search(part) or US_CITY.search(part)
                 else False if ABROAD_CITY.search(part) else None)
    return True if True in seen else None if None in seen or not seen else False


# ---- degree ----
BACHELOR = re.compile(r"bachelor|undergrad|\bb\.?s\.?c?\b|\bb\.?a\.?\b|\bb\.?eng\b|college (student|junior|sophomore)|junior or senior|(four|4)[- ]year (degree|college|university)", re.I)
GRADUATE = re.compile(r"\bph\.?\s?d\b|doctora(l|te)|\bmasters?\b|\bmaster['’]s|\bm\.?s\.?c?\b|\bmba\b|\bgraduate (student|intern|level)|\bgrad (student|intern)|postdoc", re.I)


def degree_of(title, degrees=(), text=""):
    """"bachelor", "graduate" (not open to bachelor's students) or "" when nothing says."""
    if BACHELOR.search(title or ""):
        return "bachelor"
    if GRADUATE.search(title or ""):
        return "graduate"
    if degrees:
        return "bachelor" if "Bachelor's" in degrees else "graduate"
    if text:
        if BACHELOR.search(text):
            return "bachelor"
        if re.search(r"(pursuing|enrolled in|candidate for|working towards?)[^.]{0,60}?(\bph\.?\s?d|doctora|master)", text, re.I):
            return "graduate"
    return ""


# ---- citizenship and clearance ----
OPEN_TO_RESIDENTS = re.compile(r"permanent resident|permanent residen|green card|asylee|refugee|\bUS persons?\b|\bUS national", re.I)
NOT_A_RULE = re.compile(r"regardless|without regard|discriminat|irrespective|not (be )?(required|necessary)|no\b[^.]{0,30}(required|needed)|preferred|"
                        r"a plus|desired|nice to have|equal opportunity", re.I)
CITIZEN = re.compile(r"\bUS[- ]?citizen(s|ship)?\b|\bcitizen(s|ship)? of the US\b|\bcitizenship\b[^.]{0,25}\brequired\b", re.I)
RULE = re.compile(r"\bmust\b|\brequire|\bonly\b|\bneed\b|\bsole\b|\blimited to\b|\brestricted\b|\beligib|\bhave to\b|\bdue to\b", re.I)
CLEARANCE = re.compile(r"\b(security|secret|top[- ]secret|ts/sci|dod|doe|government|personnel|active|interim|us|poly(graph)?)\s+(level\s+)?(security\s+)?clearances?\b|\bts/sci\b", re.I)
CLEARANCE_RULE = re.compile(RULE.pattern + r"|\bobtain|\bmaintain|\bhold\b|\bactive\b|\bability to\b|\bcurrent\b", re.I)


def work_status(text):
    """What a posting demands: "citizenship", "clearance", "clearance_possible" (some teams or programs), or
    "us_person" (which a green card holder is). A sentence
    counts only when it reads as a rule; a citizen requirement that also accepts permanent residents is us_person."""
    text = re.sub(r"\bU\.\s?S\.?(\s?A\.?)?(?=\W|$)|\bUnited States( of America)?\b|\bUSA\b", "US", str(text or ""))
    text = re.sub(r"\s+", " ", re.sub(r"\n\s*\n?", ". ", text))
    found = set()
    for m in CITIZEN.finditer(text):
        near = text[max(0, m.start() - 110):m.end() + 90]
        if OPEN_TO_RESIDENTS.search(text[max(0, m.start() - 160):m.end() + 260]):
            found.add("us_person")
        elif not NOT_A_RULE.search(near) and (RULE.search(near) or len(sentence(text, m.start())) < 40):
            found.add("citizenship")
    for m in CLEARANCE.finditer(text):
        s = sentence(text, m.start())
        if re.search(r"\bmay (be required|require|need)\b|\bsome (roles|positions|teams|programs)\b", s, re.I):
            found.add("clearance_possible")
        elif not NOT_A_RULE.search(s) and (CLEARANCE_RULE.search(s) or len(s) < 40):
            found.add("clearance")
    if "clearance" in found:
        found.discard("clearance_possible")
    if re.search(r"\bUS persons?\b", text, re.I):
        found.add("us_person")
    return sorted(found)


def sentence(text, at):
    start = max(text.rfind(". ", 0, at), text.rfind("; ", 0, at)) + 1
    end = re.search(r"[.;](\s|$)", text[at:])
    return text[start:at + end.start() if end else len(text)].strip()


# ---- verdict ----
def verdict(entry):
    """How an entry reads for you: its field and rank, and why it is left out of the main list, if it is."""
    field, rank = field_of(entry.get("title"), entry.get("category", ""))
    us = in_us(entry.get("locations") or entry.get("location") or "")
    term = entry.get("source") == "simplify" or right_term(entry.get("title"))  # Simplify labels the term itself
    out = ("Outside your fields" if not rank else "Not an internship" if entry.get("source") != "simplify" and not is_internship(entry.get("title"))
           else "Another term" if not term else "Outside the U.S." if us is False
           else "Graduate students only" if entry.get("degree") == "graduate" else "")
    return {"field": field, "rank": rank or 9, "us": us, "left_out": out, "relevant": not out}
