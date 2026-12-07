"""Resume builder tests: offline, SQLite in a temporary directory."""
import pytest
from fastapi.testclient import TestClient

from backend.api.auth import get_current_user
from backend.core import config
from backend.main import app
from backend.services import groq_parser
from backend.services.optimizer import builder
from backend.services.optimizer.document import parse_document

FORM = {
    "name": "Priya Sharma", "email": "priya@example.com", "phone": "+91 98765 43210", "location": "Pune, India",
    "links": ["github.com/priya"], "summary": "Backend developer.", "skills": ["Python", "python", "PostgreSQL"],
    "experience": [{"title": "Software Engineer", "company": "Acme", "start": "Jan 2023", "end": "Dec 2024",
                    "bullets": ["Built REST APIs using Python and PostgreSQL", "  "]}],
    "projects": [{"name": "Portal", "tools": "Flask", "bullets": ["Built a student portal"]}],
    "education": [{"degree": "B.Tech Computer Science", "school": "PICT", "start": "2020", "end": "2024"}],
    "certifications": ["AWS Cloud Practitioner"],
}


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SUPABASE_URL", "")
    monkeypatch.setattr(config, "SUPABASE_KEY", "")
    monkeypatch.setenv("OPTIMIZER_DB", str(tmp_path / "opt.db"))
    monkeypatch.setattr(groq_parser, "_get_client", lambda: None)
    yield
    app.dependency_overrides.clear()


def client_for(user):
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


def test_builder_output_is_only_what_was_typed_and_parses_back_into_the_same_sections():
    document = builder.build(builder.BuilderInput(**FORM))
    text = document.to_text()
    assert "Skills\nPython, PostgreSQL" in text                       # duplicate removed, nothing added
    assert "- Built REST APIs using Python and PostgreSQL" in text
    assert "Software Engineer, Acme (Jan 2023 - Dec 2024)" in text
    assert sum(l.startswith("- ") for l in text.splitlines()) == 2                                      # the blank bullet was dropped
    reparsed = parse_document(text)
    assert [s.name for s in reparsed.sections] == [s.name for s in document.sections]
    assert reparsed.find("experience").lines == document.find("experience").lines


def test_builder_does_not_invent_sections():
    document = builder.build(builder.BuilderInput(name="A B", skills=["Python"]))
    assert [s.name for s in document.sections] == ["header", "skills"]


def test_problems_are_reported():
    data = builder.BuilderInput(name="X", email="not-an-email", links=["???"])
    assert len(builder.problems(data)) == 3


def test_build_endpoint_saves_a_private_version_that_exports():
    alice = client_for("alice")
    created = alice.post("/api/v1/optimizer/build", json=FORM)
    assert created.status_code == 201
    version = created.json()["version"]
    assert version["parent_id"] is None and created.json()["ats_score"] > 0
    pdf = alice.get(f"/api/v1/optimizer/versions/{version['version_id']}/export?format=pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert client_for("mallory").get(f"/api/v1/optimizer/versions/{version['version_id']}").status_code == 404
    assert client_for("mallory").get("/api/v1/optimizer/versions").json() == []


def test_build_endpoint_rejects_bad_input_with_a_message():
    response = client_for("alice").post("/api/v1/optimizer/build", json={"name": "X", "email": "nope"})
    assert response.status_code == 422 and "email" in response.text.lower()
    assert client_for("alice").post("/api/v1/optimizer/build", json={"name": "X" * 500}).status_code == 422
