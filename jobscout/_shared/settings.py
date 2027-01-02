import os
import re
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from apscheduler.triggers.cron import CronTrigger
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

DEFAULTS = Path(__file__).with_name("defaults")

ENV_VARS = [
    "HOST_IP", "APP_PASSWORD", "PUBLIC_URL", "TZ", "JOBSCOUT_DB",
    "LITELLM_BASE_URL", "LITELLM_API_KEY", "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID",
    "USAJOBS_API_KEY", "USAJOBS_EMAIL", "ADZUNA_APP_ID", "ADZUNA_APP_KEY",
    "LINKEDIN_MAIN_EMAIL", "LINKEDIN_MAIN_PASSWORD",
    "LINKEDIN_MOCK_EMAIL", "LINKEDIN_MOCK_PASSWORD",
]

SOURCE_NAMES = (
    "jobspy", "usajobs", "neogov", "edjoin", "higheredjobs", "ats_boards",
    "adzuna", "weworkremotely", "himalayas", "remoteok", "linkedin_main",
)


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Schedule(Model):
    cron: str = "0 7,17 * * *"
    timezone: str = "America/Los_Angeles"
    run_timeout_min: int = 45

    @field_validator("timezone")
    @classmethod
    def _check_timezone(cls, v):
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError, OSError) as e:
            raise ValueError(f"unknown timezone {v!r}") from e
        return v

    @field_validator("cron")
    @classmethod
    def _check_cron(cls, v):
        try:
            CronTrigger.from_crontab(v, timezone=ZoneInfo("UTC"))
        except ValueError as e:
            raise ValueError(f"bad cron {v!r}: {e}") from e
        return v


class Place(Model):
    name: str
    radius_miles: int


class Companies(Model):
    whitelist: list[str] = []
    blacklist: list[str] = []
    strict_whitelist: bool = False


class Skill(Model):
    aliases: list[str] = []
    held: bool = False
    never: bool = False
    kind: Literal["skill", "cert"] = "skill"


class Cutoffs(Model):
    match_min: float = 0.75
    reach_min: float = 0.50
    reach_max_years_short: int = 2
    confidence_min: float = 0.7


class CodeOnly(Model):
    match_min: float = 0.75
    reach_min: float = 0.50
    reach_max_years_short: int = 2
    title_skip_words: list[str] = []


class Query(Model):
    state_max_chars: int = 6000
    fit_instructions: str = "How well does a candidate with these skills fit this job: {held}"
    fit_criteria: list[str] = ["no fit", "stretch", "within reach", "strong match"]
    seniority_instructions: str = "What seniority level is this job?"
    seniority_criteria: dict[str, str] = {
        "junior": "entry level or under 3 years",
        "mid": "3 to 6 years",
        "senior": "senior individual contributor",
        "staff_principal": "staff, principal or architect",
        "manager": "people manager",
    }
    clearance_instructions: str = "The job requires a security clearance"
    remote_instructions: str = "A remote worker living anywhere in the USA may apply"
    must_have_instructions: str = "The posting treats {skill} as a hard requirement"
    title_instructions: str = (
        "This role is mainly systems, infrastructure, DevOps, SRE or platform engineering work"
    )


class SourceSearch(Model):
    titles: dict[str, list[str]] | None = None
    places: list[Place] | None = None


class Neogov(Model):
    enabled: bool = True
    agencies: list[str] = [
        "lacounty", "lacity", "lacoe", "lawa", "longbeach", "longbeachusd",
        "pasadena", "glendaleca", "santamonica", "smc", "culvercity",
        "elsegundo", "montereypark", "whittier", "westcovina", "pomona",
        "downey", "elcamino", "santaclarita", "canyons", "palmdale", "ventura",
        "vcccd", "riverside", "rccd", "sanbernardino", "sbccd", "ontario",
        "irvine", "anaheim", "fullerton", "santaana", "costamesa",
        "huntingtonbeach", "newportbeach", "orange", "socccd", "cccd",
        "sdcounty", "sandiego",
        "minneapolismn", "hennepin", "ramsey", "stpaul", "dakota",
        "bloomingtonmn", "plymouthmn", "metrocouncil", "hennepintech",
    ]
    min_hours: int = 20
    skip_promotional: bool = False


class Edjoin(Model):
    enabled: bool = True
    counties: list[str] = [
        "Los Angeles", "Orange", "Ventura", "Riverside", "San Bernardino",
    ]
    rows: int = 50


class HigherEdJobs(Model):
    enabled: bool = True
    categories: list[int] = [173, 163, 162]


class AtsBoards(Model):
    enabled: bool = True
    greenhouse: dict[str, str] = {}
    ashby: dict[str, str] = {}
    lever: dict[str, str] = {}
    smartrecruiters: dict[str, str] = {}


class Adzuna(Model):
    enabled: bool = True
    results_per_page: int = 50
    max_days_old: int = 3


class WeWorkRemotely(Model):
    enabled: bool = True
    categories: list[str] = ["remote-devops-sysadmin-jobs"]


class Himalayas(Model):
    enabled: bool = True


class RemoteOK(Model):
    enabled: bool = True


class Sources(Model):
    jobspy_sites: list[str] = ["indeed"]
    results_per_search: int = 30
    hours_old: int = 36
    usajobs: bool = True
    usajobs_series: str = "2210"
    neogov: Neogov = Neogov()
    edjoin: Edjoin = Edjoin()
    higheredjobs: HigherEdJobs = HigherEdJobs()
    ats_boards: AtsBoards = AtsBoards()
    adzuna: Adzuna = Adzuna()
    weworkremotely: WeWorkRemotely = WeWorkRemotely()
    himalayas: Himalayas = Himalayas()
    remoteok: RemoteOK = RemoteOK()
    overrides: dict[str, SourceSearch] = {}

    @field_validator("overrides")
    @classmethod
    def _check_overrides(cls, v):
        for k in v:
            if k not in SOURCE_NAMES:
                raise ValueError(
                    f"unknown source {k!r}; use one of {', '.join(SOURCE_NAMES)}"
                )
        return v


class Models(Model):
    decisions: str = "jev"
    tailor: str = "worker"
    escalation: str = "worker"
    seed: str = "worker"


class Linkedin(Model):
    enabled: bool = False
    main_pages_per_day: int = 10
    mock_lookups_per_day: int = 40


class Closing(Model):
    enabled: bool = True
    max_age_days: int = 30
    checks_per_run: int = 100


class Settings(Model):
    ai_enabled: bool = True
    schedule: Schedule = Schedule()
    titles: dict[str, list[str]] = {
        "Systems Engineer": [
            "Systems Administrator", "Linux Engineer", "Infrastructure Engineer",
        ],
        "Site Reliability Engineer": ["SRE", "Reliability Engineer"],
        "DevOps Engineer": ["Platform Engineer", "Automation Engineer"],
    }
    seniority_deny: list[str] = [
        "junior", "jr", "intern", "internship", "manager", "director", "vp",
    ]
    seniority_allowed: list[str] = ["mid", "senior", "staff_principal"]
    pay_floor_annual: int = 140000
    places: list[Place] = [
        Place(name="Los Angeles, CA", radius_miles=40),
        Place(name="Orange County, CA", radius_miles=25),
        Place(name="Minneapolis, MN", radius_miles=30),
    ]
    remote_states_ok: list[str] = ["CA", "MN"]
    companies: Companies = Companies()
    skills: dict[str, Skill] = {
        "Linux": Skill(aliases=["RHEL", "Red Hat", "Ubuntu"], held=True),
        "Ansible": Skill(aliases=["Ansible Tower"], held=True),
        "Kubernetes": Skill(aliases=["k8s"], held=True),
        "Terraform": Skill(),
    }
    has_clearance: bool = False
    years_experience: int = 10
    cutoffs: Cutoffs = Cutoffs()
    code_only: CodeOnly = CodeOnly()
    sources: Sources = Sources()
    models: Models = Models()
    linkedin: Linkedin = Linkedin()
    closing: Closing = Closing()
    banned_terms: list[str] = ["AAP"]
    query: Query = Query()

    def for_source(self, name):
        """These settings with sources.overrides[name] applied; self when there is none."""
        o = self.sources.overrides.get(name) if name else None
        if o is None or (o.titles is None and o.places is None):
            return self
        s = self.model_copy(deep=True)
        if o.titles is not None:
            s.titles = o.titles
        if o.places is not None:
            s.places = o.places
        return s


class Contact(Model):
    email: str = ""
    phone: str = ""
    location: str = ""
    links: list[str] = []


class Bullet(Model):
    id: str
    text: str
    tags: list[str] | None = None
    extra: bool = False


class Role(Model):
    id: str
    title: str
    org: str
    start: str
    end: str
    bullets: list[Bullet] = []


class Answer(Model):
    q: str
    a: str


class Profile(Model):
    name: str
    contact: Contact = Contact()
    summary: str = ""
    roles: list[Role] = []
    education: list[str] = []
    certs: list[str] = []
    answers: list[Answer] = []


def _validate(cls, text):
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        return None, [f"invalid YAML: {e}"]
    if not isinstance(data, dict):
        return None, ["document must be a mapping of keys to values"]
    try:
        return cls.model_validate(data), []
    except ValidationError as e:
        return None, [
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
            for err in e.errors()
        ]


def _load(conn, key, filename, cls):
    row = conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    if row is None:
        text = (DEFAULTS / filename).read_text()
        conn.execute("INSERT INTO kv(key, value) VALUES(?, ?)", (key, text))
        conn.commit()
    else:
        text = row["value"]
    return text


def _save(conn, key, cls, text):
    _, errors = _validate(cls, text)
    if not errors:
        conn.execute("INSERT OR REPLACE INTO kv(key, value) VALUES(?, ?)", (key, text))
        conn.commit()
    return errors


def settings_text(conn):
    return _load(conn, "settings_yaml", "settings.yaml", Settings)


def profile_text(conn):
    return _load(conn, "profile_yaml", "profile.yaml", Profile)


def load_settings(conn) -> Settings:
    return Settings.model_validate(yaml.safe_load(settings_text(conn)))


def load_profile(conn) -> Profile:
    return Profile.model_validate(yaml.safe_load(profile_text(conn)))


def parse_settings(text):
    """(Settings | None, errors) for posted text; never touches the database."""
    if not (text or "").strip():
        return None, ["settings are empty"]
    return _validate(Settings, text)


def with_query_block(text) -> str:
    """Append the default query: block to saved text that predates it."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return text
    if not isinstance(data, dict) or "query" in data:
        return text
    return (
        text.rstrip("\n")
        + "\n# What the decision model is asked for each job. {held} and {skill} are replaced.\n"
        + yaml.safe_dump({"query": Query().model_dump()}, sort_keys=False)
    )


def save_settings(conn, text) -> list[str]:
    return _save(conn, "settings_yaml", Settings, text)


def set_ai_enabled(conn, on: bool) -> list[str]:
    text = settings_text(conn)
    line = "ai_enabled: true" if on else "ai_enabled: false"
    new, n = re.subn(r"(?m)^ai_enabled:.*$", line, text)
    if n == 0:
        new = text.rstrip("\n") + "\n" + line + "\n"
    return save_settings(conn, new)


def save_profile(conn, text) -> list[str]:
    return _save(conn, "profile_yaml", Profile, text)


def env_status():
    return [(name, bool(os.environ.get(name))) for name in ENV_VARS]
