import pytest

from leadgen.services.phone import display_phone, normalize_phone, wa_link
from leadgen.services.scoring import rescore_all, score_lead


@pytest.mark.parametrize("raw,expected", [
    ("089828 40562", "918982840562"),
    ("098931 99370", "919893199370"),
    ("+91 98931 99370", "919893199370"),
    ("98931-99370", "919893199370"),
    ("(0755) 123 4567", "917551234567"),
    ("+919589127474", "919589127474"),
    ("919589127474", "919589127474"),
    ("0091 98931 99370", "919893199370"),
    ("+1 415 555 2671", "14155552671"),
    ("12345", ""),
    ("", ""),
    (None, ""),
    ("abc", ""),
    ("0000", ""),
    ("1234567890123456", ""),
])
def test_normalize(raw, expected):
    assert normalize_phone(raw) == expected


def test_normalize_other_country():
    assert normalize_phone("415 555 2671", "1") == "14155552671"


def test_display_and_wa_link():
    assert display_phone("919893199370") == "+91 98931 99370"
    assert display_phone("14155552671") == "+14155552671"
    assert display_phone("") == ""
    assert wa_link("919893199370") == "https://wa.me/919893199370"
    assert wa_link("919893199370", "hi & bye") == "https://wa.me/919893199370?text=hi%20%26%20bye"
    assert wa_link("") == ""


def test_score_rules():
    assert score_lead(None, "", None) == "High"
    assert score_lead(None, None, None) == "High"
    assert score_lead(3.9, "  ", 10) == "High"
    assert score_lead(4.0, "", 10) == "Medium"
    assert score_lead(4.6, "http://x.com", 10) == "Low"
    assert score_lead(4.5, "http://x.com", 10) == "Low"
    assert score_lead(4.2, "http://x.com", 10) == "Medium"
    assert score_lead(None, "http://x.com", None) == "Medium"
    assert score_lead(0.0, "", None) == "High"


def test_score_threshold_and_min_reviews():
    assert score_lead(4.2, "", None, threshold=4.5) == "High"
    assert score_lead(3.0, "", 2, min_reviews=5) == "Medium"
    assert score_lead(3.0, "", 7, min_reviews=5) == "High"


def test_rescore_all(repo):
    a, _ = repo.upsert_lead({"name": "A", "phone": "9893199370", "rating": 4.2})
    b, _ = repo.upsert_lead({"name": "B", "phone": "9893199371", "website": "x.com", "rating": 4.8})
    c, _ = repo.upsert_lead({"name": "C", "phone": "9893199372", "website": "x.com"})
    assert repo.get_lead(a)["score"] == "Medium"
    assert rescore_all(repo, 4.5) == 1
    assert repo.get_lead(a)["score"] == "High"
    assert repo.get_lead(b)["score"] == "Low"
    assert repo.get_lead(c)["score"] == "Medium"
    assert rescore_all(repo, 4.5) == 0
