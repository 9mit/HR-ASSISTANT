import asyncio
from types import SimpleNamespace

import requests

from talentlens import api as api_module
from talentlens.email_service import EmailService
from talentlens.models import AuditLog, Candidate, Project, Ranking
from talentlens.scraper import GitHubScraper


def test_health_email_status_and_local_models(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["status"] == "healthy"
    assert "X-Content-Type-Options" in res.headers

    email_res = client.get("/api/email-status")
    assert email_res.status_code == 200
    assert "configured" in email_res.json()
    assert client.get("/api/smtp-status").status_code == 200

    models_res = client.get("/api/local-models", headers={"X-Ephemeral-Keys": "OPENAI_API_KEY=sk-demo"})
    assert models_res.status_code == 200
    models = models_res.json()["models"]
    openai_models = [m for m in models if m["provider"] == "openai"]
    assert openai_models and all(m["status"] == "ready" for m in openai_models)


def test_full_pipeline_dedupe_salary_gate_uniqueness_and_persistence(client, isolated_env):
    # Two near-identical resumes (same person), one high salary mismatch, two tied candidates, one invalid exe
    r1 = (
        "Alice Johnson\n"
        "alice.johnson@example.com\n"
        "Experience: 5 years building Python, FastAPI, PostgreSQL, Docker services (2019 - 2024)\n"
        "Education: B.Tech Computer Science\n"
        "Certifications: AWS Certified Developer\n"
        "Expected Salary: 135000\n"
    ).encode("utf-8")

    # Duplicate of Alice (same email, extra skill Redis, missing salary)
    r1_dup = (
        "Alice Johnson\n"
        "alice.johnson@example.com\n"
        "Skills: Python, FastAPI, Redis\n"
    ).encode("utf-8")

    # Salary mismatch candidate
    r_high_sal = (
        "Bob Builder\n"
        "bob@example.com\n"
        "Experience: 6 years\n"
        "Skills: Python, FastAPI, Docker\n"
        "Expected Salary: 250000\n"
    ).encode("utf-8")

    # Windows-1252 encoded TXT with bullet symbol (0x95) & missing salary
    r_cp1252 = (
        "Carol White\n"
        "carol@example.com\n"
        "• Skills: Python, SQL\n"
        "Experience: 3 years\n"
    ).encode("cp1252")

    # Identical profile pair (different emails/names) to force tie resolution
    tie_body = (
        "Experience: 4 years\n"
        "Skills: Python, FastAPI\n"
        "Education: B.Sc Computer Science\n"
        "Expected Salary: 125000\n"
    )
    r_tie1 = ("Dan Alpha\ndan.alpha@example.com\n" + tie_body).encode("utf-8")
    r_tie2 = ("Eva Beta\neva.beta@example.com\n" + tie_body).encode("utf-8")

    # Executable payload disguised as .txt
    r_exe = b"MZ\x90\x00This is not a resume"

    res = client.post(
        "/api/process-resumes",
        data={
            "role": "Senior Backend Engineer",
            "job_description": "Seeking Python, FastAPI, PostgreSQL, Docker experience.",
            "salary_min": "100000",
            "salary_max": "150000",
            "selected_model_id": "builtin:heuristic",
        },
        files=[
            ("resumes", ("alice_v1.txt", r1, "text/plain")),
            ("resumes", ("alice_v2.txt", r1_dup, "text/plain")),
            ("resumes", ("bob.txt", r_high_sal, "text/plain")),
            ("resumes", ("carol.txt", r_cp1252, "text/plain")),
            ("resumes", ("dan.txt", r_tie1, "text/plain")),
            ("resumes", ("eva.txt", r_tie2, "text/plain")),
            ("resumes", ("malware.txt", r_exe, "text/plain")),
        ],
    )
    assert res.status_code == 200, res.text
    body = res.json()

    summary = body["summary"]
    assert summary["duplicates_merged"] == 1
    assert summary["excluded_by_salary"] == 1
    assert summary["processed_candidates"] == 5
    assert summary["total_files"] == 7

    cands = body["candidates"]
    valid_cands = [c for c in cands if c["decision"] != "invalid"]
    invalid_cands = [c for c in cands if c["decision"] == "invalid"]
    assert len(invalid_cands) == 1
    assert invalid_cands[0]["file_name"] == "malware.txt"

    # Uniqueness: all valid scores strictly unique!
    scores = [c["score"] for c in valid_cands]
    assert len(scores) == len(set(scores))

    # Alice got Redis merged from duplicate submission
    alice = next(c for c in valid_cands if c["email"] == "alice.johnson@example.com")
    assert "Redis" in alice["skills"]
    assert alice["merged_duplicate_ids"] == ["alice_v2.txt"]
    assert alice["audit"]["duplicate_cluster"] == ["alice_v2.txt"]
    assert "email" in alice["audit"]["anonymization"]

    # Bob got salary_mismatch decision and tailored template
    bob = next(c for c in valid_cands if c["email"] == "bob@example.com")
    assert bob["decision"] == "salary_mismatch"
    assert bob["salary_status"] == "out_of_range"
    assert "Compensation Alignment" in bob["communication"]["subject"]

    # Carol got needs_clarification (missing salary)
    carol = next(c for c in valid_cands if c["email"] == "carol@example.com")
    assert carol["decision"] == "needs_clarification"

    # Check only 5 canonical files saved to disk (no orphan duplicate or invalid file)
    stored_files = list(isolated_env["uploads_dir"].iterdir())
    assert len(stored_files) == 5

    # Verify DB persistence for Rankings, AuditLogs, and synced scores
    with isolated_env["SessionLocal"]() as db:
        assert db.query(Candidate).count() == 5
        assert db.query(Ranking).count() == 5
        assert db.query(AuditLog).count() == 5
        db_scores = [c.score for c in db.query(Candidate).all()]
        assert len(db_scores) == len(set(db_scores))

    # Check batch history reload
    batch_id = body["batch_id"]
    batches_res = client.get("/api/batches")
    assert batches_res.status_code == 200
    assert any(b["id"] == batch_id for b in batches_res.json())

    reload_res = client.get(f"/api/batches/{batch_id}")
    assert reload_res.status_code == 200
    assert len(reload_res.json()["candidates"]) == 5


def test_notes_pool_decision_counterfactuals_and_csv_security(client):
    sample_resume = (
        "Jordan Taylor\n"
        "jordan@example.com\n"
        "Skills: Python, FastAPI\n"
        "Expected Salary: 120000\n"
    ).encode("utf-8")

    res = client.post(
        "/api/process-resumes",
        data={"role": "=CMD|'/C calc'!A0", "salary_min": "100000", "salary_max": "150000"},
        files=[("resumes", ("jordan.txt", sample_resume, "text/plain"))],
    )
    assert res.status_code == 200
    cand_id = res.json()["candidates"][0]["id"]
    batch_id = res.json()["batch_id"]

    # Saving note for nonexistent candidate -> 404
    assert client.post("/api/save-note", json={"candidate_id": "99999", "notes": "hello"}).status_code == 404

    # Save formula-like note for real candidate -> syncs to pool & sanitized in CSV
    save_res = client.post("/api/save-note", json={"candidate_id": cand_id, "notes": "=SUM(A1:A2)"})
    assert save_res.status_code == 200

    # Move to under_consideration pool
    dec_res = client.put(f"/api/candidates/{cand_id}/decision", json={"decision": "under_consideration"})
    assert dec_res.status_code == 200

    pool_res = client.get("/api/pool/candidates?decision=under_consideration")
    assert pool_res.status_code == 200
    pool_cands = pool_res.json()
    assert len(pool_cands) == 1
    assert pool_cands[0]["notes"] == "=SUM(A1:A2)"

    # Recompute counterfactuals endpoint
    cf_res = client.get(f"/api/candidates/{cand_id}/counterfactuals")
    assert cf_res.status_code == 200
    assert cf_res.json()["candidate_id"] == cand_id

    # Finalize pool
    fin_res = client.post("/api/pool/finalize", json={"shortlisted_ids": [cand_id]})
    assert fin_res.status_code == 200
    assert fin_res.json()["shortlisted_count"] == 1
    assert fin_res.json()["rejected_count"] == 0

    # Export CSV — verify formula injection neutralized on both job_title and notes
    csv_res = client.get(f"/api/export-candidates/{batch_id}")
    assert csv_res.status_code == 200
    assert "'=CMD|'/C calc'!A0" in csv_res.text
    assert "'=SUM(A1:A2)" in csv_res.text

    # Path traversal blocked on upload download
    assert client.get("/api/uploads/../../settings.py").status_code in (400, 404)


def test_api_key_auth_and_send_email_endpoint(client, isolated_env, monkeypatch):
    monkeypatch.setattr(api_module.settings, "API_KEY", "super-secret-key")
    monkeypatch.setattr(api_module.settings, "RESEND_API_KEY", "re_test_key")

    async def fake_resend(*args, **kwargs):
        return None

    monkeypatch.setattr(api_module.email_service, "_send_via_resend", fake_resend)

    # Protected route rejects missing API key, while public /health stays open
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/batches").status_code == 401

    headers = {"X-API-Key": "super-secret-key"}
    resume = b"Taylor Swift\ntaylor@example.com\nSkills: Python\nExpected Salary: 120000\n"
    res = client.post(
        "/api/process-resumes",
        headers=headers,
        data={"role": "Backend Engineer", "salary_min": "100000", "salary_max": "150000"},
        files=[("resumes", ("taylor.txt", resume, "text/plain"))],
    )
    assert res.status_code == 200
    cand_id = res.json()["candidates"][0]["id"]

    send_res = client.post(
        "/api/send-email",
        headers=headers,
        json={
            "candidate_id": cand_id,
            "subject": "Next steps",
            "body": "We would love to chat!",
            "hr_email": "recruiter@company.com",
            "hr_name": "Priya",
        },
    )
    assert send_res.status_code == 200
    assert send_res.json()["data"]["status"] == "sent"


def test_github_scraper_persists_projects_and_merges_email(client, isolated_env, monkeypatch):
    def fake_get(url, headers=None, timeout=10):
        if url.endswith("/repos?sort=pushed&per_page=15"):
            return SimpleNamespace(
                status_code=200,
                json=lambda: [
                    {
                        "name": "awesome-api",
                        "html_url": "https://github.com/octodev/awesome-api",
                        "description": "High-performance FastAPI async microservice template",
                        "language": "Python",
                        "topics": ["fastapi", "docker"],
                        "stargazers_count": 14,
                        "forks_count": 3,
                        "archived": False,
                        "fork": False,
                        "size": 420,
                    }
                ],
            )
        if url.endswith("/users/octodev"):
            return SimpleNamespace(status_code=200, json=lambda: {"email": "octodev@example.com"})
        return SimpleNamespace(status_code=404, json=lambda: {})

    monkeypatch.setattr(requests, "get", fake_get)

    # Also test scraper direct call + fallback note on failed scrape
    scraper = GitHubScraper()
    profile = scraper.analyze_profile("https://github.com/octodev")
    assert profile["source"] == "github_api"
    assert profile["email"] == "octodev@example.com"
    assert profile["repositories"][0]["readme_quality_score"] > 50

    # Resume missing email, but has GitHub URL -> merges GitHub email & persists Project row!
    resume = (
        "Octo Dev\n"
        "GitHub: https://github.com/octodev\n"
        "Skills: Python, FastAPI, Docker\n"
        "Experience: 4 years\n"
        "Expected Salary: 130000\n"
    ).encode("utf-8")
    res = client.post(
        "/api/process-resumes",
        data={"role": "Backend Engineer", "salary_min": "100000", "salary_max": "150000"},
        files=[("resumes", ("octo.txt", resume, "text/plain"))],
    )
    assert res.status_code == 200
    cand = res.json()["candidates"][0]
    assert cand["email"] == "octodev@example.com"
    assert cand["github"]["success"] is True
    assert len(cand["github"]["repos"]) == 1

    with isolated_env["SessionLocal"]() as db:
        assert db.query(Project).count() == 1


def test_email_service_strips_header_injection_and_passes_reply_to(isolated_env, monkeypatch):
    svc = EmailService()
    monkeypatch.setattr(api_module.settings, "RESEND_API_KEY", "re_test_key")
    monkeypatch.setattr(api_module.settings, "PLATFORM_FROM_EMAIL", "TalentLens <no-reply@talentlens.app>")

    captured = {}

    async def fake_resend(recipient, subject, body, *, reply_to=None, sender_name=None):
        captured["recipient"] = recipient
        captured["subject"] = subject
        captured["reply_to"] = reply_to
        captured["from"] = svc._format_from_header(api_module.settings.PLATFORM_FROM_EMAIL, sender_name)

    monkeypatch.setattr(svc, "_send_via_resend", fake_resend)

    with isolated_env["SessionLocal"]() as db:
        email_row = asyncio.run(
            svc.send_email(
                candidate_id=1,
                recipient_email="cand@example.com\r\nBcc: evil@attacker.com",
                subject="Interview\r\nX-Injected: yes",
                body="Hello",
                email_type="shortlist",
                db=db,
                reply_to="hr@company.com\nCc: bad@attacker.com",
                sender_name='Priya\r\n"Evil"',
                commit=False,
            )
        )
        assert email_row.status == "sent"
        assert "\r" not in captured["subject"] and "\n" not in captured["subject"]
        assert "\r" not in captured["recipient"] and "\n" not in captured["recipient"]
        assert "\r" not in captured["reply_to"] and "\n" not in captured["reply_to"]
        assert captured["from"].startswith("Priya Evil via TalentLens <")

