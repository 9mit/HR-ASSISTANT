from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from .schemas import LocalModelOption as LLMModelOption
from .settings import get_api_key_for_provider, settings
from .utils import compact_whitespace

logger = logging.getLogger(__name__)

BUILTIN_MODEL_ID = "builtin:heuristic"

_SYSTEM_PROMPT = (
    "You are a precise, bias-free resume screening assistant. "
    "Evaluate candidates strictly on professional qualifications from the redacted resume. "
    "Return strict JSON only, with no markdown fences or commentary."
)


@dataclass(slots=True)
class LLMAnalysis:
    """Structured response returned by an LLM backend."""
    parsed_updates: dict[str, Any] = field(default_factory=dict)
    recommendation: str | None = None
    fit_score: float | None = None
    summary: str | None = None
    matched_skills: list[str] = field(default_factory=list)
    missing_skills: list[str] = field(default_factory=list)
    interview_questions: list[str] = field(default_factory=list)
    backend_label: str | None = None


class LLMProvider(Protocol):
    """Protocol for LLM backend providers."""
    async def list_models(self) -> list[LLMModelOption]: ...
    async def call(self, model_name: str, prompt: str, api_key: str = "") -> str: ...


class OllamaProvider:
    def __init__(self):
        self.base_url = settings.OLLAMA_BASE_URL.rstrip("/")
        self.timeout = settings.LOCAL_LLM_TIMEOUT_SECONDS

    async def list_models(self) -> list[LLMModelOption]:
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                response = await client.get(f"{self.base_url}/api/tags")
                response.raise_for_status()
                payload = response.json()
                models: list[LLMModelOption] = []
                for item in payload.get("models", []):
                    name = item.get("name")
                    if not name:
                        continue
                    models.append(LLMModelOption(
                        id=f"ollama:{name}",
                        provider="ollama",
                        label=f"Ollama / {name}",
                        model_name=name,
                        availability="available",
                        endpoint=self.base_url,
                        description=f"Local Ollama model: {name}",
                    ))
                return models
        except Exception:
            return []

    async def call(self, model_name: str, prompt: str, api_key: str = "") -> str:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": model_name,
                    "stream": False,
                    "format": "json",
                    "options": {"temperature": settings.LOCAL_LLM_TEMPERATURE},
                    "messages": [
                        {"role": "system", "content": _SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                },
            )
            response.raise_for_status()
            return response.json().get("message", {}).get("content", "")


class OpenAIProvider:
    def __init__(self):
        self.timeout = settings.LOCAL_LLM_TIMEOUT_SECONDS

    async def list_models(self) -> list[LLMModelOption]:
        return [
            LLMModelOption(
                id="openai:gpt-4o",
                provider="openai",
                label="GPT-4o (OpenAI)",
                model_name="gpt-4o",
                availability="available",
                description="OpenAI's flagship multimodal model.",
            ),
            LLMModelOption(
                id="openai:gpt-4o-mini",
                provider="openai",
                label="GPT-4o Mini (OpenAI)",
                model_name="gpt-4o-mini",
                availability="available",
                description="Fast and cost-effective OpenAI model.",
            ),
        ]

    async def call(self, model_name: str, prompt: str, api_key: str = "") -> str:
        key = api_key or settings.OPENAI_API_KEY
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": model_name,
                    "temperature": settings.LOCAL_LLM_TEMPERATURE,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": _SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                },
            )
            response.raise_for_status()
            return response.json()["choices"][0]["message"]["content"]


class AnthropicProvider:
    def __init__(self):
        self.timeout = settings.LOCAL_LLM_TIMEOUT_SECONDS

    async def list_models(self) -> list[LLMModelOption]:
        return [
            LLMModelOption(
                id="anthropic:claude-3-5-sonnet-20241022",
                provider="anthropic",
                label="Claude 3.5 Sonnet",
                model_name="claude-3-5-sonnet-20241022",
                availability="available",
                description="Anthropic's high-accuracy reasoning model.",
            )
        ]

    async def call(self, model_name: str, prompt: str, api_key: str = "") -> str:
        key = api_key or settings.ANTHROPIC_API_KEY
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model_name,
                    "max_tokens": 2048,
                    "temperature": settings.LOCAL_LLM_TEMPERATURE,
                    "system": _SYSTEM_PROMPT,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            response.raise_for_status()
            return response.json()["content"][0]["text"]


class GroqProvider:
    def __init__(self):
        self.timeout = settings.LOCAL_LLM_TIMEOUT_SECONDS

    async def list_models(self) -> list[LLMModelOption]:
        return [
            LLMModelOption(
                id="groq:llama-3.1-8b-instant",
                provider="groq",
                label="Llama 3.1 8B (Groq)",
                model_name="llama-3.1-8b-instant",
                availability="available",
                description="Ultra-fast low-latency inference via Groq Cloud.",
            ),
            LLMModelOption(
                id="groq:llama-3.3-70b-versatile",
                provider="groq",
                label="Llama 3.3 70B (Groq)",
                model_name="llama-3.3-70b-versatile",
                availability="available",
                description="High-accuracy 70B model on Groq Cloud.",
            ),
        ]

    async def call(self, model_name: str, prompt: str, api_key: str = "") -> str:
        key = api_key or settings.GROQ_API_KEY
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": model_name,
                    "temperature": settings.LOCAL_LLM_TEMPERATURE,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": _SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                },
            )
            response.raise_for_status()
            return response.json()["choices"][0]["message"]["content"]


class GeminiProvider:
    def __init__(self):
        self.timeout = settings.LOCAL_LLM_TIMEOUT_SECONDS

    async def list_models(self) -> list[LLMModelOption]:
        return [
            LLMModelOption(
                id="gemini:gemini-4-hydrogen",
                provider="google",
                label="Gemini 4 Hydrogen",
                model_name="gemini-4-hydrogen",
                availability="available",
                description="Google's general-purpose high-efficiency Gemini 4 model.",
            ),
            LLMModelOption(
                id="gemini:gemini-3.8-flash",
                provider="google",
                label="Gemini 3.8 Flash",
                model_name="gemini-3.8-flash",
                availability="available",
                description="Fast Gemini Flash model for structured extraction.",
            ),
            LLMModelOption(
                id="gemini:gemini-4-carbon",
                provider="google",
                label="Gemini 4 Carbon",
                model_name="gemini-4-carbon",
                availability="available",
                description="Google's flagship Gemini 4 reasoning model.",
            ),
        ]

    async def call(self, model_name: str, prompt: str, api_key: str = "") -> str:
        key = api_key or settings.GEMINI_API_KEY
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent",
                headers={
                    "x-goog-api-key": key,
                    "Content-Type": "application/json",
                },
                json={
                    "systemInstruction": {"parts": [{"text": _SYSTEM_PROMPT}]},
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "temperature": settings.LOCAL_LLM_TEMPERATURE,
                    },
                },
            )
            response.raise_for_status()
            return response.json()["candidates"][0]["content"]["parts"][0]["text"]


class LLMService:
    """Unified service to access both local and cloud LLM providers."""

    def __init__(self) -> None:
        self.providers: dict[str, LLMProvider] = {
            "ollama": OllamaProvider(),
            "openai": OpenAIProvider(),
            "anthropic": AnthropicProvider(),
            "groq": GroqProvider(),
            "google": GeminiProvider(),
        }

    def get_provider_status(self, provider_id: str, ephemeral_keys: dict | None = None) -> str:
        """Check if a provider is ready (API key present or local service)."""
        if provider_id in ("builtin", "ollama"):
            return "ready"
        if provider_id in ("openai", "anthropic", "google", "groq"):
            key = get_api_key_for_provider(provider_id, ephemeral_keys)
            return "ready" if key else "missing_key"
        return "ready"

    async def list_models(self, ephemeral_keys: dict | None = None) -> list[LLMModelOption]:
        models = [self._builtin_model()]
        for provider_name, provider in self.providers.items():
            provider_models = await provider.list_models()
            status = self.get_provider_status(provider_name, ephemeral_keys)
            for m in provider_models:
                m.status = status
            models.extend(provider_models)
        return self._dedupe_models(models)

    def resolve_model(self, model_id: str | None) -> LLMModelOption:
        requested_id = compact_whitespace(model_id or "") or compact_whitespace(settings.LOCAL_LLM_DEFAULT_MODEL or "")
        if not requested_id:
            return self._builtin_model()

        for model in self._get_static_model_list():
            if model.id == requested_id:
                return model

        # Support any dynamically discovered Ollama model (e.g. ollama:mistral, ollama:qwen2.5:7b)
        if requested_id.startswith("ollama:") and len(requested_id) > len("ollama:"):
            model_name = requested_id.split(":", 1)[1].strip()
            return LLMModelOption(
                id=requested_id,
                provider="ollama",
                label=f"Ollama / {model_name}",
                model_name=model_name,
                availability="available",
                endpoint=settings.OLLAMA_BASE_URL.rstrip("/"),
                description=f"Local Ollama model: {model_name}",
            )

        return self._builtin_model()

    async def analyze_resume(
        self,
        *,
        model_id: str | None,
        role: str,
        salary_min: float,
        salary_max: float,
        required_skills: list[str],
        job_description: str | None = None,
        resume_text: str,
        parsed_resume: dict[str, Any],
        ephemeral_keys: dict | None = None,
    ) -> LLMAnalysis | None:
        model = self.resolve_model(model_id)

        # Fallback Logic: if cloud model is selected without a key, route to Ollama or Deterministic
        status = self.get_provider_status(model.provider, ephemeral_keys)
        if status == "missing_key":
            logger.warning("Provider %s missing API key; falling back to local engine.", model.provider)
            ollama_models = await self.providers["ollama"].list_models()
            if ollama_models:
                model = ollama_models[0]
                logger.info("Fallback routed to Ollama: %s", model.label)
            else:
                logger.info("Fallback routed to Deterministic Engine")
                return None

        if model.provider == "builtin":
            return None

        prompt = self._build_prompt(
            role=role,
            salary_min=salary_min,
            salary_max=salary_max,
            required_skills=required_skills,
            job_description=job_description,
            resume_text=resume_text,
            parsed_resume=parsed_resume,
        )

        try:
            provider = self.providers.get(model.provider)
            if not provider:
                logger.error("No provider found for %s", model.provider)
                return None

            api_key = get_api_key_for_provider(model.provider, ephemeral_keys)
            raw_content = await provider.call(model.model_name, prompt, api_key=api_key)
            analysis = self._parse_analysis(raw_content)
            if not (analysis.summary or analysis.parsed_updates or analysis.interview_questions):
                logger.warning("LLM %s returned empty structured output; ignoring", model.id)
                return None
            analysis.backend_label = model.label
            return analysis
        except Exception as exc:
            logger.error("LLM analysis failed for %s: %s", model.id, exc)
            return None

    def _builtin_model(self) -> LLMModelOption:
        return LLMModelOption(
            id=BUILTIN_MODEL_ID,
            provider="builtin",
            label="Deterministic Engine (Free)",
            model_name="heuristic",
            availability="available",
            description="Built-in local parser and scoring. No cloud processing, no API keys needed.",
        )

    def _get_static_model_list(self) -> list[LLMModelOption]:
        return [
            self._builtin_model(),
            LLMModelOption(id="openai:gpt-4o", provider="openai", label="GPT-4o (OpenAI)", model_name="gpt-4o"),
            LLMModelOption(id="openai:gpt-4o-mini", provider="openai", label="GPT-4o Mini (OpenAI)", model_name="gpt-4o-mini"),
            LLMModelOption(id="groq:llama-3.1-8b-instant", provider="groq", label="Llama 3.1 8B (Groq)", model_name="llama-3.1-8b-instant"),
            LLMModelOption(id="groq:llama-3.3-70b-versatile", provider="groq", label="Llama 3.3 70B (Groq)", model_name="llama-3.3-70b-versatile"),
            LLMModelOption(id="ollama:llama3.2", provider="ollama", label="Ollama / llama3.2", model_name="llama3.2"),
            LLMModelOption(id="anthropic:claude-3-5-sonnet-20241022", provider="anthropic", label="Claude 3.5 Sonnet", model_name="claude-3-5-sonnet-20241022"),
            LLMModelOption(id="gemini:gemini-4-hydrogen", provider="google", label="Gemini 4 Hydrogen", model_name="gemini-4-hydrogen"),
            LLMModelOption(id="gemini:gemini-3.8-flash", provider="google", label="Gemini 3.8 Flash", model_name="gemini-3.8-flash"),
            LLMModelOption(id="gemini:gemini-4-carbon", provider="google", label="Gemini 4 Carbon", model_name="gemini-4-carbon"),
        ]

    def _dedupe_models(self, models: list[LLMModelOption]) -> list[LLMModelOption]:
        seen: set[str] = set()
        deduped: list[LLMModelOption] = []
        for model in models:
            if model.id in seen:
                continue
            seen.add(model.id)
            deduped.append(model)
        return deduped

    def _build_prompt(self, **kwargs) -> str:
        # Strip ALL direct PII before sending to any model
        seed_parser_output = dict(kwargs["parsed_resume"])
        for pii_field in ("name", "email", "phone", "address", "github_url", "portfolio_url", "raw_text", "redacted_text"):
            seed_parser_output.pop(pii_field, None)

        prompt = {
            "task": "Evaluate this redacted resume for the target role and return strict JSON matching output_schema.",
            "output_schema": {
                "parsed_resume": {
                    "education": "string or null",
                    "experience_years": "number or null",
                    "experience_summary": "concise 2-4 sentence summary or null",
                    "skills": ["list of canonical skill names"],
                    "certifications": ["list of certifications"],
                    "salary_expectation": "annual numeric amount or null",
                },
                "recommendation": "one of: shortlist | review | rejected | needs_clarification",
                "fit_score": "number 0-100",
                "summary": "2 sentence objective evaluation referencing qualifications only",
                "matched_skills": ["skills matching role"],
                "missing_skills": ["missing required skills"],
                "interview_questions": ["3 to 5 tailored technical interview questions"],
            },
            "job_context": {
                "role": kwargs["role"],
                "job_description": (kwargs.get("job_description") or "")[:3000],
                "salary_range": [kwargs["salary_min"], kwargs["salary_max"]],
                "required_skills": kwargs["required_skills"],
            },
            "seed_parser_output": seed_parser_output,
            "redacted_resume_text": kwargs["resume_text"][:12000],
        }
        return json.dumps(prompt)

    def _parse_analysis(self, raw_content: str) -> LLMAnalysis:
        payload = self._extract_json(raw_content)
        raw_updates = payload.get("parsed_resume")
        parsed_updates = raw_updates if isinstance(raw_updates, dict) else {}

        # Never allow LLM output to overwrite PII fields from redacted text
        for pii_field in ("name", "email", "phone", "address"):
            parsed_updates.pop(pii_field, None)

        fit_score = None
        if payload.get("fit_score") is not None:
            try:
                fit_score = max(0.0, min(100.0, float(payload["fit_score"])))
            except (TypeError, ValueError):
                fit_score = None

        return LLMAnalysis(
            parsed_updates=parsed_updates,
            recommendation=payload.get("recommendation") if isinstance(payload.get("recommendation"), str) else None,
            fit_score=fit_score,
            summary=payload.get("summary") if isinstance(payload.get("summary"), str) else None,
            matched_skills=[str(s) for s in (payload.get("matched_skills") or []) if s],
            missing_skills=[str(s) for s in (payload.get("missing_skills") or []) if s],
            interview_questions=[str(q) for q in (payload.get("interview_questions") or []) if q][:5],
        )

    def _extract_json(self, raw_content: str) -> dict[str, Any]:
        if not raw_content:
            return {}
        try:
            parsed = json.loads(raw_content)
            return parsed if isinstance(parsed, dict) else {}
        except (json.JSONDecodeError, ValueError):
            start = raw_content.find("{")
            end = raw_content.rfind("}")
            if start != -1 and end > start:
                try:
                    parsed = json.loads(raw_content[start:end + 1])
                    return parsed if isinstance(parsed, dict) else {}
                except (json.JSONDecodeError, ValueError):
                    pass
            return {}
