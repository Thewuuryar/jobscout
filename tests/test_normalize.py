from jobscout.s01_collect.normalize import (
    annual_pay,
    dedup_key,
    parse_location,
    parse_salary_text,
    remote_type,
)


def test_annual_pay_hourly():
    assert annual_pay(60, 75, "hourly") == (124800.0, 156000.0)


def test_annual_pay_other_intervals():
    assert annual_pay(1000, None, "Weekly") == (52000.0, None)
    assert annual_pay(10000, 12000, "month") == (120000.0, 144000.0)
    assert annual_pay(500, 600, "day") == (130000.0, 156000.0)


def test_annual_pay_yearly_and_unknown():
    assert annual_pay(120000, 150000, "yearly") == (120000.0, 150000.0)
    assert annual_pay(120000, 150000, None) == (120000.0, 150000.0)
    assert annual_pay(120000, 150000, "bogus") == (120000.0, 150000.0)
    assert annual_pay(None, None, "hourly") == (None, None)


def test_salary_text_full_range():
    assert parse_salary_text("Pay: $120,000 - $150,000 per year") == (120000.0, 150000.0, "yearly")


def test_salary_text_k_range():
    assert parse_salary_text("$120K–$150K") == (120000.0, 150000.0, "yearly")
    assert parse_salary_text("Salary 120k-150k plus bonus") == (120000.0, 150000.0, "yearly")


def test_salary_text_hourly():
    assert parse_salary_text("$60/hr") == (60.0, 60.0, "hourly")
    assert parse_salary_text("$60 - $75 an hour") == (60.0, 75.0, "hourly")


def test_salary_text_none():
    assert parse_salary_text("Great benefits, 5-7 years of experience") == (None, None, None)
    assert parse_salary_text(None) == (None, None, None)


def test_remote_types():
    assert remote_type("SRE", "Austin, TX", "Work from the office.", False) == "onsite"
    assert remote_type("SRE", "Remote", "", False) == "remote"
    assert remote_type("Remote SRE", "Austin, TX", "", False) == "remote"
    assert remote_type("SRE", "US", "", True) == "remote"
    assert remote_type("SRE", "Austin, TX", "This is a hybrid role.", False) == "hybrid"


def test_remote_unclear():
    assert remote_type("SRE", "US", "Hybrid, 3 days a week in the office.", True) == "unclear"
    assert remote_type("Remote SRE", "US", "Must be in office 2 days in office", False) == "unclear"
    assert remote_type("SRE", "US", "Remote friendly, but onsite required.", False) == "unclear"


def test_parse_location():
    assert parse_location("Los Angeles, CA") == ("Los Angeles", "CA")
    assert parse_location("Austin, Texas, United States") == ("Austin", "TX")
    assert parse_location("Washington, DC") == ("Washington", "DC")
    assert parse_location("Irvine, CA 92618") == ("Irvine", "CA")
    assert parse_location("Remote") == (None, None)
    assert parse_location("United States") == (None, None)
    assert parse_location(None) == (None, None)


def test_dedup_key_matches_despite_inc_and_spacing():
    a = dedup_key("Acme, Inc.", "Senior  SRE", "Los Angeles", "CA")
    b = dedup_key("  ACME   inc", "senior sre", "los angeles", "ca")
    assert a == b == "acme|senior sre|los angeles|ca"


def test_dedup_key_none_parts_and_different_company():
    assert dedup_key("Acme LLC", "SRE", None, None) == "acme|sre||"
    assert dedup_key("Acme", "SRE", None, None) != dedup_key("Acmen", "SRE", None, None)
