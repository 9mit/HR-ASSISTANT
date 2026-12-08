"""Audit and fairness logging service."""
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from .models import AuditLog, Candidate

logger = logging.getLogger(__name__)


class AuditService:
    """Handle fairness auditing and explanation logging."""

    def __init__(self):
        self.redactable_fields = [
            "name",
            "email",
            "phone",
            "address",
            "gender_markers",
            "linkedin_link",
            "marital_status",
            "religion",
            "dob",
            "parent_name",
            "category",
        ]

    def create_audit_log(
        self,
        candidate: Candidate,
        batch_id: int,
        ranking_result: Dict[str, Any],
        db: Session,
        *,
        redactions_applied: Optional[List[str]] = None,
        duplicate_cluster: Optional[List[str]] = None,
    ) -> Optional[AuditLog]:
        """Create audit log for a candidate evaluation."""
        try:
            redacted_fields = self._get_redacted_fields(candidate, redactions_applied)
            factor_explanations = self._build_factor_explanations(ranking_result)
            fairness_flags = self._identify_fairness_flags(
                candidate, ranking_result, redacted_fields
            )
            log_entries = self._create_log_entries(
                candidate, ranking_result, redacted_fields, duplicate_cluster
            )

            audit_log = AuditLog(
                candidate_id=candidate.id,
                batch_id=batch_id,
                redacted_fields=redacted_fields,
                anonymization_applied=len(redacted_fields) > 0,
                factor_explanations=factor_explanations,
                fairness_flags=fairness_flags,
                log_entries=log_entries,
            )

            db.add(audit_log)
            db.flush()

            logger.info("Audit log created for candidate %s", candidate.id)
            return audit_log

        except Exception as e:
            logger.error("Error creating audit log: %s", str(e))
            return None

    def _get_redacted_fields(
        self,
        candidate: Candidate,
        redactions_applied: Optional[List[str]] = None,
    ) -> List[str]:
        if redactions_applied:
            return list(redactions_applied)
        redacted = []
        if candidate.name:
            redacted.append("name")
        if candidate.email:
            redacted.append("email")
        return redacted

    def _build_factor_explanations(self, ranking_result: Dict[str, Any]) -> Dict[str, Any]:
        """Build SHAP-style factor contribution explanations."""
        breakdown = ranking_result.get("score_breakdown", {})
        explanations: Dict[str, Any] = {}

        if "skill" in breakdown:
            skill_score = float(breakdown["skill"]["score"])
            skill_weight = float(breakdown["skill"]["weight"])
            matched = ranking_result.get("matched_skills") or []
            matched_hint = f" ({', '.join(matched[:4])})" if matched else ""
            explanations["skill_match"] = {
                "raw_score": skill_score,
                "weight": skill_weight,
                "contribution": round(skill_score * skill_weight, 2),
                "explanation": f"Skill alignment scored {skill_score:.0f}/100 ({skill_weight * 100:.0f}% weight){matched_hint}.",
            }

        if "experience" in breakdown:
            exp_score = float(breakdown["experience"]["score"])
            exp_weight = float(breakdown["experience"]["weight"])
            explanations["experience"] = {
                "raw_score": exp_score,
                "weight": exp_weight,
                "contribution": round(exp_score * exp_weight, 2),
                "explanation": f"Experience level scored {exp_score:.0f}/100 ({exp_weight * 100:.0f}% weight).",
            }

        if "projects" in breakdown:
            proj_score = float(breakdown["projects"]["score"])
            proj_weight = float(breakdown["projects"]["weight"])
            explanations["project_quality"] = {
                "raw_score": proj_score,
                "weight": proj_weight,
                "contribution": round(proj_score * proj_weight, 2),
                "explanation": f"Portfolio & project signal scored {proj_score:.0f}/100 ({proj_weight * 100:.0f}% weight).",
            }

        if "certifications" in breakdown:
            cert_score = float(breakdown["certifications"]["score"])
            cert_weight = float(breakdown["certifications"]["weight"])
            explanations["certifications"] = {
                "raw_score": cert_score,
                "weight": cert_weight,
                "contribution": round(cert_score * cert_weight, 2),
                "explanation": f"Education & certifications scored {cert_score:.0f}/100 ({cert_weight * 100:.0f}% weight; institution-blind).",
            }

        return explanations

    def _identify_fairness_flags(
        self,
        candidate: Candidate,
        ranking_result: Dict[str, Any],
        redacted_fields: List[str],
    ) -> List[str]:
        """Identify potential fairness concerns and transparency markers."""
        flags = []

        if len(redacted_fields) > 0:
            flags.append("pii_redacted_before_scoring")
        else:
            flags.append("no_pii_detected_to_redact")

        skill_score = ranking_result.get("skill_match_score", 0)
        if skill_score < 30:
            flags.append("low_skill_match_may_warrant_review")

        if len(candidate.skills or []) == 0:
            flags.append("missing_skill_data")

        if candidate.experience is None:
            flags.append("missing_experience_data")

        if candidate.salary_min is None:
            flags.append("unclear_salary_expectations")

        decision = ranking_result.get("decision")
        if decision:
            decision_val = decision.value if hasattr(decision, "value") else str(decision)
            flags.append(f"decision_{decision_val}")

        return flags

    def _create_log_entries(
        self,
        candidate: Candidate,
        ranking_result: Dict[str, Any],
        redacted_fields: List[str],
        duplicate_cluster: Optional[List[str]] = None,
    ) -> List[Dict[str, str]]:
        """Create structured audit log entries for each stage of evaluation."""
        now_iso = datetime.now(timezone.utc).isoformat()
        decision = ranking_result.get("decision")
        decision_val = decision.value if hasattr(decision, "value") else str(decision)

        logs = [
            {
                "timestamp": now_iso,
                "step": "parse_and_redact",
                "status": "completed",
                "details": f"Resume parsed. Redacted fields: {', '.join(redacted_fields) if redacted_fields else 'none'}",
            },
            {
                "timestamp": now_iso,
                "step": "scoring",
                "status": "completed",
                "details": f"Deterministic merit score: {ranking_result.get('overall_score', 0):.2f}/100 (institution-blind).",
            },
            {
                "timestamp": now_iso,
                "step": "decision",
                "status": "completed",
                "details": f"Decision: {decision_val} — {ranking_result.get('explanation', 'No explanation')}",
            },
        ]

        if duplicate_cluster:
            logs.append({
                "timestamp": now_iso,
                "step": "deduplication",
                "status": "merged",
                "details": f"Merged {len(duplicate_cluster)} duplicate submission(s): {', '.join(duplicate_cluster)}",
            })

        return logs

    def get_audit_report(self, candidate_id: int, db: Session) -> Optional[Dict[str, Any]]:
        """Get complete audit report for a candidate."""
        try:
            audit_logs = (
                db.query(AuditLog)
                .filter(AuditLog.candidate_id == candidate_id)
                .order_by(AuditLog.id.desc())
                .first()
            )

            if not audit_logs:
                return None

            candidate_decision = audit_logs.candidate.decision
            if hasattr(candidate_decision, "value"):
                decision_str = candidate_decision.value
            elif candidate_decision is not None:
                decision_str = str(candidate_decision)
            else:
                decision_str = None

            if decision_str == "salary_mismatch":
                salary_gate = "out_of_range"
            elif decision_str == "needs_clarification" and audit_logs.candidate.salary_min is None:
                salary_gate = "missing_expectation"
            else:
                salary_gate = "within_range"

            return {
                "candidate_id": candidate_id,
                "overview": f"Bias-audit for {audit_logs.candidate.alias}. Anonymization applied: {audit_logs.anonymization_applied}",
                "decision": decision_str,
                "anonymization": audit_logs.redacted_fields or [],
                "factor_contributions": [
                    {"factor": k, **v} for k, v in (audit_logs.factor_explanations or {}).items()
                ],
                "fairness_flags": audit_logs.fairness_flags or [],
                "log_entries": audit_logs.log_entries or [],
                "salary_gate": salary_gate,
                "created_at": audit_logs.created_at.isoformat(),
            }

        except Exception as e:
            logger.error("Error retrieving audit report: %s", str(e))
            return None
