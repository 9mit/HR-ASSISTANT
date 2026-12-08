"""FastAPI application and REST endpoints."""
import asyncio
import csv
import io
import json
import logging
import os
import re
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Optional

import httpx
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func
from sqlalchemy.orm import Session

from .audit import AuditService
from .counterfactual import CounterfactualEngine, build_ranking_inputs_from_candidate
from .database import get_db, init_db
from .email_service import email_service
from .llm_service import BUILTIN_MODEL_ID, LLMAnalysis, LLMService
from .models import Batch, Candidate, Email, Note, Project, Ranking, RankingDecision
from .parser import ResumeParser
from .ranking import (
    RankingEngine,
    check_batch_score_uniqueness,
    extract_resume_projects,
    extract_role_and_jd_skills,
    generate_interview_questions,
)
from .scraper import GitHubScraper
from .schemas import (
    ApiMessage,
    BatchListItem,
    BatchSummary,
    CandidateAudit,
    CandidateCommunication,
    CandidateRecord,
    CandidateResponse,
    CounterfactualLever,
    CounterfactualResponse,
    EmailStatusResponse,
    FinalizePoolRequest,
    GitHubAnalysis,
    GitHubRepo,
    LocalModelCatalogResponse,
    ParsedResume,
    ProcessResumesResponse,
    SalaryRange,
    SaveNotesRequest,
    ScoreFactor,
    SendEmailRequest,
    SetDecisionRequest,
    SetTargetRequest,
)
from .security import (
    ApiKeyDep,
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    public_error_detail,
    register_exception_handlers,
    safe_upload_path,
    validate_decision,
    validate_magic_bytes,
    validate_note_content,
    validate_role,
    validate_salary_range,
    validate_upload_file,
)
from .settings import get_api_key_for_provider, settings
from .utils import (
    alias_from_index,
    compact_whitespace,
    normalize_skill,
    parse_salary_value,
    safe_format,
    sanitize_csv_cell,
    sanitize_filename,
    unique_preserve_order,
)

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def _keep_awake():
    """Background ping to prevent Hugging Face Spaces from sleeping in production."""
    hf_url = os.environ.get("HF_SPACE_HEALTH_URL", "")
    if not hf_url:
        return
    async with httpx.AsyncClient() as client:
        while True:
            try:
                await client.get(hf_url, timeout=10.0)
                logger.info("Anti-sleep ping successful")
            except Exception:
                pass
            await asyncio.sleep(600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifecycle manager for the FastAPI application."""
    logger.info("Starting up TalentLens API...")
    init_db()
    logger.info("Database initialized successfully")

    task = None
    if not settings.DEBUG:
        task = asyncio.create_task(_keep_awake())

    yield

    logger.info("Shutting down TalentLens API...")
    if task:
        task.cancel()


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="Bias-free HR Ranking System",
    lifespan=lifespan,
)

# Security middleware (order: last added = outermost)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(
    RateLimitMiddleware,
    max_requests=settings.RATE_LIMIT_REQUESTS,
    window_seconds=settings.RATE_LIMIT_WINDOW_SECONDS,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_credentials=bool(settings.allowed_origins_list),
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-API-Key", "X-Ephemeral-Keys", "Authorization"],
    expose_headers=["Content-Disposition"],
    max_age=600,
)
register_exception_handlers(app)

public_router = APIRouter(prefix="/api")
api_router = APIRouter(prefix="/api", dependencies=[ApiKeyDep])

# Initialize services
resume_parser = ResumeParser()
github_scraper = GitHubScraper()
ranking_engine = RankingEngine()
counterfactual_engine = CounterfactualEngine(ranking_engine)
audit_service = AuditService()
llm_service = LLMService()

uploads_dir = Path(__file__).resolve().parent.parent / "uploads"
uploads_dir.mkdir(parents=True, exist_ok=True)


def _parse_ephemeral_keys(header_value: str | None) -> dict | None:
    """Parse X-Ephemeral-Keys header ("KEY=VAL,KEY2=VAL2"). Never logged or persisted."""
    if not header_value:
        return None
    keys: dict[str, str] = {}
    for part in header_value.split(","):
        if "=" in part:
            key, _, value = part.partition("=")
            key = key.strip()
            value = value.strip()
            if key and value:
                keys[key] = value
    return keys if keys else None


def _parse_skill_list(raw: str | None) -> list[str]:
    if not raw or not raw.strip():
        return []
    stripped = raw.strip()
    if stripped.startswith("["):
        try:
            loaded = json.loads(stripped)
            if isinstance(loaded, list):
                return unique_preserve_order(str(item) for item in loaded if item)
        except json.JSONDecodeError:
            pass
    parts = re.split(r"[,;\n]+", stripped)
    return unique_preserve_order(parts)


def _build_missing_info_flags(parsed_payload: dict[str, Any]) -> list[str]:
    flags: list[str] = []
    if not parsed_payload.get("email"):
        flags.append("missing_email")
    if not parsed_payload.get("experience_years"):
        flags.append("missing_experience_years")
    if parsed_payload.get("salary_expectation") is None:
        flags.append("missing_salary_expectation")
    if not parsed_payload.get("skills"):
        flags.append("missing_skills")
    return flags


def _merge_parsed_resume(parsed_resume: ParsedResume, local_analysis: LLMAnalysis | None) -> ParsedResume:
    if not local_analysis:
        return parsed_resume

    payload = parsed_resume.model_dump()
    updates = local_analysis.parsed_updates or {}

    # Update only safe, non-PII structured fields from redacted analysis
    for field in ("education", "experience_summary", "github_url", "portfolio_url"):
        val = updates.get(field)
        if isinstance(val, str) and val.strip() and "[REDACTED" not in val:
            payload[field] = val.strip()

    if updates.get("experience_years") is not None:
        try:
            exp = float(updates["experience_years"])
            if 0 <= exp <= 45:
                payload["experience_years"] = round(exp, 1)
        except (TypeError, ValueError):
            pass

    if updates.get("salary_expectation") is not None:
        raw_sal = updates["salary_expectation"]
        sal = None
        if isinstance(raw_sal, (int, float)):
            sal = float(raw_sal)
        else:
            sal = parse_salary_value(str(raw_sal))
        if sal is not None and sal > 0:
            payload["salary_expectation"] = sal

    extra_skills = updates.get("skills") if isinstance(updates.get("skills"), list) else []
    extra_certs = updates.get("certifications") if isinstance(updates.get("certifications"), list) else []
    payload["skills"] = unique_preserve_order((payload.get("skills") or []) + [str(s) for s in extra_skills if s])
    payload["certifications"] = unique_preserve_order((payload.get("certifications") or []) + [str(c) for c in extra_certs if c])
    payload["missing_info_flags"] = _build_missing_info_flags(payload)
    return ParsedResume(**payload)


def _salary_status(parsed_resume: ParsedResume, decision: RankingDecision | str) -> str:
    normalized_decision = decision.value if isinstance(decision, RankingDecision) else str(decision)
    if parsed_resume.salary_expectation is None:
        return "missing_expectation"
    if normalized_decision in {"salary_mismatch", "needs_clarification"}:
        return "out_of_range"
    return "within_range"


def _candidate_summary(ranking_result: dict[str, Any], local_analysis: LLMAnalysis | None) -> str:
    base_summary = compact_whitespace(ranking_result.get("explanation", ""))
    if not local_analysis:
        return base_summary

    parts = [local_analysis.summary, base_summary]
    recommendation = local_analysis.recommendation
    label = local_analysis.backend_label or "Local AI"
    if recommendation:
        parts.append(f"{label} recommendation: {recommendation.replace('_', ' ')}.")
    return " ".join(part for part in parts if part)


def _are_duplicates(a: ParsedResume, b: ParsedResume) -> bool:
    """Determine if two parsed resumes represent the same candidate."""
    if a.email and b.email and a.email.strip().lower() == b.email.strip().lower():
        return True

    if a.phone and b.phone:
        digits_a = re.sub(r"\D", "", a.phone)
        digits_b = re.sub(r"\D", "", b.phone)
        if len(digits_a) >= 9 and digits_a == digits_b:
            return True

    if a.github_url and b.github_url:
        gh_a = a.github_url.rstrip("/").split("/")[-1].lower()
        gh_b = b.github_url.rstrip("/").split("/")[-1].lower()
        if gh_a and gh_a == gh_b:
            return True

    if a.name and b.name:
        name_a = compact_whitespace(a.name).lower()
        name_b = compact_whitespace(b.name).lower()
        if len(name_a.split()) >= 2 and name_a == name_b:
            skills_a = {normalize_skill(s) for s in (a.skills or [])}
            skills_b = {normalize_skill(s) for s in (b.skills or [])}
            if not skills_a or not skills_b:
                return True
            overlap = len(skills_a & skills_b)
            union = len(skills_a | skills_b)
            if union > 0 and (overlap / union) >= 0.45:
                return True

    return False


def _cluster_and_merge_duplicates(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """
    Union-Find duplicate clustering across parsed resumes.
    Merges duplicate submissions into the richest canonical record while preserving
    duplicate filenames for audit transparency.
    """
    n = len(items)
    if n <= 1:
        for item in items:
            item["merged_duplicate_ids"] = []
        return items, 0

    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    for i in range(n):
        for j in range(i + 1, n):
            if _are_duplicates(items[i]["parsed"], items[j]["parsed"]):
                union(i, j)

    clusters: dict[int, list[int]] = {}
    for i in range(n):
        clusters.setdefault(find(i), []).append(i)

    merged_items: list[dict[str, Any]] = []
    duplicates_merged = 0

    for root_idx in sorted(clusters.keys()):
        indices = clusters[root_idx]
        if len(indices) == 1:
            item = items[indices[0]]
            item["merged_duplicate_ids"] = []
            merged_items.append(item)
            continue

        # Pick canonical submission with highest information richness
        def richness(idx: int) -> tuple[int, int]:
            p: ParsedResume = items[idx]["parsed"]
            fields = sum(
                1 for v in (p.name, p.email, p.phone, p.education, p.experience_years, p.salary_expectation, p.github_url)
                if v is not None
            )
            return (fields + len(p.skills), len(p.raw_text))

        ordered = sorted(indices, key=richness, reverse=True)
        primary = items[ordered[0]]
        primary_parsed: ParsedResume = primary["parsed"]
        merged_payload = primary_parsed.model_dump()
        merged_names: list[str] = []

        for dup_idx in ordered[1:]:
            dup_item = items[dup_idx]
            dup_parsed: ParsedResume = dup_item["parsed"]
            merged_names.append(dup_item["file_name"])

            for scalar_field in (
                "name", "email", "phone", "education", "experience_summary",
                "github_url", "portfolio_url", "address",
            ):
                if not merged_payload.get(scalar_field) and getattr(dup_parsed, scalar_field):
                    merged_payload[scalar_field] = getattr(dup_parsed, scalar_field)

            if merged_payload.get("experience_years") is None and dup_parsed.experience_years is not None:
                merged_payload["experience_years"] = dup_parsed.experience_years
            if merged_payload.get("salary_expectation") is None and dup_parsed.salary_expectation is not None:
                merged_payload["salary_expectation"] = dup_parsed.salary_expectation

            merged_payload["skills"] = unique_preserve_order((merged_payload.get("skills") or []) + (dup_parsed.skills or []))
            merged_payload["certifications"] = unique_preserve_order((merged_payload.get("certifications") or []) + (dup_parsed.certifications or []))
            merged_payload["redactions_applied"] = unique_preserve_order((merged_payload.get("redactions_applied") or []) + (dup_parsed.redactions_applied or []))

        merged_payload["missing_info_flags"] = _build_missing_info_flags(merged_payload)
        primary["parsed"] = ParsedResume(**merged_payload)
        primary["merged_duplicate_ids"] = merged_names
        duplicates_merged += len(merged_names)
        merged_items.append(primary)

    return merged_items, duplicates_merged


def _candidate_orm_to_fallback_record(c: Candidate, notes_text: str = "") -> dict[str, Any]:
    """Build a frontend-compatible record dict when raw_record is missing."""
    return {
        "id": str(c.id),
        "alias": c.alias,
        "name": c.name,
        "email": c.email,
        "education": c.education if isinstance(c.education, str) else None,
        "experience_years": None,
        "experience_summary": c.experience if isinstance(c.experience, str) else None,
        "skills": list(c.skills or []),
        "certifications": list(c.certifications or []),
        "github_url": c.github_url,
        "portfolio_url": c.portfolio_url,
        "salary_expectation": c.salary_min,
        "salary_status": "unknown",
        "score": float(c.score or 0.0),
        "decision": c.decision or "review",
        "summary": "",
        "matched_skills": [],
        "missing_skills": [],
        "missing_info_flags": [],
        "interview_questions": [],
        "communication": None,
        "audit": None,
        "counterfactuals": [],
        "github": None,
        "resume_projects": [],
        "redacted_preview": None,
        "file_name": c.alias,
        "stored_file": None,
        "error": None,
        "merged_duplicate_ids": [],
        "notes": notes_text,
    }


def _sync_notes_map(candidate_ids: list[int], db: Session) -> dict[int, str]:
    if not candidate_ids:
        return {}
    notes = db.query(Note).filter(Note.candidate_id.in_(candidate_ids)).all()
    return {n.candidate_id: n.content for n in notes}


# ============ Health & Discovery (Public) ============

@public_router.get("/health")
async def health_check() -> dict[str, Any]:
    """Health check endpoint."""
    return {
        "status": "healthy",
        "message": "HR Ranking System is running",
        "version": settings.APP_VERSION,
    }


@public_router.get("/local-models", response_model=LocalModelCatalogResponse)
async def list_local_models(
    x_ephemeral_keys: Optional[str] = Header(None),
) -> LocalModelCatalogResponse:
    """Return built-in, local Ollama, and cloud LLM model options with key status."""
    ephemeral_keys = _parse_ephemeral_keys(x_ephemeral_keys)
    models = await llm_service.list_models(ephemeral_keys=ephemeral_keys)
    return LocalModelCatalogResponse(
        default_model_id=llm_service.resolve_model(None).id,
        models=models,
    )


@public_router.get("/email-status", response_model=EmailStatusResponse)
@public_router.get("/smtp-status", response_model=EmailStatusResponse)
async def get_email_status() -> EmailStatusResponse:
    """Return whether outbound email is configured and auto-send is permitted."""
    configured = email_service.is_configured
    api_key_set = bool((settings.API_KEY or "").strip())
    if not configured:
        note = "No SMTP or Resend key configured. Emails are saved as drafts / opened client-side."
    elif not api_key_set:
        note = f"Configured via {email_service.provider_name.upper()}, but server API_KEY is empty so automated dispatch is gated."
    else:
        note = f"Ready to send automated emails via {email_service.provider_name.upper()}."

    return EmailStatusResponse(
        configured=configured,
        provider=email_service.provider_name,  # type: ignore[arg-type]
        from_email=email_service.from_address,
        auto_send_allowed=configured and api_key_set,
        note=note,
    )


# ============ Unified Processing (Frontend Entry Point) ============

@api_router.post("/process-resumes", response_model=ProcessResumesResponse)
async def process_resumes(
    role: str = Form(...),
    salary_min: float = Form(...),
    salary_max: float = Form(...),
    job_description: str | None = Form(None),
    required_skills: str | None = Form(None),
    preferred_skills: str | None = Form(None),
    selected_model_id: str | None = Form(None),
    auto_send_emails: bool = Form(False),
    company_name: str | None = Form(None),
    hr_email: str | None = Form(None),
    hr_name: str | None = Form(None),
    resumes: List[UploadFile] = File(...),
    x_ephemeral_keys: Optional[str] = Header(None),
    db: Session = Depends(get_db),
) -> ProcessResumesResponse:
    """Unified endpoint to parse, deduplicate, analyze, rank, audit, and notify candidates."""
    if len(resumes) > settings.MAX_UPLOAD_FILES:
        raise HTTPException(
            status_code=400,
            detail=f"Maximum {settings.MAX_UPLOAD_FILES} files per batch",
        )

    if auto_send_emails:
        if not (settings.API_KEY or "").strip():
            raise HTTPException(
                status_code=403,
                detail="Auto-send email requires API_KEY to be configured on the server",
            )
        if not email_service.is_configured:
            raise HTTPException(
                status_code=400,
                detail="Auto-send requires SMTP or Resend to be configured. Emails will remain drafts otherwise.",
            )
        if not hr_email or len(hr_email) > 254:
            raise HTTPException(status_code=400, detail="Valid hr_email is required for auto-send")
        try:
            from email_validator import EmailNotValidError, validate_email
            validate_email(hr_email, check_deliverability=False)
        except EmailNotValidError:
            raise HTTPException(status_code=400, detail="Invalid hr_email format")

    role = validate_role(role)
    salary_min, salary_max = validate_salary_range(salary_min, salary_max)
    ephemeral_keys = _parse_ephemeral_keys(x_ephemeral_keys)
    parsed_required = _parse_skill_list(required_skills)
    parsed_preferred = _parse_skill_list(preferred_skills)

    return await _run_candidate_pipeline(
        role=role,
        salary_min=salary_min,
        salary_max=salary_max,
        job_description=(job_description or "").strip() or None,
        explicit_required_skills=parsed_required,
        explicit_preferred_skills=parsed_preferred,
        selected_model_id=selected_model_id,
        resumes=resumes,
        db=db,
        ephemeral_keys=ephemeral_keys,
        auto_send_emails=auto_send_emails,
        company_name=company_name,
        hr_email=hr_email,
        hr_name=hr_name,
    )


async def _run_candidate_pipeline(
    role: str,
    salary_min: float,
    salary_max: float,
    selected_model_id: str | None,
    resumes: List[UploadFile],
    db: Session,
    ephemeral_keys: dict | None = None,
    auto_send_emails: bool = False,
    company_name: str | None = None,
    hr_email: str | None = None,
    hr_name: str | None = None,
    job_description: str | None = None,
    explicit_required_skills: list[str] | None = None,
    explicit_preferred_skills: list[str] | None = None,
) -> ProcessResumesResponse:
    """Core logic for the candidate screening pipeline."""
    try:
        required_skills = extract_role_and_jd_skills(
            role=role,
            job_description=job_description,
            explicit_required=explicit_required_skills,
        )
        preferred_skills = unique_preserve_order(explicit_preferred_skills or [])

        batch = Batch(
            job_title=role,
            job_description=job_description,
            salary_min=salary_min,
            salary_max=salary_max,
            required_skills=required_skills,
            preferred_skills=preferred_skills,
        )
        db.add(batch)
        db.commit()
        db.refresh(batch)

        selected_model = llm_service.resolve_model(selected_model_id)
        requested_provider_key = (
            True
            if selected_model.provider in ("builtin", "ollama")
            else bool(get_api_key_for_provider(selected_model.provider, ephemeral_keys))
        )
        chosen_backend_label = selected_model.label

        # Step 1: Validate & parse all uploaded files first so duplicates don't pollute disk or DB
        valid_parsed_items: list[dict[str, Any]] = []
        failed_records: list[CandidateRecord] = []

        for idx, file in enumerate(resumes):
            try:
                contents = await file.read()
                safe_name = validate_upload_file(file.filename, len(contents))
                validate_magic_bytes(file.filename or safe_name, contents)
                raw_text = resume_parser.extract_text_from_bytes(file.filename or safe_name, contents)
                parsed_data = resume_parser.parse(file.filename or safe_name, raw_text)
                ext = Path(file.filename or safe_name).suffix.lower()
                valid_parsed_items.append({
                    "orig_idx": idx,
                    "file_name": file.filename or safe_name,
                    "safe_name": safe_name,
                    "ext": ext,
                    "contents": contents,
                    "parsed": parsed_data,
                })
            except Exception as fe:
                logger.error("Failed parsing upload %s: %s", file.filename, str(fe))
                failed_records.append(
                    CandidateRecord(
                        id=f"failed_{idx}",
                        alias=f"Failed-{idx + 1:03d}",
                        score=0.0,
                        decision="invalid",
                        file_name=file.filename or f"file_{idx + 1}",
                        error=public_error_detail(fe) if not settings.DEBUG else str(fe),
                        summary=f"Failed to process {file.filename}",
                    )
                )

        # Step 2: Union-Find duplicate detection & merging
        canonical_items, duplicates_merged = _cluster_and_merge_duplicates(valid_parsed_items)

        candidates_list: list[CandidateRecord] = []
        candidate_orm_map: dict[str, Candidate] = {}
        ranking_orm_map: dict[str, Ranking] = {}
        processed_count = 0
        excluded_by_salary = 0
        missing_info = 0
        local_ai_used_count = 0
        actual_ai_labels: set[str] = set()

        templates = {
            "shortlist": {
                "subject": "Congratulations! Your Application for {job_title}",
                "body": "Dear {candidate_name},\n\nCongratulations! We are pleased to inform you that your application for the {job_title} position at {company_name} has been selected to move forward in our hiring process.\n\nWe were impressed by your background and qualifications. Our hiring team would like to schedule a discussion to learn more about your experience and explore how you could contribute to our team.\n\nPlease reply to this email with your availability for a call in the coming week.\n\nBest regards,\n{company_name} Hiring Team",
            },
            "review": {
                "subject": "Application Update — {job_title}",
                "body": "Dear {candidate_name},\n\nThank you for applying for the {job_title} position at {company_name}. Your application is currently under review by our hiring team.\n\nWe will be in touch with next steps within the next 2 weeks.\n\nBest regards,\n{company_name} Hiring Team",
            },
            "rejected": {
                "subject": "Your Application for {job_title}",
                "body": "Dear {candidate_name},\n\nThank you for your interest in the {job_title} position at {company_name}. After careful consideration of your application, we have decided to move forward with other candidates whose qualifications more closely match our current needs.\n\nWe appreciate the time you invested in our process and encourage you to apply for future openings that align with your skills and experience.\n\nBest regards,\n{company_name} Hiring Team",
            },
            "needs_clarification": {
                "subject": "Additional Information Needed — {job_title}",
                "body": "Dear {candidate_name},\n\nThank you for your interest in the {job_title} position at {company_name}. We would like to clarify a few details from your application before proceeding with our evaluation.\n\nCould you please provide the following information:\n- Your current annual salary expectations\n- Availability for the role\n\nPlease reply to this email with this information.\n\nBest regards,\n{company_name} Hiring Team",
            },
            "salary_mismatch": {
                "subject": "Compensation Alignment — {job_title}",
                "body": "Dear {candidate_name},\n\nThank you for applying for the {job_title} position at {company_name}. We reviewed your profile carefully; however, your stated salary expectations fall outside our approved compensation band for this role.\n\nIf you remain open to discussing compensation within our role range, please reply so our recruiting team can revisit your application.\n\nBest regards,\n{company_name} Hiring Team",
            },
        }

        # Step 3: Process canonical candidates inside isolated savepoints
        for seq_idx, item in enumerate(canonical_items, 1):
            nested = db.begin_nested()
            stored_filepath: Path | None = None
            try:
                parsed_data: ParsedResume = item["parsed"]
                stored_name = f"{uuid.uuid4().hex}{item['ext']}"
                stored_filepath = uploads_dir / stored_name
                stored_filepath.write_bytes(item["contents"])

                # Optional AI Analysis (on PII-redacted text only)
                try:
                    local_analysis = await asyncio.wait_for(
                        llm_service.analyze_resume(
                            model_id=selected_model.id,
                            role=role,
                            salary_min=salary_min,
                            salary_max=salary_max,
                            required_skills=required_skills,
                            job_description=job_description,
                            resume_text=parsed_data.redacted_text or parsed_data.raw_text,
                            parsed_resume=parsed_data.model_dump(),
                            ephemeral_keys=ephemeral_keys,
                        ),
                        timeout=float(settings.LOCAL_LLM_TIMEOUT_SECONDS) + 15.0,
                    )
                except asyncio.TimeoutError:
                    logger.warning("LLM analysis timed out for %s; continuing deterministically", item["safe_name"])
                    local_analysis = None

                parsed_data = _merge_parsed_resume(parsed_data, local_analysis)
                if local_analysis:
                    local_ai_used_count += 1
                    if local_analysis.backend_label:
                        actual_ai_labels.add(local_analysis.backend_label)

                alias = alias_from_index(seq_idx)
                candidate = Candidate(
                    batch_id=batch.id,
                    alias=alias,
                    name=parsed_data.name,
                    email=parsed_data.email,
                    skills=parsed_data.skills,
                    education=parsed_data.education,
                    experience=parsed_data.experience_summary,
                    certifications=parsed_data.certifications,
                    github_url=parsed_data.github_url,
                    portfolio_url=parsed_data.portfolio_url,
                    salary_min=parsed_data.salary_expectation,
                )
                db.add(candidate)
                db.flush()

                # GitHub Intelligence (bounded timeout)
                github_info = None
                if candidate.github_url:
                    try:
                        github_info = await asyncio.wait_for(
                            asyncio.to_thread(github_scraper.analyze_profile, candidate.github_url),
                            timeout=float(settings.GITHUB_SCRAPE_TIMEOUT) * 3 + 5.0,
                        )
                        github_email = github_info.get("email") if github_info else None
                        if github_email and not candidate.email:
                            candidate.email = github_email
                            parsed_data.email = github_email
                            parsed_data.missing_info_flags = _build_missing_info_flags(parsed_data.model_dump())
                    except asyncio.TimeoutError:
                        logger.warning("GitHub timeout for %s", candidate.alias)
                    except Exception as ge:
                        logger.warning("GitHub skip for %s: %s", candidate.alias, str(ge))

                # Persist scraped GitHub Project rows
                gh_repos = (github_info.get("repositories") or []) if github_info else []
                for r in gh_repos:
                    if isinstance(r, dict):
                        db.add(
                            Project(
                                candidate_id=candidate.id,
                                url=str(r.get("url") or candidate.github_url or "")[:500],
                                name=str(r.get("name") or "unknown")[:255],
                                description=r.get("description"),
                                language=r.get("language"),
                                stars=int(r.get("stars") or 0),
                                forks=int(r.get("forks") or 0),
                                readme_quality_score=float(r.get("readme_quality_score") or 0.0),
                                commit_frequency=str(r.get("commit_frequency") or "unknown")[:50],
                            )
                        )

                resume_projects = extract_resume_projects(parsed_data.redacted_text or parsed_data.raw_text)

                job_reqs = {
                    "required_skills": required_skills,
                    "preferred_skills": preferred_skills,
                    "salary_min": salary_min,
                    "salary_max": salary_max,
                }
                c_data = {
                    "skills": candidate.skills,
                    "experience_years": parsed_data.experience_years or 0,
                    "projects": gh_repos,
                    "resume_projects": resume_projects,
                    "certifications": candidate.certifications,
                    "salary_expectation": candidate.salary_min,
                    "education": parsed_data.education,
                    "parsed_resume": parsed_data.redacted_text or parsed_data.raw_text,
                }

                ranking_result = ranking_engine.rank_candidate(c_data, job_reqs)
                decision_value = (
                    ranking_result["decision"].value
                    if isinstance(ranking_result["decision"], RankingDecision)
                    else str(ranking_result["decision"])
                )

                # Persist Ranking row
                ranking_row = Ranking(
                    candidate_id=candidate.id,
                    batch_id=batch.id,
                    skill_match_score=float(ranking_result.get("skill_match_score") or 0.0),
                    experience_score=float(ranking_result.get("experience_score") or 0.0),
                    project_quality_score=float(ranking_result.get("project_quality_score") or 0.0),
                    overall_score=float(ranking_result.get("overall_score") or 0.0),
                    score_breakdown=ranking_result.get("score_breakdown"),
                    decision=decision_value,
                    explanation=ranking_result.get("explanation"),
                )
                db.add(ranking_row)

                # Deterministic Counterfactual fit levers
                cf_levers: list[CounterfactualLever] = []
                try:
                    cf_levers_raw = counterfactual_engine.simulate(c_data, job_reqs)
                    cf_levers = [CounterfactualLever(**lever) for lever in cf_levers_raw]
                except Exception as cf_exc:
                    logger.warning("Counterfactual simulation skipped for %s: %s", candidate.alias, cf_exc)

                candidate.score = ranking_result["overall_score"]
                candidate.decision = decision_value
                missing_info += len(parsed_data.missing_info_flags)

                # Create AuditLog with real redactions & duplicate cluster
                merged_dup_ids: list[str] = item.get("merged_duplicate_ids") or []
                audit_service.create_audit_log(
                    candidate,
                    batch.id,
                    ranking_result,
                    db,
                    redactions_applied=parsed_data.redactions_applied,
                    duplicate_cluster=merged_dup_ids,
                )

                audit_raw = audit_service.get_audit_report(candidate.id, db)
                audit_response = None
                if audit_raw and isinstance(audit_raw, dict):
                    factor_contributions = [
                        ScoreFactor(
                            factor=fc.get("factor", ""),
                            weight=fc.get("weight", 0),
                            raw_score=fc.get("raw_score", 0),
                            contribution=fc.get("contribution", 0),
                            explanation=fc.get("explanation", ""),
                        )
                        for fc in audit_raw.get("factor_contributions", [])
                    ]
                    audit_response = CandidateAudit(
                        overview=audit_raw.get("overview"),
                        decision=audit_raw.get("decision"),
                        scoring_version="v2",
                        anonymization=audit_raw.get("anonymization", []),
                        excluded_inputs=[f for f in ("name", "email", "phone", "address", "gender_markers") if f in parsed_data.redactions_applied],
                        matched_skills=ranking_result.get("matched_skills") or [],
                        factor_contributions=factor_contributions,
                        duplicate_cluster=merged_dup_ids,
                        salary_gate=audit_raw.get("salary_gate"),
                        notes=audit_raw.get("fairness_flags", []),
                        log_entries=audit_raw.get("log_entries", []),
                    )

                # Email communication draft + optional auto-send
                comm_response = None
                if decision_value in templates:
                    tmpl = templates[decision_value]
                    format_kwargs = {
                        "candidate_name": candidate.name or candidate.alias,
                        "job_title": role,
                        "company_name": company_name or "Our Company",
                    }
                    comm_response = CandidateCommunication(
                        subject=safe_format(tmpl["subject"], **format_kwargs),
                        body=safe_format(tmpl["body"], **format_kwargs),
                        status="draft",
                    )

                    if auto_send_emails and candidate.email and email_service.is_configured:
                        email_record = await email_service.send_email(
                            candidate_id=candidate.id,
                            recipient_email=candidate.email,
                            subject=comm_response.subject or "",
                            body=comm_response.body or "",
                            email_type=decision_value,
                            db=db,
                            reply_to=hr_email,
                            sender_name=hr_name,
                            commit=False,
                        )
                        if email_record:
                            comm_response.status = email_record.status

                interview_questions = (
                    local_analysis.interview_questions
                    if local_analysis and local_analysis.interview_questions
                    else generate_interview_questions(
                        role=role,
                        skills=candidate.skills or [],
                        experience_summary=parsed_data.experience_summary,
                        projects=(gh_repos if gh_repos else resume_projects),
                        missing_skills=ranking_result.get("missing_skills") or [],
                    )
                )

                record = CandidateRecord(
                    id=str(candidate.id),
                    alias=candidate.alias,
                    name=candidate.name,
                    email=candidate.email,
                    education=parsed_data.education,
                    experience_years=parsed_data.experience_years,
                    experience_summary=parsed_data.experience_summary,
                    skills=candidate.skills or [],
                    certifications=parsed_data.certifications or [],
                    score=candidate.score or 0.0,
                    decision=decision_value or "review",
                    summary=_candidate_summary(ranking_result, local_analysis),
                    matched_skills=ranking_result.get("matched_skills") or [],
                    missing_skills=ranking_result.get("missing_skills") or [],
                    salary_status=ranking_result.get("salary_status") or _salary_status(parsed_data, decision_value),
                    github=GitHubAnalysis(
                        profile_url=candidate.github_url,
                        success=bool(github_info and github_info.get("source")),
                        scrape_method=(github_info.get("source") or "none") if github_info else "none",
                        fallback_url=github_info.get("fallback_url") if github_info else candidate.github_url,
                        note=github_info.get("note") if github_info else None,
                        primary_languages=github_info.get("primary_languages", []) if github_info else [],
                        project_descriptions=github_info.get("project_descriptions", []) if github_info else [],
                        repos=[
                            GitHubRepo(
                                name=r.get("name", "unknown"),
                                description=r.get("description"),
                                url=r.get("url"),
                                stars=int(r.get("stars") or 0),
                                forks=int(r.get("forks") or 0),
                                primary_language=r.get("language"),
                                commit_frequency=str(r.get("commit_frequency") or "unknown"),
                                readme_quality_score=float(r.get("readme_quality_score") or 0.0),
                            )
                            for r in gh_repos
                            if isinstance(r, dict)
                        ],
                        aggregate_project_quality=float(github_info.get("profile_quality_score") or 0.0) if github_info else 0.0,
                    ) if candidate.github_url else None,
                    github_url=candidate.github_url,
                    portfolio_url=parsed_data.portfolio_url,
                    salary_expectation=parsed_data.salary_expectation,
                    missing_info_flags=parsed_data.missing_info_flags,
                    interview_questions=interview_questions,
                    resume_projects=resume_projects,
                    redacted_preview=(parsed_data.redacted_text[:1500] if parsed_data.redacted_text else None),
                    file_name=item["file_name"],
                    stored_file=stored_name,
                    merged_duplicate_ids=merged_dup_ids,
                    audit=audit_response,
                    counterfactuals=cf_levers,
                    communication=comm_response,
                )

                candidate.raw_record = record.model_dump(mode="json")
                candidate_orm_map[candidate.alias] = candidate
                ranking_orm_map[candidate.alias] = ranking_row

                candidates_list.append(record)
                processed_count += 1
                if decision_value == "salary_mismatch":
                    excluded_by_salary += 1

                nested.commit()

            except Exception as fe:
                nested.rollback()
                if stored_filepath and stored_filepath.exists():
                    try:
                        stored_filepath.unlink()
                    except OSError:
                        pass
                logger.error("Failed candidate %s: %s", item.get("file_name"), str(fe))
                failed_records.append(
                    CandidateRecord(
                        id=f"failed_{item['orig_idx']}",
                        alias=f"Failed-{item['orig_idx'] + 1:03d}",
                        score=0.0,
                        decision="invalid",
                        file_name=item.get("file_name"),
                        error=public_error_detail(fe) if not settings.DEBUG else str(fe),
                        summary=f"Failed to process {item.get('file_name')}",
                    )
                )

        # Batch Score Uniqueness Validation (persisted to both response and DB!)
        fairness_highlights = [
            f"Screening backend: {chosen_backend_label}.",
            "PII redaction ran before any optional AI analysis.",
            "Deterministic scoring remained active for final ranking decisions.",
            "Candidates without GitHub or project descriptions receive a neutral project score (50) — no bias.",
        ]
        if not requested_provider_key and selected_model.provider not in ("builtin", "ollama"):
            fallback_target = ", ".join(sorted(actual_ai_labels)) if actual_ai_labels else "Deterministic Engine"
            fairness_highlights.append(
                f"API key missing for {selected_model.label}; automatically routed to {fallback_target}."
            )
            chosen_backend_label = f"{selected_model.label} → {fallback_target}"

        if failed_records:
            fairness_highlights.append(
                f"Partial failures: {len(failed_records)} of {len(resumes)} files could not be processed."
            )
        if selected_model.id != BUILTIN_MODEL_ID and local_ai_used_count:
            fairness_highlights.append(f"AI enhanced {local_ai_used_count} of {processed_count} processed resumes.")
        if duplicates_merged:
            fairness_highlights.append(f"Deduplication merged {duplicates_merged} duplicate submission(s) via clustering.")

        rankings_for_validation = [
            {"candidate_id": c.alias, "overall_score": c.score, "decision": c.decision}
            for c in candidates_list
            if c.decision != "invalid"
        ]

        if rankings_for_validation:
            uniqueness_check = check_batch_score_uniqueness(rankings_for_validation)
            if uniqueness_check["adjustments_made"] > 0 and uniqueness_check["fixed_rankings"]:
                score_map = {
                    r["candidate_id"]: r["overall_score"]
                    for r in uniqueness_check["fixed_rankings"]
                }
                for rec in candidates_list:
                    if rec.alias in score_map:
                        new_score = score_map[rec.alias]
                        rec.score = new_score
                        if rec.alias in candidate_orm_map:
                            c_orm = candidate_orm_map[rec.alias]
                            c_orm.score = new_score
                            if isinstance(c_orm.raw_record, dict):
                                updated_raw = dict(c_orm.raw_record)
                                updated_raw["score"] = new_score
                                c_orm.raw_record = updated_raw
                        if rec.alias in ranking_orm_map:
                            ranking_orm_map[rec.alias].overall_score = new_score

            fairness_highlights.append(f"Score Uniqueness: {uniqueness_check['report']}")
            logger.info("Batch %s uniqueness check: %s", batch.id, uniqueness_check["report"])

        db.commit()

        all_candidates = candidates_list + failed_records
        all_candidates.sort(key=lambda x: (x.decision != "invalid", x.score), reverse=True)

        summary = BatchSummary(
            role=role,
            job_description=job_description,
            required_skills=required_skills,
            preferred_skills=preferred_skills,
            salary_range=SalaryRange(minimum=salary_min, maximum=salary_max),
            total_files=len(resumes),
            processed_candidates=processed_count,
            ranked_candidates=processed_count,
            excluded_by_salary=excluded_by_salary,
            missing_info=missing_info,
            duplicates_merged=duplicates_merged,
            model_backend=chosen_backend_label,
            selected_model_id=selected_model.id,
            selected_model_label=chosen_backend_label,
            generated_at=datetime.now(timezone.utc),
            fairness_highlights=fairness_highlights,
        )

        return ProcessResumesResponse(
            batch_id=str(batch.id),
            summary=summary,
            candidates=all_candidates,
        )

    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("Pipeline error: %s", str(e))
        raise HTTPException(status_code=500, detail=public_error_detail(e))


# ============ Batch History & Candidate Endpoints ============

@api_router.get("/batches", response_model=List[BatchListItem])
async def list_batches(db: Session = Depends(get_db)) -> List[BatchListItem]:
    """List recent screening batches with candidate counts."""
    rows = (
        db.query(Batch, func.count(Candidate.id).label("cnt"))
        .outerjoin(Candidate, Candidate.batch_id == Batch.id)
        .group_by(Batch.id)
        .order_by(Batch.id.desc())
        .limit(30)
        .all()
    )
    return [
        BatchListItem(
            id=str(b.id),
            job_title=b.job_title,
            salary_min=b.salary_min,
            salary_max=b.salary_max,
            required_skills=list(b.required_skills or []),
            preferred_skills=list(b.preferred_skills or []),
            candidate_count=int(cnt or 0),
            created_at=b.created_at,
        )
        for b, cnt in rows
    ]


@api_router.get("/batches/{batch_id}", response_model=ProcessResumesResponse)
async def get_batch(batch_id: int, db: Session = Depends(get_db)) -> ProcessResumesResponse:
    """Reload a previously saved batch with live decisions and notes."""
    batch = db.query(Batch).filter(Batch.id == batch_id).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    candidates = (
        db.query(Candidate)
        .filter(Candidate.batch_id == batch_id)
        .order_by(Candidate.score.desc().nullslast())
        .all()
    )
    notes_map = _sync_notes_map([c.id for c in candidates], db)

    records: list[CandidateRecord] = []
    excluded_by_salary = 0
    missing_info = 0
    duplicates_merged = 0

    for c in candidates:
        note_text = notes_map.get(c.id, "")
        rec_dict = dict(c.raw_record) if isinstance(c.raw_record, dict) else _candidate_orm_to_fallback_record(c, note_text)
        rec_dict["decision"] = c.decision or rec_dict.get("decision", "review")
        if c.score is not None:
            rec_dict["score"] = float(c.score)
        rec_dict["notes"] = note_text
        record = CandidateRecord(**rec_dict)
        records.append(record)

        if record.decision == "salary_mismatch":
            excluded_by_salary += 1
        missing_info += len(record.missing_info_flags)
        duplicates_merged += len(record.merged_duplicate_ids)

    summary = BatchSummary(
        role=batch.job_title,
        job_description=batch.job_description,
        required_skills=list(batch.required_skills or []),
        preferred_skills=list(batch.preferred_skills or []),
        salary_range=SalaryRange(
            minimum=float(batch.salary_min or 0.0),
            maximum=float(batch.salary_max or 0.0),
        ),
        total_files=len(records) + duplicates_merged,
        processed_candidates=len(records),
        ranked_candidates=len(records),
        excluded_by_salary=excluded_by_salary,
        missing_info=missing_info,
        duplicates_merged=duplicates_merged,
        model_backend="Saved Batch",
        selected_model_id=BUILTIN_MODEL_ID,
        selected_model_label="Saved Batch",
        generated_at=batch.created_at,
        fairness_highlights=[
            f"Loaded batch #{batch.id} ({batch.job_title}) with {len(records)} candidate(s).",
            "Decisions and HR notes reflect the latest saved state.",
        ],
    )
    return ProcessResumesResponse(batch_id=str(batch.id), summary=summary, candidates=records)


@api_router.post("/set-target", response_model=ApiMessage)
async def set_target(request: SetTargetRequest, db: Session = Depends(get_db)) -> ApiMessage:
    """Set target job role and requirements."""
    try:
        batch = Batch(
            job_title=request.job_title,
            job_description=request.job_description,
            salary_min=request.salary_min,
            salary_max=request.salary_max,
            required_skills=request.required_skills or [],
            preferred_skills=request.preferred_skills or [],
        )
        db.add(batch)
        db.commit()
        db.refresh(batch)
        return ApiMessage(message="Target role set successfully", data={"batch_id": batch.id})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=public_error_detail(e))


@api_router.get("/candidates/{candidate_id}", response_model=CandidateResponse)
async def get_candidate_profile(candidate_id: int, db: Session = Depends(get_db)) -> CandidateResponse:
    """Get detailed profile for a single candidate."""
    candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found")
    return candidate


@api_router.get("/candidates/{candidate_id}/counterfactuals", response_model=CounterfactualResponse)
async def get_candidate_counterfactuals(
    candidate_id: int,
    db: Session = Depends(get_db),
) -> CounterfactualResponse:
    """Recompute what-if levers that would change this candidate's score/decision."""
    candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found")

    batch = db.query(Batch).filter(Batch.id == candidate.batch_id).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found for candidate")

    raw = candidate.raw_record or {}
    github_block = raw.get("github") or {}
    repos = github_block.get("repos") or []
    github_repos = [
        {
            "name": r.get("name", "unknown"),
            "description": r.get("description"),
            "url": r.get("url"),
            "stars": r.get("stars", 0),
            "forks": r.get("forks", 0),
            "language": r.get("primary_language") or r.get("language"),
            "commit_frequency": r.get("commit_frequency") or "unknown",
            "readme_quality_score": r.get("readme_quality_score", 0),
        }
        for r in repos
        if isinstance(r, dict)
    ]

    c_data = build_ranking_inputs_from_candidate(
        skills=candidate.skills or raw.get("skills"),
        experience_years=raw.get("experience_years"),
        certifications=candidate.certifications or raw.get("certifications"),
        education=candidate.education or raw.get("education"),
        salary_expectation=candidate.salary_min if candidate.salary_min is not None else raw.get("salary_expectation"),
        github_repos=github_repos,
        resume_projects=raw.get("resume_projects") or [],
        parsed_resume=raw.get("redacted_preview") or raw.get("summary") or "",
    )
    job_reqs = {
        "required_skills": batch.required_skills or [],
        "preferred_skills": batch.preferred_skills or [],
        "salary_min": batch.salary_min,
        "salary_max": batch.salary_max,
    }
    levers = [
        CounterfactualLever(**lever)
        for lever in counterfactual_engine.simulate(c_data, job_reqs)
    ]

    if isinstance(raw, dict):
        raw = dict(raw)
        raw["counterfactuals"] = [lever.model_dump(mode="json") for lever in levers]
        candidate.raw_record = raw
        db.commit()

    return CounterfactualResponse(candidate_id=str(candidate.id), levers=levers)


@api_router.post("/save-note")
async def save_note(request: SaveNotesRequest, db: Session = Depends(get_db)) -> ApiMessage:
    """Save HR notes and keep raw_record synced."""
    try:
        c_id = int(request.candidate_id)
        candidate = db.query(Candidate).filter(Candidate.id == c_id).first()
        if not candidate:
            raise HTTPException(status_code=404, detail="Candidate not found")

        content = validate_note_content(request.notes)
        note = db.query(Note).filter(Note.candidate_id == c_id).first()
        if note:
            note.content = content
            note.updated_at = datetime.now(timezone.utc)
        else:
            note = Note(candidate_id=c_id, content=content)
            db.add(note)

        if isinstance(candidate.raw_record, dict):
            rec = dict(candidate.raw_record)
            rec["notes"] = content
            candidate.raw_record = rec

        db.commit()
        return ApiMessage(message="Note saved successfully")
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid candidate id")
    except Exception as e:
        logger.error("Error saving note: %s", str(e))
        raise HTTPException(status_code=500, detail=public_error_detail(e))


@api_router.post("/send-email", response_model=ApiMessage)
async def send_candidate_email(request: SendEmailRequest, db: Session = Depends(get_db)) -> ApiMessage:
    """Send or record an email for an individual candidate via configured backend."""
    if not (settings.API_KEY or "").strip():
        raise HTTPException(
            status_code=403,
            detail="Outbound server email requires API_KEY to be configured on the server",
        )
    if not email_service.is_configured:
        raise HTTPException(
            status_code=400,
            detail="SMTP or Resend is not configured on the server. Use client-side mailto instead.",
        )

    c_id = int(request.candidate_id)
    candidate = db.query(Candidate).filter(Candidate.id == c_id).first()
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found")

    recipient = (request.recipient_email or candidate.email or "").strip()
    if not recipient:
        raise HTTPException(status_code=400, detail="Candidate has no email address")

    try:
        from email_validator import EmailNotValidError, validate_email
        validate_email(recipient, check_deliverability=False)
        if request.hr_email:
            validate_email(request.hr_email, check_deliverability=False)
    except EmailNotValidError:
        raise HTTPException(status_code=400, detail="Invalid email address format")

    record = await email_service.send_email(
        candidate_id=c_id,
        recipient_email=recipient,
        subject=request.subject,
        body=request.body,
        email_type=request.email_type or "custom",
        db=db,
        reply_to=request.hr_email,
        sender_name=request.hr_name,
        commit=True,
    )
    if not record or record.status == "failed":
        raise HTTPException(
            status_code=502,
            detail=record.error_message if record and record.error_message else "Email delivery failed",
        )

    if isinstance(candidate.raw_record, dict):
        rec = dict(candidate.raw_record)
        comm = dict(rec.get("communication") or {})
        comm["subject"] = request.subject
        comm["body"] = request.body
        comm["status"] = record.status
        rec["communication"] = comm
        candidate.raw_record = rec
        db.commit()

    return ApiMessage(
        message=f"Email {record.status} to {recipient}",
        data={"status": record.status, "recipient": recipient},
    )


@api_router.put("/candidates/{candidate_id}/decision")
async def update_decision(candidate_id: int, request: SetDecisionRequest, db: Session = Depends(get_db)):
    """Update a candidate's decision state."""
    candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found")

    validated = validate_decision(request.decision)
    candidate.decision = validated
    if isinstance(candidate.raw_record, dict):
        rec = dict(candidate.raw_record)
        rec["decision"] = validated
        candidate.raw_record = rec

    db.commit()
    return {"success": True, "decision": validated}


@api_router.get("/pool/candidates")
async def get_pool_candidates(
    decision: str,
    batch_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    """Fetch candidates from the pool by their current decision, synced with latest notes."""
    try:
        validated_decision = validate_decision(decision)
        query = db.query(Candidate).filter(Candidate.decision == validated_decision)
        if batch_id is not None:
            query = query.filter(Candidate.batch_id == batch_id)
        candidates = query.order_by(Candidate.score.desc().nullslast()).all()
        notes_map = _sync_notes_map([c.id for c in candidates], db)

        records = []
        for c in candidates:
            note_text = notes_map.get(c.id, "")
            if isinstance(c.raw_record, dict):
                rec = dict(c.raw_record)
                rec["decision"] = c.decision
                if c.score is not None:
                    rec["score"] = float(c.score)
                rec["notes"] = note_text
            else:
                rec = _candidate_orm_to_fallback_record(c, note_text)
            records.append(rec)
        return records
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error fetching pool candidates: %s", str(e))
        raise HTTPException(status_code=500, detail=public_error_detail(e))


@api_router.post("/pool/finalize")
async def finalize_pool(request: FinalizePoolRequest, db: Session = Depends(get_db)):
    """Finalize the pool: shortlist selected IDs, reject all other under_consideration candidates."""
    pool = db.query(Candidate).filter(Candidate.decision == "under_consideration").all()
    selected_set = set(request.shortlisted_ids)

    shortlisted_count = 0
    rejected_count = 0
    for c in pool:
        if str(c.id) in selected_set:
            new_dec = "shortlist"
            shortlisted_count += 1
        else:
            new_dec = "rejected"
            rejected_count += 1
        c.decision = new_dec
        if isinstance(c.raw_record, dict):
            rec = dict(c.raw_record)
            rec["decision"] = new_dec
            c.raw_record = rec

    db.commit()
    return {
        "success": True,
        "shortlisted_count": shortlisted_count,
        "rejected_count": rejected_count,
        "message": f"Shortlisted {shortlisted_count} candidate(s). Rejected {rejected_count} remaining candidate(s).",
    }


@api_router.get("/export-candidates/{batch_id}")
async def export_candidates(batch_id: int, db: Session = Depends(get_db)):
    """Export candidates for a batch as a formula-injection-safe CSV file."""
    batch = db.query(Batch).filter(Batch.id == batch_id).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    candidates = (
        db.query(Candidate)
        .filter(Candidate.batch_id == batch_id)
        .order_by(Candidate.score.desc().nullslast())
        .all()
    )

    candidate_ids = [c.id for c in candidates]
    sent_emails_map: dict[int, bool] = {}
    if candidate_ids:
        sent_emails = (
            db.query(Email)
            .filter(Email.candidate_id.in_(candidate_ids), Email.status == "sent")
            .all()
        )
        sent_emails_map = {e.candidate_id: True for e in sent_emails}
    notes_map = _sync_notes_map(candidate_ids, db)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Alias",
        "Candidate Name",
        "Email",
        "Score",
        "Status",
        "Job Title",
        "Experience (Years)",
        "Salary Expectation",
        "Salary Gate",
        "Skills",
        "Email Sent",
        "Notes",
    ])

    for c in candidates:
        has_email_sent = c.id in sent_emails_map
        raw = c.raw_record if isinstance(c.raw_record, dict) else {}
        exp_years = raw.get("experience_years")
        salary_status = raw.get("salary_status", "unknown")

        decision_label = {
            "shortlist": "Shortlisted",
            "review": "Under Review",
            "under_consideration": "Under Consideration",
            "rejected": "Rejected",
            "needs_clarification": "Needs Clarification",
            "salary_mismatch": "Salary Mismatch",
            "invalid": "Invalid",
        }.get(c.decision or "", c.decision or "Unknown")

        writer.writerow([
            sanitize_csv_cell(c.alias),
            sanitize_csv_cell(c.name or c.alias),
            sanitize_csv_cell(c.email or "Not found"),
            f"{c.score:.1f}" if c.score is not None else "N/A",
            sanitize_csv_cell(decision_label),
            sanitize_csv_cell(batch.job_title),
            f"{exp_years:g}" if exp_years is not None else "N/A",
            f"{c.salary_min:,.0f}" if c.salary_min is not None else "N/A",
            sanitize_csv_cell(str(salary_status).replace("_", " ")),
            sanitize_csv_cell(", ".join(c.skills[:10]) if c.skills else "N/A"),
            "Yes" if has_email_sent else "No",
            sanitize_csv_cell(notes_map.get(c.id, "")),
        ])

    output.seek(0)
    safe_title = sanitize_filename(batch.job_title.replace(" ", "_"))[:30]
    filename = f"TalentLens_{safe_title}_{batch.id}.csv"

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@api_router.get("/uploads/{stored_file}")
async def download_upload(stored_file: str):
    """Serve a single uploaded resume with path-traversal protection."""
    path = safe_upload_path(uploads_dir, stored_file)
    download_name = sanitize_filename(path.name)
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=download_name,
        headers={"Content-Disposition": f'attachment; filename="{download_name}"'},
    )


app.include_router(public_router)
app.include_router(api_router)

frontend_build = Path(__file__).resolve().parent.parent.parent / "dist"
if frontend_build.exists():
    app.mount("/", StaticFiles(directory=str(frontend_build), html=True), name="frontend")


if __name__ == "__main__":
    import uvicorn
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(app, host=host, port=port)
