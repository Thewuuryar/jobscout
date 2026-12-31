"""Pure helpers that normalize scraped postings: pay, remote type, location, dedup key."""
import re

_MULTIPLIER = {"hourly": 2080, "daily": 260, "weekly": 52, "monthly": 12, "yearly": 1}
_INTERVAL_ALIASES = {
    "hourly": "hourly", "hour": "hourly", "hr": "hourly",
    "daily": "daily", "day": "daily",
    "weekly": "weekly", "week": "weekly",
    "monthly": "monthly", "month": "monthly",
    "yearly": "yearly", "year": "yearly", "annual": "yearly", "annually": "yearly",
}


def annual_pay(min_amount, max_amount, interval):
    """Convert amounts to yearly. Unknown or missing interval counts as yearly."""
    key = _INTERVAL_ALIASES.get((interval or "").strip().lower(), "yearly")
    mult = _MULTIPLIER[key]
    return (
        None if min_amount is None else float(min_amount) * mult,
        None if max_amount is None else float(max_amount) * mult,
    )


_AMT = r"(\$)?\s*(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)([kK])?(?![a-zA-Z])"
_RANGE_RE = re.compile(_AMT + r"\s*(?:-|–|—|to)\s*" + _AMT)
_SINGLE_RE = re.compile(_AMT)
_HOURLY_RE = re.compile(r"/\s*(?:hr|hour)\b|\b(?:an|per|each)\s+hour\b|\bhourly\b|\bper\s+hr\b", re.I)


def _value(num, k):
    v = float(num.replace(",", ""))
    return v * 1000 if k else v


def parse_salary_text(text):
    """Regex fallback. Returns (min, max, interval) with interval 'yearly'/'hourly', or (None, None, None)."""
    if not text:
        return None, None, None
    amounts = None
    for m in _RANGE_RE.finditer(text):
        d1, n1, k1, d2, n2, k2 = m.groups()
        if not (d1 or k1 or d2 or k2):
            continue  # "5-7 years" and the like
        v1, v2 = _value(n1, k1), _value(n2, k2)
        if k2 and not k1 and v1 < 1000:
            v1 *= 1000  # "$120 - 150K"
        amounts = (min(v1, v2), max(v1, v2))
        break
    if amounts is None:
        for m in _SINGLE_RE.finditer(text):
            d, n, k = m.groups()
            if d or k:
                v = _value(n, k)
                amounts = (v, v)
                break
    if amounts is None:
        return None, None, None
    interval = "hourly" if _HOURLY_RE.search(text) else "yearly"
    return amounts[0], amounts[1], interval


_HYBRID_RE = re.compile(r"hybrid|\b\d+\s+days?\s+(?:a\s+week\s+)?in\s+(?:the\s+)?office", re.I)
_ONSITE_RE = re.compile(r"\bon[- ]?site\b", re.I)


def remote_type(title, location, description, is_remote_flag):
    """Return 'remote', 'hybrid', 'onsite' or 'unclear'."""
    title_l = (title or "").lower()
    loc_l = (location or "").lower()
    text = " ".join([title_l, loc_l, (description or "").lower()])
    says_remote = bool(is_remote_flag) or "remote" in title_l or "remote" in loc_l
    hybrid = bool(_HYBRID_RE.search(text))
    onsite = bool(_ONSITE_RE.search(text))
    if (says_remote and hybrid) or ("remote" in text and onsite):
        return "unclear"
    if says_remote:
        return "remote"
    if hybrid:
        return "hybrid"
    return "onsite"


_STATES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA",
    "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE", "Florida": "FL", "Georgia": "GA",
    "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA",
    "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD",
    "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS",
    "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV", "New Hampshire": "NH",
    "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY", "North Carolina": "NC",
    "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR", "Pennsylvania": "PA",
    "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD", "Tennessee": "TN",
    "Texas": "TX", "Utah": "UT", "Vermont": "VT", "Virginia": "VA", "Washington": "WA",
    "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY", "District of Columbia": "DC",
}
_STATE_BY_NAME = {name.lower(): abbr for name, abbr in _STATES.items()}
_ABBRS = set(_STATES.values())
_COUNTRIES = {"united states", "united states of america", "usa", "us", "u.s.", "u.s.a."}
_ZIP_RE = re.compile(r"\s+\d{5}(?:-\d{4})?$")


def parse_location(text):
    """Return (city, two-letter state); either may be None."""
    if not text:
        return None, None
    parts = [_ZIP_RE.sub("", p.strip()) for p in text.split(",")]
    parts = [p for p in parts if p and p.lower() not in _COUNTRIES and p.lower() != "remote"]
    if not parts:
        return None, None
    last = parts[-1]
    compact = last.replace(".", "")
    state = None
    if len(compact) == 2 and compact.isupper() and compact in _ABBRS:
        state = compact
    elif last.lower() in _STATE_BY_NAME:
        state = _STATE_BY_NAME[last.lower()]
    if state:
        parts = parts[:-1]
    city = parts[-1] if parts else None
    return city, state


_SUFFIXES = {"inc", "llc", "corp", "corporation", "co", "ltd"}


def _clean(s):
    s = re.sub(r"[^\w\s]|_", "", (s or "").lower())
    return " ".join(s.split())


def dedup_key(company, title, city, state):
    words = _clean(company).split()
    while words and words[-1] in _SUFFIXES:
        words.pop()
    return "|".join([" ".join(words), _clean(title), _clean(city), _clean(state)])
