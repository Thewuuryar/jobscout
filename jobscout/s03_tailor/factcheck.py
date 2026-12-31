"""Fact check a tailoring draft against the resume, the profile and the settings."""
import re

from jobscout.s02_score import skills

NUMBER_RE = re.compile(r"\d[\d,.]*%?")
NUMBER_WORDS = {"two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
                "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12"}
WORD_RE = re.compile(r"(?<!\w)(" + "|".join(NUMBER_WORDS) + r")(?!\w)", re.I)


def numbers(text) -> set[str]:
    """Numbers in text, with trailing '.' or ',' stripped ("3." -> "3"); the words two to twelve count as digits."""
    digits = {m.rstrip(".,") for m in NUMBER_RE.findall(text or "")}
    return digits | {NUMBER_WORDS[w.lower()] for w in WORD_RE.findall(text or "")}


def profile_text(profile) -> str:
    parts = [profile.summary, *profile.education, *profile.certs]
    for role in profile.roles:
        parts += [role.title, role.org, role.start, role.end]
        parts += [b.text for b in role.bullets]
    return "\n".join(parts)


def _banned(text, term) -> bool:
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text) is not None


def check(draft, resume, profile, settings) -> list[str]:
    """Return human-readable problems; an empty list means the draft is clean."""
    originals = {
        b["id"]: b["text"] for role in resume["roles"] for b in role["bullets"]
    }
    prose = {"summary": draft.get("summary") or "", "cover letter": draft.get("cover_letter") or ""}
    texts = {f"bullet {b['id']}": b["text"] for b in draft.get("bullets", [])} | prose
    problems = []
    for label, text in texts.items():
        for name in sorted(skills.find_skills(text, settings.skills)):
            if not settings.skills[name].held:
                problems.append(f"{label}: skill {name!r} is not one you hold")
        for term in settings.banned_terms:
            if _banned(text, term):
                problems.append(f"{label}: banned term {term!r}")
    for b in draft.get("bullets", []):
        known = numbers(originals.get(b["id"], ""))
        for n in sorted(numbers(b["text"]) - known):
            problems.append(f"bullet {b['id']}: number {n} is not in the original bullet")
    known = numbers(profile_text(profile))
    for label, text in prose.items():
        for n in sorted(numbers(text) - known):
            problems.append(f"{label}: number {n} is not in the profile")
    return problems
