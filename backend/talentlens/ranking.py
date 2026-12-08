"""Candidate ranking and scoring engine."""
from __future__ import annotations

import logging
import math
import re
from typing import Any, Dict, List, Optional

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .models import RankingDecision
from .parser import _EXTRA_SKILL_ALIAS_PATTERNS, _SKILL_PATTERNS
from .utils import normalize_skill, unique_preserve_order

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
# Project & role-skill inference helpers
# ──────────────────────────────────────────────────────────────
PROJECT_ACTION_VERBS = (
    "developed", "built", "created", "designed", "implemented",
    "deployed", "architected", "engineered", "contributed",
    "maintained", "refactored", "migrated", "automated",
    "integrated", "optimized", "launched", "shipped",
)

TECH_KEYWORDS = (
    "react", "angular", "vue", "next.js", "node", "express",
    "django", "flask", "fastapi", "spring", "docker", "kubernetes",
    "aws", "azure", "gcp", "postgres", "mongodb", "redis",
    "graphql", "rest", "microservice", "ci/cd", "machine learning",
    "deep learning", "tensorflow", "pytorch", "api", "database",
    "frontend", "backend", "full-stack", "mobile", "android", "ios",
)

ROLE_SKILL_TAXONOMY: list[tuple[tuple[str, ...], list[str]]] = [
    (("frontend", "front-end", "front end", "ui engineer"), ["React", "TypeScript", "JavaScript", "HTML", "CSS", "Git"]),
    (("backend", "back-end", "back end", "api engineer"), ["Python", "SQL", "REST API", "Docker", "Git", "Microservices"]),
    (("full stack", "fullstack", "full-stack"), ["React", "TypeScript", "Node.js", "Python", "SQL", "REST API", "Docker"]),
    (("machine learning", "ml engineer", "ai engineer", "nlp", "deep learning"), ["Python", "Machine Learning", "PyTorch", "Scikit-Learn", "SQL", "Docker"]),
    (("data scientist", "data science", "analytics"), ["Python", "SQL", "Pandas", "NumPy", "Machine Learning", "Scikit-Learn"]),
    (("data engineer", "etl", "analytics engineer"), ["Python", "SQL", "Spark", "Airflow", "PostgreSQL", "AWS"]),
    (("devops", "sre", "site reliability", "platform engineer", "cloud engineer", "infrastructure"), ["Docker", "Kubernetes", "AWS", "Terraform", "CI/CD", "Linux"]),
    (("mobile", "ios", "android", "react native", "flutter"), ["React Native", "Flutter", "Android", "Kotlin", "Swift", "Git"]),
    (("qa", "sdet", "test engineer", "automation engineer"), ["Python", "Pytest", "Playwright", "Cypress", "CI/CD", "REST API"]),
    (("product manager", "product management"), ["Product Management", "Agile", "Scrum", "Jira", "SQL"]),
    (("software engineer", "software developer", "sde"), ["Python", "JavaScript", "SQL", "Git", "REST API", "Data Structures"]),
]


def extract_role_and_jd_skills(
    role: str,
    job_description: str | None = None,
    explicit_required: list[str] | None = None,
) -> list[str]:
    """
    Determine required skills from explicit input, role title, job description,
    and fallback role taxonomy using boundary-aware matching.
    """
    if explicit_required:
        cleaned = unique_preserve_order(explicit_required)
        if cleaned:
            return cleaned

    combined_text = "\n".join(part for part in (role, job_description or "") if part)
    detected: list[str] = []

    for skill, pattern in _SKILL_PATTERNS:
        if pattern.search(combined_text):
            detected.append(skill)
    for canonical, alias_pat in _EXTRA_SKILL_ALIAS_PATTERNS:
        if alias_pat.search(combined_text):
            detected.append(canonical)

    # Supplement with role taxonomy when few explicit tech keywords appear in role/JD
    role_lower = (role or "").lower()
    if len(detected) < 3:
        for role_hints, defaults in ROLE_SKILL_TAXONOMY:
            if any(hint in role_lower for hint in role_hints):
                detected.extend(defaults)

    return unique_preserve_order(detected)


def extract_resume_projects(resume_text: str) -> List[Dict[str, Any]]:
    """
    Extract project-like descriptions from resume text.
    This ensures candidates without GitHub are still evaluated on their
    project work mentioned in the resume.

    Returns a list of pseudo-project dicts compatible with _score_projects().
    """
    if not resume_text:
        return []

    lines = [line.strip() for line in resume_text.split("\n") if line.strip()]
    projects: list[dict[str, Any]] = []

    for line in lines:
        lowered = line.lower()
        has_action_verb = any(re.search(rf"\b{re.escape(verb)}\b", lowered) for verb in PROJECT_ACTION_VERBS)
        has_tech = any(tech in lowered for tech in TECH_KEYWORDS)

        if has_action_verb and has_tech and len(line) > 30:
            tech_count = sum(1 for tech in TECH_KEYWORDS if tech in lowered)
            verb_count = sum(1 for verb in PROJECT_ACTION_VERBS if re.search(rf"\b{re.escape(verb)}\b", lowered))
            detail_score = min((tech_count * 15) + (verb_count * 10) + (len(line) // 20), 100)

            projects.append({
                "name": line[:60].strip(),
                "description": line,
                "source": "resume",
                "stars": 0,
                "forks": 0,
                "language": None,
                "readme_quality_score": detail_score,
            })

    return projects[:6]


def generate_interview_questions(
    role: str,
    skills: List[str],
    experience_summary: str | None,
    projects: List[Dict[str, Any]],
    missing_skills: List[str] | None = None,
) -> List[str]:
    """Generate tailored interview questions locally based on the candidate's profile."""
    questions: list[str] = []

    role_lower = role.lower()
    if "frontend" in role_lower or "react" in role_lower:
        questions.append("Describe your approach to state management and rendering performance in large frontend apps.")
    elif "backend" in role_lower or "api" in role_lower:
        questions.append("How do you handle database migrations, backward compatibility, and scaling bottlenecks in production?")
    elif "full stack" in role_lower or "fullstack" in role_lower:
        questions.append("Walk me through how you'd design a feature end-to-end, from schema and API to UI state.")
    elif "data" in role_lower or "ml" in role_lower or "machine learning" in role_lower:
        questions.append("How do you validate that a model's offline performance holds up reliably in production?")
    elif "devops" in role_lower or "cloud" in role_lower or "infra" in role_lower:
        questions.append("Describe your approach to zero-downtime deployments and rollback automation.")
    else:
        questions.append(f"What drew you to this {role} position, and which past challenges best prepared you for it?")

    if skills:
        for skill in skills[:2]:
            questions.append(f"Tell me about a challenging production problem you solved using {skill}.")

    if missing_skills:
        gap = ", ".join(missing_skills[:2])
        questions.append(f"This role touches {gap} — what is your closest transferable experience, and how would you ramp up?")

    if projects:
        proj_names = [p.get("name", "your project") for p in projects[:2]]
        for name in proj_names:
            clean_name = str(name)[:50]
            questions.append(f"Can you walk me through the architecture and tradeoffs behind '{clean_name}'?")
    elif experience_summary:
        questions.append("What was the most impactful system or initiative you owned in your recent role, and why?")

    return unique_preserve_order(questions)[:5]


class RankingEngine:
    """Score and rank candidates based on job requirements."""

    def __init__(self):
        self.skill_weight = 0.40
        self.project_weight = 0.30
        self.experience_weight = 0.20
        self.certification_weight = 0.10

    def rank_candidate(
        self,
        candidate_data: Dict[str, Any],
        job_requirements: Dict[str, Any],
        apply_tiebreaker: bool = True,
    ) -> Dict[str, Any]:
        """Rank a single candidate against job requirements."""
        result: Dict[str, Any] = {
            "skill_match_score": 0.0,
            "experience_score": 0.0,
            "project_quality_score": 0.0,
            "overall_score": 0.0,
            "decision": RankingDecision.REJECTED,
            "explanation": "",
            "matched_skills": [],
            "missing_skills": [],
            "salary_status": "unknown",
            "score_breakdown": {},
        }

        try:
            candidate_skills = candidate_data.get("skills", []) or []
            candidate_experience_years = candidate_data.get("experience_years")
            candidate_projects = candidate_data.get("projects", []) or []
            candidate_salary = candidate_data.get("salary_expectation")
            resume_projects = candidate_data.get("resume_projects", []) or []

            required_skills = job_requirements.get("required_skills", []) or []
            preferred_skills = job_requirements.get("preferred_skills", []) or []
            salary_min = job_requirements.get("salary_min")
            salary_max = job_requirements.get("salary_max")

            skill_score, matched_skills, missing_skills = self._score_skill_match_detailed(
                candidate_skills, required_skills, preferred_skills
            )
            experience_score = self._score_experience(candidate_experience_years)
            project_score = self._score_projects_fair(
                github_projects=candidate_projects,
                resume_projects=resume_projects,
            )
            cert_score = self._score_certifications(candidate_data)

            overall_score = round(
                skill_score * self.skill_weight
                + experience_score * self.experience_weight
                + project_score * self.project_weight
                + cert_score * self.certification_weight,
                2,
            )

            result["skill_match_score"] = round(skill_score, 2)
            result["experience_score"] = round(experience_score, 2)
            result["project_quality_score"] = round(project_score, 2)
            result["overall_score"] = overall_score
            result["matched_skills"] = matched_skills
            result["missing_skills"] = missing_skills
            result["score_breakdown"] = {
                "skill": {"score": round(skill_score, 2), "weight": self.skill_weight},
                "experience": {"score": round(experience_score, 2), "weight": self.experience_weight},
                "projects": {"score": round(project_score, 2), "weight": self.project_weight},
                "certifications": {"score": round(cert_score, 2), "weight": self.certification_weight},
            }

            salary_acceptable, salary_explanation, salary_status = self._check_salary(
                candidate_salary, salary_min, salary_max
            )
            result["salary_status"] = salary_status

            if not salary_acceptable:
                if salary_status == "missing_expectation":
                    result["decision"] = RankingDecision.NEEDS_CLARIFICATION
                else:
                    result["decision"] = RankingDecision.SALARY_MISMATCH
                result["explanation"] = salary_explanation
                if apply_tiebreaker:
                    result = self.apply_uniqueness_tiebreaker(result, candidate_data)
                return result

            decision, explanation = self._make_decision(
                overall_score, skill_score, experience_score, project_score
            )
            result["decision"] = decision
            result["explanation"] = explanation

            if apply_tiebreaker:
                result = self.apply_uniqueness_tiebreaker(result, candidate_data)

            return result

        except Exception as e:
            logger.error("Error ranking candidate: %s", str(e))
            result["explanation"] = f"Ranking error: {str(e)}"
            return result

    def _score_skill_match(
        self,
        candidate_skills: List[str],
        required_skills: List[str],
        preferred_skills: List[str] | None = None,
    ) -> float:
        score, _, _ = self._score_skill_match_detailed(
            candidate_skills, required_skills, preferred_skills or []
        )
        return score

    def _score_skill_match_detailed(
        self,
        candidate_skills: List[str],
        required_skills: List[str],
        preferred_skills: List[str] | None = None,
    ) -> tuple[float, list[str], list[str]]:
        """Score skill match using canonical coverage + TF-IDF cosine similarity + preferred bonus."""
        if not required_skills:
            if not candidate_skills:
                return 30.0, [], []
            # When role has zero detectable skills, give moderate credit scaled by skill breadth
            breadth = min(50.0 + len(candidate_skills) * 2.5, 75.0)
            return breadth, [], []

        if not candidate_skills:
            return 0.0, [], list(required_skills)

        cand_by_norm: dict[str, str] = {}
        for s in candidate_skills:
            norm = normalize_skill(s)
            if norm and norm not in cand_by_norm:
                cand_by_norm[norm] = s

        cand_norm_set = set(cand_by_norm.keys())
        matched_skills: list[str] = []
        missing_skills: list[str] = []
        for req in required_skills:
            norm = normalize_skill(req)
            if norm in cand_norm_set:
                matched_skills.append(req)
            else:
                missing_skills.append(req)

        coverage_score = (len(matched_skills) / len(required_skills)) * 75.0

        similarity_score = 0.0
        try:
            cand_tokens = sorted(cand_norm_set)
            req_tokens = [normalize_skill(s) for s in required_skills if normalize_skill(s)]
            vectorizer = TfidfVectorizer(analyzer="char", ngram_range=(2, 3))
            vectors = vectorizer.fit_transform([" ".join(cand_tokens), " ".join(req_tokens)])
            similarity = float(cosine_similarity(vectors)[0][1])
            similarity_score = similarity * 25.0
        except Exception as e:
            logger.warning("Error calculating TF-IDF skill similarity: %s", str(e))
            similarity_score = (len(matched_skills) / len(required_skills)) * 25.0

        pref_bonus = 0.0
        if preferred_skills:
            pref_matches = sum(1 for p in preferred_skills if normalize_skill(p) in cand_norm_set)
            pref_bonus = min(pref_matches * 4.0, 10.0)

        total = min(coverage_score + similarity_score + pref_bonus, 100.0)
        return round(total, 2), matched_skills, missing_skills

    def _score_experience(self, years_of_experience: Optional[float]) -> float:
        """Score candidate experience level (0-100)."""
        if years_of_experience is None or years_of_experience <= 0:
            return 35.0 if years_of_experience == 0 else 50.0
        if years_of_experience < 1:
            return 30.0
        elif years_of_experience < 2:
            return 48.0
        elif years_of_experience < 5:
            return 68.0
        elif years_of_experience < 10:
            return 85.0
        else:
            return 100.0

    def _score_projects_fair(
        self,
        github_projects: List[Dict[str, Any]],
        resume_projects: List[Dict[str, Any]],
    ) -> float:
        """
        Score project portfolio quality fairly.
        - GitHub projects exist: primary signal.
        - Resume-described projects: fallback signal (capped at 80).
        - Neither exists: neutral score (50.0) so candidates without GitHub are not penalized.
        """
        if github_projects:
            return self._score_projects(github_projects)
        if resume_projects:
            return self._score_resume_projects(resume_projects)
        return 50.0

    def _score_projects(self, projects: List[Dict[str, Any]]) -> float:
        """Score project portfolio quality from GitHub data without penalizing active non-viral repos."""
        if not projects:
            return 50.0

        try:
            scores = []
            languages = set()
            for project in projects:
                project_score = 0.0

                readme_quality = float(project.get("readme_quality_score") or 50.0)
                project_score += readme_quality * 0.45  # max 45

                lang = project.get("language") or project.get("primary_language")
                if lang:
                    languages.add(str(lang).lower())
                    project_score += 12.0

                freq = str(project.get("commit_frequency") or "").lower()
                if freq == "active":
                    project_score += 8.0
                elif freq != "archived":
                    project_score += 4.0

                stars = max(0, int(project.get("stars") or 0))
                forks = max(0, int(project.get("forks") or 0))
                project_score += min(math.log1p(stars) * 6.5, 22.0)
                project_score += min(math.log1p(forks) * 5.0, 13.0)

                scores.append(min(project_score, 100.0))

            top_scores = sorted(scores, reverse=True)[:3]
            base_avg = float(np.mean(top_scores)) if top_scores else 50.0
            diversity_bonus = min(len(languages) * 2.5, 7.5)
            return round(min(base_avg + diversity_bonus, 100.0), 2)

        except Exception as e:
            logger.warning("Error scoring projects: %s", str(e))
            return 50.0

    def _score_resume_projects(self, resume_projects: List[Dict[str, Any]]) -> float:
        """Score projects extracted from resume text (capped at 80)."""
        if not resume_projects:
            return 50.0

        scores = []
        for proj in resume_projects:
            detail_score = float(proj.get("readme_quality_score") or 40.0)
            scores.append(min(detail_score, 100.0))

        top_scores = sorted(scores, reverse=True)[:3]
        raw_avg = float(np.mean(top_scores)) if top_scores else 50.0
        return round(min(max(raw_avg, 50.0), 80.0), 2)

    def _score_certifications(self, candidate_data: Dict[str, Any]) -> float:
        """Score certifications and education equally without institutional bias."""
        certs = candidate_data.get("certifications", [])
        education = candidate_data.get("education", [])

        score = 0.0
        if education:
            base_edu_score = 40.0
            if isinstance(education, list):
                score += min(base_edu_score + (len(education) * 5.0), 60.0)
            else:
                score += base_edu_score

        if isinstance(certs, list):
            score += min(len(certs) * 12.0, 40.0)
        elif certs:
            score += 20.0

        return min(score, 100.0)

    def _check_salary(
        self,
        candidate_salary: Optional[float],
        salary_min: Optional[float],
        salary_max: Optional[float],
    ) -> tuple[bool, str, str]:
        """Check if candidate salary expectation is within range."""
        if salary_min is None and salary_max is None:
            return True, "No salary requirements specified", "unknown"

        if candidate_salary is None:
            return False, "Salary expectation not provided — needs clarification", "missing_expectation"

        if salary_min is not None and candidate_salary < salary_min:
            return (
                False,
                f"Candidate salary expectation ({candidate_salary:,.0f}) is below range minimum ({salary_min:,.0f})",
                "out_of_range",
            )

        if salary_max is not None and candidate_salary > salary_max:
            return (
                False,
                f"Candidate salary expectation ({candidate_salary:,.0f}) exceeds range maximum ({salary_max:,.0f})",
                "out_of_range",
            )

        return True, "Salary within range", "within_range"

    def _make_decision(
        self,
        overall_score: float,
        skill_score: float,
        experience_score: float,
        project_score: float,
    ) -> tuple[RankingDecision, str]:
        if overall_score >= 75:
            return (
                RankingDecision.SHORTLIST,
                f"Strong candidate with {overall_score:.1f}% overall match",
            )
        elif overall_score >= 55:
            reasons = []
            if skill_score >= 70:
                reasons.append("good skill match")
            if project_score >= 70:
                reasons.append("strong portfolio")
            if experience_score >= 70:
                reasons.append("relevant experience")

            reason_text = ", ".join(reasons) if reasons else "moderate overall match"
            return (
                RankingDecision.REVIEW,
                f"Candidate for review ({overall_score:.1f}% overall) — {reason_text}",
            )
        else:
            return (
                RankingDecision.REJECTED,
                f"Does not meet minimum threshold ({overall_score:.1f}% overall)",
            )

    def _calculate_tiebreaker_score(self, candidate_data: Dict[str, Any]) -> float:
        """Calculate a deterministic tiebreaker score (0-10) to differentiate similar candidates."""
        score = 0.0

        github_projects = candidate_data.get("projects", []) or []
        resume_projects = candidate_data.get("resume_projects", []) or []
        total_projects = len(github_projects) + len(resume_projects)
        score += min((total_projects / 8.0) * 2.5, 2.5)

        certs = candidate_data.get("certifications", [])
        education = candidate_data.get("education", [])
        cert_count = len(certs) if isinstance(certs, list) else (1 if certs else 0)
        edu_count = len(education) if isinstance(education, list) else (1 if education else 0)
        score += min(((cert_count + edu_count) / 5.0) * 2.0, 2.0)

        skills = candidate_data.get("skills", [])
        skill_count = len(skills) if isinstance(skills, list) else 0
        score += min((skill_count / 15.0) * 2.0, 2.0)

        years = float(candidate_data.get("experience_years") or 0)
        score += min((years / 15.0) * 2.0, 2.0)

        resume_text = candidate_data.get("parsed_resume", "")
        resume_length = len(str(resume_text).split())
        score += min((resume_length / 500.0) * 1.5, 1.5)

        return round(score, 3)

    def apply_uniqueness_tiebreaker(
        self, ranking_result: Dict[str, Any], candidate_data: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Apply bounded fractional tiebreaker (+0.00 to +0.99, capped at 100.0)."""
        tiebreaker = self._calculate_tiebreaker_score(candidate_data)
        adjustment = (tiebreaker / 10.0) * 0.99
        base = float(ranking_result["overall_score"])
        adjusted_score = min(100.0, base + adjustment)

        ranking_result["overall_score"] = round(adjusted_score, 2)
        ranking_result["tiebreaker_score"] = tiebreaker
        ranking_result["uniqueness_adjustment"] = round(adjusted_score - base, 3)
        return ranking_result


def check_batch_score_uniqueness(rankings: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Validate that NO two candidates in a batch share the exact same score.
    Only adjusts tied groups using minimal 0.01 micro-steps while keeping scores in (0, 100].
    """
    if not rankings:
        return {
            "is_unique": True,
            "duplicate_count": 0,
            "duplicates": [],
            "fixed_rankings": rankings,
            "adjustments_made": 0,
            "report": "No rankings to validate",
        }

    fixed_rankings = [r.copy() for r in rankings]
    scores = [round(float(r.get("overall_score") or 0.0), 2) for r in fixed_rankings]

    score_groups: dict[float, list[int]] = {}
    for idx, score in enumerate(scores):
        score_groups.setdefault(score, []).append(idx)

    duplicate_indices = [idx for indices in score_groups.values() if len(indices) > 1 for idx in indices]
    if not duplicate_indices:
        return {
            "is_unique": True,
            "duplicate_count": 0,
            "duplicates": [],
            "fixed_rankings": fixed_rankings,
            "adjustments_made": 0,
            "report": f"All {len(rankings)} candidates have unique scores",
        }

    # Resolve ties strictly downward (or upward near 0) only on tied entries
    used_scores: set[float] = set()
    adjustments_made = 0
    sorted_indices = sorted(range(len(scores)), key=lambda i: (-scores[i], i))

    for idx in sorted_indices:
        candidate_score = round(float(fixed_rankings[idx].get("overall_score") or 0.0), 2)
        original = candidate_score
        while candidate_score in used_scores:
            next_down = round(candidate_score - 0.01, 2)
            if next_down > 0:
                candidate_score = next_down
            else:
                candidate_score = round(candidate_score + 0.01, 2)
        used_scores.add(candidate_score)
        if candidate_score != original:
            adjustments_made += 1
            fixed_rankings[idx]["overall_score"] = candidate_score
            fixed_rankings[idx]["uniqueness_verified"] = True
            fixed_rankings[idx]["micro_adjustment"] = round(candidate_score - original, 3)

    new_scores = [r["overall_score"] for r in fixed_rankings]
    is_now_unique = len(new_scores) == len(set(new_scores))

    report = (
        f"Resolved {len(duplicate_indices)} tied scores with {adjustments_made} micro-adjustments; all scores unique."
        if is_now_unique
        else "Warning: Could not fully resolve score ties."
    )
    return {
        "is_unique": is_now_unique,
        "duplicate_count": len(duplicate_indices),
        "duplicates": duplicate_indices,
        "fixed_rankings": fixed_rankings,
        "adjustments_made": adjustments_made,
        "report": report,
    }


def generate_score_report(rankings: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Generate a detailed score distribution report for a batch."""
    if not rankings:
        return {
            "total_candidates": 0,
            "score_summary": [],
            "uniqueness_status": "N/A",
            "score_spread": {"min": None, "max": None, "range": None},
        }

    sorted_rankings = sorted(
        rankings,
        key=lambda r: (-float(r.get("overall_score") or 0), str(r.get("candidate_id", ""))),
    )

    scores = [float(r.get("overall_score") or 0) for r in sorted_rankings]
    unique_scores = len(set(scores)) == len(scores)

    score_summary = [
        {
            "rank": rank,
            "candidate_id": result.get("candidate_id", f"Candidate {rank}"),
            "overall_score": result.get("overall_score", 0),
            "decision": result.get("decision", "UNKNOWN"),
            "tiebreaker_score": result.get("tiebreaker_score", 0),
            "adjustment": result.get("uniqueness_adjustment", 0),
        }
        for rank, result in enumerate(sorted_rankings, 1)
    ]

    return {
        "total_candidates": len(rankings),
        "score_summary": score_summary,
        "uniqueness_status": "Unique" if unique_scores else "Duplicates Found",
        "score_spread": {
            "min": min(scores) if scores else None,
            "max": max(scores) if scores else None,
            "range": round(max(scores) - min(scores), 2) if scores else None,
        },
        "all_scores": sorted(set(scores), reverse=True),
    }

