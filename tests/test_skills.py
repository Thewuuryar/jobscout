from jobscout.s02_score import skills
from jobscout._shared.settings import Settings, Skill


def test_split_sections_with_headings():
    text = (
        "About us\nWe run servers.\n\nRequirements\n- Linux\n- Ansible\n\n"
        "Nice to have:\n- Terraform\n"
    )
    required, preferred = skills.split_sections(text)
    assert "Linux" in required and "Ansible" in required
    assert "We run servers" not in required
    assert "Terraform" not in required
    assert "Terraform" in preferred and "Linux" not in preferred


def test_split_sections_variants():
    text = "## What you'll need\nLinux\n## Preferred Qualifications\nGo\n"
    required, preferred = skills.split_sections(text)
    assert required.strip() == "Linux"
    assert preferred.strip() == "Go"


def test_split_sections_without_headings():
    text = "We need Linux and Ansible. Terraform is a plus."
    assert skills.split_sections(text) == (text, "")


def test_split_sections_only_preferred_heading_keeps_intro_required():
    required, preferred = skills.split_sections("Linux\nBonus\nTerraform")
    assert required.strip() == "Linux"
    assert preferred.strip() == "Terraform"


def test_find_skills_names_and_aliases():
    found = skills.find_skills("Strong RHEL and K8S experience, some ansible", Settings().skills)
    assert found == {"Linux", "Kubernetes", "Ansible"}


def test_find_skills_word_boundary():
    assert skills.find_skills("Linuxish things, terraforming", Settings().skills) == set()


def test_find_skills_special_chars():
    table = {"C++": Skill(), ".NET": Skill(), "C": Skill()}
    assert skills.find_skills("We use C++ and .NET daily.", table) == {"C++", ".NET"}
    assert skills.find_skills("Knowledge of C, and more", table) == {"C"}


def test_years_required():
    assert skills.years_required("Requires 5+ years of Linux experience") == 5
    assert skills.years_required("3-5 years experience with Ansible") == 3
    assert skills.years_required("Experience: 7+ years; also 4+ years of Go experience") == 4


def test_years_required_none():
    assert skills.years_required("Great team, 10+ years in business.") is None
    assert skills.years_required("Some experience with Linux") is None
