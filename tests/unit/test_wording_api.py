"""Findings of the T-27 review that need the API."""

import pytest
from fastapi.testclient import TestClient

from mizan import amharic, db, security
from mizan.api import create_app

GO = {"X-Mizan-Request": "1", "Content-Type": "application/json"}
BODY = {"amharic": amharic.DRAFTS["LATE"], "approved_by": "Test", "approved_on": "2024-01-31"}


@pytest.fixture(scope="module")
def lead(db_url):
    with db.engine(db_url).begin() as c:
        security.create_user(c, "lead", "a long lead phrase 1", "risk_lead", [], "test")
    client = TestClient(create_app(db_url), base_url="https://testserver", raise_server_exceptions=False)
    login = {"username": "lead", "password": "a long lead phrase 1"}
    assert client.post("/api/auth/login", json=login, headers=GO).status_code == 200
    return client


def test_english_that_changed_since_the_page_was_loaded(lead):
    assert lead.post("/api/templates/LATE", json={**BODY, "english": "Old words."}, headers=GO).status_code == 409
    now = {**BODY, "english": amharic.ENGLISH["LATE"]}
    assert lead.post("/api/templates/LATE", json=now, headers=GO).status_code == 200


def test_a_name_copied_from_word(lead):
    r = lead.post("/api/templates/LATE", json={**BODY, "approved_by": "Abebe\u00a0Kebede"}, headers=GO)
    assert r.json()["approved_by"] == "Abebe Kebede"


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("templates/LATE", '{"amharic": "ቀን {last3}", "approved_by": "\\ud800", "approved_on": "2024-01-31"}'),
        ("templates/LATE", '{"amharic": "ቀን {last3} \\ud800", "approved_by": "a", "approved_on": "2024-01-31"}'),
        ("targets", '{"reviewed": 0.5, "acted": 0.5, "signed_by": "\\ud800", "signed_on": "2024-01-31"}'),
    ],
)
def test_half_a_character_is_refused(lead, path, body):
    assert lead.post(f"/api/{path}", content=body.encode(), headers=GO).status_code == 422
