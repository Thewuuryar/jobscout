"""Plain-code skill matching: split a posting into required/preferred parts, find skills and years."""
import re

_REQUIRED = (
    r"requirements|qualifications|what you(?:['’]ll| will)? need|must haves?|minimum"
    r"|basic qualifications"
)
_PREFERRED = r"preferred|nice[- ]to[- ]haves?|bonus|plus"
_HEADING = r"^[\s#*_>-]*(?:(?:basic|minimum|preferred|required|key|additional)\s+)?(?:{})" \
    r"(?:\s+(?:qualifications|requirements|skills|experience|points))?[\s:*_#-]*$"
_REQUIRED_RE = re.compile(_HEADING.format(_REQUIRED), re.I)
_PREFERRED_RE = re.compile(_HEADING.format(_PREFERRED), re.I)

_YEARS_RE = re.compile(r"(\d+)\s*(?:\+|[-–]\s*\d+)\s*years?", re.I)
_YEARS_NEAR = 60


def split_sections(text) -> tuple[str, str]:
    """Split a posting at headings into (required, preferred); no heading means (text, "")."""
    text = text or ""
    required, preferred, intro = [], [], []
    current = intro
    found = False
    for line in text.splitlines():
        # check preferred first: "Preferred qualifications" also fits the required pattern
        if _PREFERRED_RE.match(line):
            current, found = preferred, True
        elif _REQUIRED_RE.match(line):
            current, found = required, True
        else:
            current.append(line)
    if not found:
        return text, ""
    # text before the first heading counts as required only when no heading marks the required part
    if not required and not any(_REQUIRED_RE.match(ln) for ln in text.splitlines()):
        required = intro
    return "\n".join(required), "\n".join(preferred)


def _name_re(name):
    # lookarounds instead of \b so names ending in non-word chars (C++, .NET) still match;
    # a word-char name like "C" must not match inside "C++" or "C#"
    tail = r"(?![\w+#])" if re.match(r"\w", name[-1]) else r"(?!\w)"
    return re.compile(rf"(?<!\w){re.escape(name)}{tail}", re.I)


def find_skills(text, skills) -> set[str]:
    """Return canonical names of the skills whose name or any alias appears in text."""
    text = text or ""
    found = set()
    for name, skill in skills.items():
        if any(_name_re(n).search(text) for n in [name, *skill.aliases] if n):
            found.add(name)
    return found


def years_required(text) -> int | None:
    """Smallest N from `N+ years` or `N-M years` within 60 characters of "experience"."""
    text = text or ""
    found = []
    for m in _YEARS_RE.finditer(text):
        window = text[max(0, m.start() - _YEARS_NEAR):m.end() + _YEARS_NEAR]
        if re.search("experience", window, re.I):
            found.append(int(m.group(1)))
    return min(found) if found else None
