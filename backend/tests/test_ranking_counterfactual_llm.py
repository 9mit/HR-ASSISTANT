import asyncio

from talentlens.counterfactual import CounterfactualEngine
from talentlens.llm_service import LLMService
from talentlens.models import RankingDecision
from talentlens.ranking import (
    RankingEngine,
    check_batch_score_uniqueness,
    extract_role_and_jd_skills,
)


def test_role_and_jd_skill_inference():
    # Generic role infers taxonomy skills instead of returning empty []
    inferred = extract_role_and_jd_skills("Senior Backend Engineer")
    assert len(inferred) >= 4
    assert "Python" in inferred

    # JD extraction picks up explicit stack
    jd_skills = extract_role_and_jd_skills(
        "Platform Engineer",
        job_description="Must know Kubernetes, Terraform, Prometheus, and Go.",
    )
    assert {"Kubernetes", "Terraform", "Prometheus", "Go"} <= set(jd_skills)


def test_salary_gate_distinguishes_missing_and_mismatch():
    engine = RankingEngine()
    job = {"required_skills": ["Python", "FastAPI"], "salary_min": 100_000, "salary_max": 150_000}

    missing_res = engine.rank_candidate(
        {"skills": ["Python", "FastAPI"], "experience_years": 5, "salary_expectation": None},
        job,
    )
    assert missing_res["decision"] == RankingDecision.NEEDS_CLARIFICATION
    assert missing_res["salary_status"] == "missing_expectation"

    high_res = engine.rank_candidate(
        {"skills": ["Python", "FastAPI"], "experience_years": 5, "salary_expectation": 200_000},
        job,
    )
    assert high_res["decision"] == RankingDecision.SALARY_MISMATCH
    assert high_res["salary_status"] == "out_of_range"

    low_res = engine.rank_candidate(
        {"skills": ["Python", "FastAPI"], "experience_years": 5, "salary_expectation": 60_000},
        job,
    )
    assert low_res["decision"] == RankingDecision.SALARY_MISMATCH
    assert low_res["salary_status"] == "out_of_range"


def test_active_github_portfolio_does_not_score_below_neutral():
    engine = RankingEngine()
    job = {"required_skills": ["Python", "FastAPI"], "salary_min": 100_000, "salary_max": 150_000}

    no_github = engine.rank_candidate(
        {"skills": ["Python", "FastAPI"], "experience_years": 4, "salary_expectation": 120_000},
        job,
        apply_tiebreaker=False,
    )
    with_github = engine.rank_candidate(
        {
            "skills": ["Python", "FastAPI"],
            "experience_years": 4,
            "salary_expectation": 120_000,
            "projects": [
                {
                    "name": "fastapi-service",
                    "language": "Python",
                    "stars": 8,
                    "forks": 2,
                    "commit_frequency": "active",
                    "readme_quality_score": 80.0,
                }
            ],
        },
        job,
        apply_tiebreaker=False,
    )
    assert with_github["project_quality_score"] > 50.0
    assert with_github["overall_score"] > no_github["overall_score"]


def test_counterfactual_github_lever_has_positive_delta():
    engine = RankingEngine()
    cf = CounterfactualEngine(engine)
    job = {"required_skills": ["Python", "FastAPI", "Docker"], "salary_min": 100_000, "salary_max": 150_000}

    levers = cf.simulate(
        {
            "skills": ["Python"],
            "experience_years": 2,
            "salary_expectation": 120_000,
            "projects": [],
            "resume_projects": [],
            "certifications": [],
            "education": "B.Tech",
        },
        job,
    )
    gh_levers = [lv for lv in levers if lv["id"] == "github_portfolio"]
    assert len(gh_levers) == 1
    assert gh_levers[0]["delta"] > 0
    assert gh_levers[0]["predicted_score"] > gh_levers[0]["current_score"]


def test_batch_score_uniqueness_resolves_all_ties():
    rankings = [
        {"candidate_id": "Candidate-001", "overall_score": 72.5, "decision": "review"},
        {"candidate_id": "Candidate-002", "overall_score": 72.5, "decision": "review"},
        {"candidate_id": "Candidate-003", "overall_score": 72.5, "decision": "review"},
        {"candidate_id": "Candidate-004", "overall_score": 81.0, "decision": "shortlist"},
    ]
    res = check_batch_score_uniqueness(rankings)
    assert res["is_unique"] is True
    assert res["adjustments_made"] == 2
    scores = [r["overall_score"] for r in res["fixed_rankings"]]
    assert len(scores) == len(set(scores))
    # Untied candidate score untouched
    assert res["fixed_rankings"][3]["overall_score"] == 81.0


def test_llm_service_model_catalog_and_pii_stripping():
    svc = LLMService()

    # Cloud models appear even without server keys (status=missing_key), and flip to ready with ephemeral keys
    models_no_key = asyncio.run(svc.list_models(ephemeral_keys=None))
    gemini_models = [m for m in models_no_key if m.provider == "google"]
    assert len(gemini_models) >= 1
    assert all(m.status == "missing_key" for m in gemini_models)

    models_with_key = asyncio.run(svc.list_models(ephemeral_keys={"GEMINI_API_KEY": "test-key"}))
    gemini_ready = [m for m in models_with_key if m.provider == "google"]
    assert all(m.status == "ready" for m in gemini_ready)

    # Dynamic ollama resolution works for arbitrary model tags
    resolved = svc.resolve_model("ollama:qwen2.5:7b")
    assert resolved.provider == "ollama"
    assert resolved.model_name == "qwen2.5:7b"

    # Prompt strips ALL PII fields
    prompt = svc._build_prompt(
        role="Backend Engineer",
        salary_min=100000,
        salary_max=150000,
        required_skills=["Python"],
        job_description="Build APIs",
        resume_text="Redacted text",
        parsed_resume={
            "name": "Secret Name",
            "email": "secret@example.com",
            "phone": "555-123-4567",
            "address": "123 Secret St",
            "github_url": "https://github.com/secret",
            "portfolio_url": "https://secret.dev",
            "skills": ["Python"],
        },
    )
    assert "Secret Name" not in prompt
    assert "secret@example.com" not in prompt
    assert "555-123-4567" not in prompt
    assert "123 Secret St" not in prompt
