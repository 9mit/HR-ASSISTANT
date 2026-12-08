from __future__ import annotations

import re
import uuid
from typing import Any, Iterable


EMAIL_RE = re.compile(r"([a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*)")
# Phone candidate: optional country code, optional area code, digit groups with separators
PHONE_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(\+?\d{1,3}[\s.-]?(?:\(\d{2,5}\)|\d{2,5})[\s.-]?\d{3,5}[\s.-]?\d{3,5}"
    r"|\(\d{3}\)[\s.-]?\d{3}[\s.-]?\d{4})"
    r"(?![A-Za-z0-9])"
)
_YEAR_RANGE_RE = re.compile(r"^\s*(?:19|20)\d{2}\s*[-–—.\s]+\s*(?:19|20)\d{2}\s*$")
URL_RE = re.compile(r"((?:https?://|www\.)[^\s)>\]]+)", re.IGNORECASE)
GITHUB_RE = re.compile(r"(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9_.-]+)(?:/([A-Za-z0-9_.-]+))?", re.IGNORECASE)
PORTFOLIO_HINTS = ("portfolio", "behance", "dribbble", "notion.site", "vercel.app", "netlify.app", "webflow.io")

SKILL_ALIASES: dict[str, str] = {
    "js": "javascript",
    "ts": "typescript",
    "py": "python",
    "reactjs": "react",
    "react.js": "react",
    "nextjs": "next.js",
    "nodejs": "node.js",
    "expressjs": "express",
    "postgres": "postgresql",
    "psql": "postgresql",
    "k8s": "kubernetes",
    "sklearn": "scikit-learn",
    "scikit learn": "scikit-learn",
    "tailwindcss": "tailwind",
    "tailwind css": "tailwind",
    "golang": "go",
    "csharp": "c#",
    "cpp": "c++",
    "dotnet": ".net",
    "restful": "rest api",
    "restful api": "rest api",
    "restful apis": "rest api",
    "rest apis": "rest api",
    "cicd": "ci/cd",
    "ci cd": "ci/cd",
    "ml": "machine learning",
    "dl": "deep learning",
    "ui ux": "ui/ux",
    "vuejs": "vue.js",
    "vue": "vue.js",
    "angularjs": "angular",
    "hf": "hugging face",
    "huggingface": "hugging face",
    "llms": "llm",
    "large language models": "llm",
    "springboot": "spring boot",
    "dsa": "data structures",
}


def compact_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def normalize_skill(skill: str) -> str:
    normalized = compact_whitespace(skill).lower()
    return SKILL_ALIASES.get(normalized, normalized)


def unique_preserve_order(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        cleaned = compact_whitespace(value)
        if not cleaned:
            continue
        key = normalize_skill(cleaned)
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


def extract_phone_matches(text: str) -> list[str]:
    """Return realistic phone strings while rejecting year ranges like 2019-2023."""
    matches: list[str] = []
    for raw in PHONE_RE.findall(text or ""):
        candidate = compact_whitespace(raw)
        if _YEAR_RANGE_RE.match(candidate):
            continue
        digits = re.sub(r"\D", "", candidate)
        if 9 <= len(digits) <= 15:
            matches.append(candidate)
    return matches


def alias_from_index(index: int) -> str:
    return f"Candidate-{index:03d}"


def sanitize_filename(name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip())
    return safe or f"resume_{uuid.uuid4().hex[:8]}"


def sanitize_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula injection (=, +, -, @, tab, CR)."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def safe_format(template: str, **kwargs: object) -> str:
    """Replace {placeholders} without str.format brace-injection risks."""
    result = template or ""
    for key, value in kwargs.items():
        token = "{" + key + "}"
        safe_value = str(value if value is not None else "").replace("{", "(").replace("}", ")")
        result = result.replace(token, safe_value)
    return result


def parse_salary_value(raw_value: str | None) -> float | None:
    if not raw_value:
        return None

    cleaned = raw_value.lower().strip()
    match = re.search(
        r"(?P<number>\d+(?:,\d+)*(?:\.\d+)?)\s*(?P<unit>k|m|lpa|lakh|lakhs|lac|crore|cr)?\b",
        cleaned,
    )
    if not match:
        return None

    num_str = match.group("number")
    unit = (match.group("unit") or "").lower()

    # Handle European decimal comma like "15,5 lpa" vs grouped thousands "1,200,000" / "12,50,000"
    if "," in num_str and "." not in num_str:
        parts = num_str.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2) and unit:
            num_str = f"{parts[0]}.{parts[1]}"
        else:
            num_str = num_str.replace(",", "")
    else:
        num_str = num_str.replace(",", "")

    try:
        number = float(num_str)
    except ValueError:
        return None

    multipliers = {
        "k": 1_000,
        "m": 1_000_000,
        "lpa": 100_000,
        "lakh": 100_000,
        "lakhs": 100_000,
        "lac": 100_000,
        "crore": 10_000_000,
        "cr": 10_000_000,
    }
    return number * multipliers.get(unit, 1)


def guess_portfolio_url(urls: Iterable[str]) -> str | None:
    for url in urls:
        lowered = url.lower()
        if "github.com" in lowered:
            continue
        if any(hint in lowered for hint in PORTFOLIO_HINTS):
            return url
    for url in urls:
        lowered = url.lower()
        if "linkedin.com" not in lowered and "github.com" not in lowered:
            return url
    return None
