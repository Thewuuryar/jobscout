import os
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
    "USAJOBS_API_KEY", "USAJOBS_EMAIL",
    "LINKEDIN_MAIN_EMAIL", "LINKEDIN_MAIN_PASSWORD",
    "LINKEDIN_MOCK_EMAIL", "LINKEDIN_MOCK_PASSWORD",
]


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


class Sources(Model):
    jobspy_sites: list[str] = ["indeed", "linkedin", "google"]
    results_per_search: int = 30
    hours_old: int = 36
    usajobs: bool = True
    usajobs_series: str = "2210"


class Models(Model):
    decisions: str = "jev"
    tailor: str = "worker"
    escalation: str = "worker"
    seed: str = "worker"


class Linkedin(Model):
    enabled: bool = False
    main_pages_per_day: int = 5
    mock_lookups_per_day: int = 40


class Settings(Model):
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
    places: list[Place] = [Place(name="Los Angeles, CA", radius_miles=40)]
    remote_states_ok: list[str] = ["CA"]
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
    sources: Sources = Sources()
    models: Models = Models()
    linkedin: Linkedin = Linkedin()
    banned_terms: list[str] = ["AAP"]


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


def save_settings(conn, text) -> list[str]:
    return _save(conn, "settings_yaml", Settings, text)


def save_profile(conn, text) -> list[str]:
    return _save(conn, "profile_yaml", Profile, text)


def env_status():
    return [(name, bool(os.environ.get(name))) for name in ENV_VARS]
