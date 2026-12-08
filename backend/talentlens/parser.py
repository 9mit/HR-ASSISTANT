from __future__ import annotations

import io
import re
import zipfile
from datetime import datetime
from html import unescape
from pathlib import Path
from defusedxml import ElementTree

import logging

from pypdf import PdfReader

from .schemas import ParsedResume
from .security import validate_github_username
from .utils import (
    EMAIL_RE,
    GITHUB_RE,
    URL_RE,
    compact_whitespace,
    extract_phone_matches,
    guess_portfolio_url,
    normalize_skill,
    parse_salary_value,
    unique_preserve_order,
)

logger = logging.getLogger(__name__)

MAX_DOCX_UNCOMPRESSED_BYTES = 25 * 1024 * 1024
MAX_PDF_PAGES = 100


COMMON_SKILLS = [
    "React",
    "Next.js",
    "TypeScript",
    "JavaScript",
    "HTML",
    "CSS",
    "Tailwind",
    "Redux",
    "Vite",
    "Node.js",
    "Express",
    "Python",
    "FastAPI",
    "Django",
    "Flask",
    "Java",
    "Spring Boot",
    "C#",
    ".NET",
    "C++",
    "Go",
    "Rust",
    "Ruby",
    "Scala",
    "SQL",
    "PostgreSQL",
    "MySQL",
    "SQLite",
    "MongoDB",
    "Redis",
    "Elasticsearch",
    "Snowflake",
    "Kafka",
    "RabbitMQ",
    "Docker",
    "Kubernetes",
    "AWS",
    "Azure",
    "GCP",
    "Terraform",
    "Ansible",
    "Linux",
    "Bash",
    "Git",
    "GitHub Actions",
    "CI/CD",
    "Jenkins",
    "Prometheus",
    "Grafana",
    "Pytest",
    "Jest",
    "Playwright",
    "Cypress",
    "GraphQL",
    "REST API",
    "Microservices",
    "System Design",
    "Machine Learning",
    "Deep Learning",
    "PyTorch",
    "TensorFlow",
    "Scikit-Learn",
    "NLP",
    "LLM",
    "RAG",
    "LangChain",
    "Hugging Face",
    "Computer Vision",
    "OpenCV",
    "Pandas",
    "NumPy",
    "Spark",
    "Airflow",
    "dbt",
    "Tableau",
    "Power BI",
    "SQLAlchemy",
    "Celery",
    "Figma",
    "Design Systems",
    "UI/UX",
    "Storybook",
    "Webpack",
    "Sass",
    "Angular",
    "Vue.js",
    "Svelte",
    "PHP",
    "Laravel",
    "Salesforce",
    "Android",
    "Kotlin",
    "Swift",
    "React Native",
    "Flutter",
    "Data Structures",
    "Algorithms",
    "OOP",
    "Agile",
    "Scrum",
    "Jira",
    "Product Management",
]

# Precompiled boundary-aware skill matchers; 'Go' uses case-sensitive matching unless 'golang'
_SKILL_PATTERNS: list[tuple[str, re.Pattern[str]]] = []
for _skill in COMMON_SKILLS:
    _lower = _skill.lower()
    if _lower == "go":
        _pat = re.compile(r"(?<![A-Za-z0-9_+#.])Go(?![A-Za-z0-9_+#])|\bgolang\b")
    elif _lower == ".net":
        _pat = re.compile(r"(?<![A-Za-z0-9_+#.])\.net(?![A-Za-z0-9_+#])", re.IGNORECASE)
    elif _lower in {"c++", "c#"}:
        _pat = re.compile(rf"(?<![A-Za-z0-9_+#.]){re.escape(_skill)}(?![A-Za-z0-9_+#])", re.IGNORECASE)
    else:
        _pat = re.compile(rf"(?<![A-Za-z0-9_+#.]){re.escape(_skill)}(?![A-Za-z0-9_+#.])", re.IGNORECASE)
    _SKILL_PATTERNS.append((_skill, _pat))

# Also catch common aliases directly from prose (e.g. "Postgres", "k8s", "ReactJS")
_EXTRA_SKILL_ALIAS_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("PostgreSQL", re.compile(r"\bpostgres(?:ql)?\b", re.IGNORECASE)),
    ("Kubernetes", re.compile(r"\bk8s\b", re.IGNORECASE)),
    ("React", re.compile(r"\breact\.?js\b", re.IGNORECASE)),
    ("Next.js", re.compile(r"\bnextjs\b", re.IGNORECASE)),
    ("Node.js", re.compile(r"\bnodejs\b", re.IGNORECASE)),
    ("Vue.js", re.compile(r"\bvuejs\b", re.IGNORECASE)),
    ("Tailwind", re.compile(r"\btailwind\s*css\b", re.IGNORECASE)),
    ("Scikit-Learn", re.compile(r"\bsklearn\b", re.IGNORECASE)),
    ("GitHub Actions", re.compile(r"\bgithub\s+actions\b", re.IGNORECASE)),
]

EDUCATION_HINTS = (
    "b.tech",
    "m.tech",
    "b.e.",
    "m.e.",
    "bachelor",
    "master",
    "b.sc",
    "m.sc",
    "mba",
    "bca",
    "mca",
    "phd",
    "university",
    "college",
    "institute",
    "vidyalaya",
    "shiksha",
    "mahavidyalaya",
    "cgpa",
    "gpa",
)
CERTIFICATION_STRONG_HINTS = (
    "certification",
    "certifications",
    "certified",
    "certificate",
    "certificates",
    "pmp",
    "cka",
    "ckad",
    "csm",
    "psm",
    "cissp",
    "cism",
    "comptia",
    "itil",
    "six sigma",
    "solutions architect",
)
CERTIFICATION_CONTEXT_HINTS = ("aws", "azure", "google cloud", "gcp", "scrum", "oracle", "salesforce", "kubernetes")
ADDRESS_HINTS = ("street", "road", "avenue", "lane", "nagar", "city", "state", "pin", "zipcode", "postal")
EXPERIENCE_HINTS = ("experience", "employment", "work history", "professional summary", "career history", "kaam", "karya", "anubhav", "fresher")
PRONOUN_RE = re.compile(r"\b(he|she|him|her|his|hers|mr|mrs|ms|miss)\b", re.IGNORECASE)
LINKEDIN_RE = re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/(?:in|pub)/[A-Za-z0-9_.-]+/?", re.IGNORECASE)
SALARY_RE = re.compile(
    r"(?:"
    r"(?:expected|desired|asking|target)\s*(?:salary|compensation|ctc|package|pay)?|"
    r"(?:current)\s+(?:salary|compensation|ctc|package)|"
    r"(?:salary|compensation|ctc|package|remuneration)\s*(?:expectation|expected|range|desired)?"
    r")\s*[:\-–—=]?\s*"
    r"([\$€£₹]?\s*\d+(?:,\d+)*(?:\.\d+)?\s*(?:k|m|lpa|lakh|lakhs|lac|crore|cr)?)\b",
    re.IGNORECASE,
)
CURRENCY_SALARY_RE = re.compile(
    r"([\$€£₹]\s*\d+(?:,\d+)*(?:\.\d+)?\s*(?:k|m|lpa|lakh|lakhs|lac|crore|cr)?|\b\d+(?:\.\d+)?\s*(?:lpa|lakh|lakhs|crore|cr))\b",
    re.IGNORECASE,
)
MARITAL_STATUS_RE = re.compile(r"(?i)(marital\s*status\s*[:\-]?\s*)(single|married|unmarried|divorced|widowed)\b")
RELIGION_RE = re.compile(r"(?i)(religion\s*[:\-]?\s*)([a-zA-Z]+)")
DOB_RE = re.compile(r"(?i)((?:dob|date\s*of\s*birth)\s*[:\-]?\s*)([0-9]{1,2}[/\-\.][0-9]{1,2}[/\-\.][0-9]{2,4}|[0-9]{1,2}(?:th|st|nd|rd)?\s*[a-zA-Z]+\s*[0-9]{4})")
PARENT_NAME_RE = re.compile(r"(?i)(father\'?s?\s*name|mother\'?s?\s*name)\s*[:\-]?\s*([^\n]+)")
CATEGORY_RE = re.compile(r"(?i)(category|caste)\s*[:\-]?\s*(general|gen|sc|st|obc|ews)\b")

_MONTH_MAP = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


class ResumeParser:
    def __init__(self) -> None:
        pass

    def extract_text_from_bytes(self, file_name: str, file_bytes: bytes) -> str:
        suffix = Path(file_name).suffix.lower()
        if not file_bytes:
            return ""
        try:
            if suffix == ".pdf":
                return self._extract_pdf_bytes(file_bytes)
            if suffix == ".docx":
                return self._extract_docx_bytes(file_bytes)
            if file_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
                return file_bytes.decode("utf-16", errors="ignore")
            try:
                return file_bytes.decode("utf-8")
            except UnicodeDecodeError:
                return file_bytes.decode("cp1252", errors="ignore")
        except Exception:
            return ""

    def parse(self, file_name: str, raw_text: str) -> ParsedResume:
        # Prevent CPU exhaustion / ReDoS / memory overload on massive text
        truncated_text = (raw_text or "")[:100000]
        cleaned_text = self._clean_text(truncated_text)

        if not cleaned_text or cleaned_text.strip() == "":
            raise ValueError(
                "The resume file is empty or could not be parsed. "
                "Please make sure it contains readable text and is not corrupted."
            )

        lines = [line.strip() for line in cleaned_text.splitlines() if line.strip()]
        urls = [match[0] if isinstance(match, tuple) else match for match in URL_RE.findall(cleaned_text)]
        github_url = self._extract_github(urls, cleaned_text)
        portfolio_url = guess_portfolio_url(urls)
        email = self._extract_email(cleaned_text)
        phone = self._extract_phone(cleaned_text)
        address = self._extract_address(lines)
        name = self._extract_name(lines, email)
        if not name:
            name = self._sanitize_filename_to_name(file_name)
            logger.info("Using filename fallback for name: %s", name)

        education = self._extract_education(lines)
        experience_years = self._extract_experience_years(cleaned_text, lines)
        experience_summary = self._extract_experience_summary(lines)
        skills = self._extract_skills(cleaned_text, lines)
        certifications = self._extract_certifications(lines)
        salary_expectation = self._extract_salary_expectation(cleaned_text)
        missing_info_flags = self._missing_flags(
            email=email,
            experience_years=experience_years,
            salary_expectation=salary_expectation,
            skills=skills,
        )
        redacted_text, redactions_applied = self._redact_text(
            cleaned_text,
            name=name,
            email=email,
            phone=phone,
            address=address,
            github_url=github_url,
            portfolio_url=portfolio_url,
        )

        return ParsedResume(
            name=name,
            email=email,
            phone=phone,
            education=education,
            experience_years=experience_years,
            experience_summary=experience_summary,
            skills=skills,
            certifications=certifications,
            github_url=github_url,
            portfolio_url=portfolio_url,
            salary_expectation=salary_expectation,
            address=address,
            raw_text=cleaned_text,
            redacted_text=redacted_text,
            missing_info_flags=missing_info_flags,
            redactions_applied=redactions_applied,
        )

    def _sanitize_filename_to_name(self, filename: str) -> str:
        """Extract a usable name from a filename like 'John_Doe_Resume.pdf'."""
        name = Path(filename).stem
        name = re.sub(r"(?i)[-_]?(?:resume|cv|bio|profile|v\d+).*", "", name)
        name = name.replace("_", " ").replace("-", " ")
        cleaned = compact_whitespace(name).title()
        return cleaned or Path(filename).stem

    def _extract_pdf_bytes(self, file_bytes: bytes) -> str:
        reader = PdfReader(io.BytesIO(file_bytes))
        pages_slice = reader.pages[:MAX_PDF_PAGES]
        pages = [page.extract_text() or "" for page in pages_slice]
        text = "\n".join(pages)

        # Extract hyperlink URLs from PDF annotations (clickable links not in text layer).
        annotation_urls: list[str] = []
        for page in pages_slice:
            try:
                annots = page.get("/Annots")
                if not annots:
                    continue
                for annot_ref in annots:
                    try:
                        annot = annot_ref.get_object()
                        action = annot.get("/A")
                        if action and "/URI" in action:
                            uri = str(action["/URI"])
                            if uri and uri not in text:
                                annotation_urls.append(uri)
                    except Exception:
                        continue
            except Exception:
                continue

        if annotation_urls:
            text += "\n" + "\n".join(unique_preserve_order(annotation_urls))

        return text

    @staticmethod
    def _docx_xml_to_lines(xml_bytes: bytes) -> list[str]:
        root = ElementTree.fromstring(xml_bytes)
        lines: list[str] = []
        for elem in root.iter():
            tag = elem.tag.split("}")[-1]
            if tag == "p":
                buf: list[str] = []
                for child in elem.iter():
                    ctag = child.tag.split("}")[-1]
                    if ctag == "t" and child.text:
                        buf.append(child.text)
                    elif ctag == "tab":
                        buf.append(" ")
                    elif ctag in {"br", "cr"}:
                        buf.append("\n")
                para_text = "".join(buf).strip()
                if para_text:
                    lines.extend(line.strip() for line in para_text.splitlines() if line.strip())
        return lines

    def _extract_docx_bytes(self, file_bytes: bytes) -> str:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as archive:
            total_uncompressed = sum(info.file_size for info in archive.infolist())
            if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                raise ValueError("DOCX archive exceeds safe size limit")

            lines: list[str] = []
            # Headers often hold candidate contact info
            names = archive.namelist()
            xml_parts = sorted(n for n in names if re.fullmatch(r"word/header\d*\.xml", n))
            if "word/document.xml" in names:
                xml_parts.append("word/document.xml")
            xml_parts.extend(sorted(n for n in names if re.fullmatch(r"word/footer\d*\.xml", n)))

            for part_name in xml_parts:
                try:
                    part_bytes = archive.read(part_name)
                    lines.extend(self._docx_xml_to_lines(part_bytes))
                except Exception:
                    continue

            # Also read hyperlink relationships (URLs behind clickable text).
            hyperlink_urls: list[str] = []
            for rel_name in ("word/_rels/document.xml.rels",):
                try:
                    rels_bytes = archive.read(rel_name)
                    rels_root = ElementTree.fromstring(rels_bytes)
                    for rel in rels_root:
                        rel_type = rel.get("Type", "")
                        target = rel.get("Target", "")
                        target_mode = rel.get("TargetMode", "")
                        if target_mode == "External" and (
                            "hyperlink" in rel_type.lower() or target.startswith("http")
                        ):
                            hyperlink_urls.append(target)
                except (KeyError, Exception):
                    pass

        text = "\n".join(lines)
        if hyperlink_urls:
            text += "\n" + "\n".join(unique_preserve_order(hyperlink_urls))
        return text

    def _clean_text(self, raw_text: str) -> str:
        if not raw_text:
            return ""
        raw_text = unescape(raw_text.replace("\x00", " ")).lstrip("\ufeff")
        raw_text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
        raw_text = re.sub(r"\n{3,}", "\n\n", raw_text)
        return raw_text.strip()

    def _extract_email(self, text: str) -> str | None:
        match = EMAIL_RE.search(text)
        return match.group(1) if match else None

    def _extract_phone(self, text: str) -> str | None:
        matches = extract_phone_matches(text)
        return matches[0] if matches else None

    def _extract_name(self, lines: list[str], email: str | None) -> str | None:
        """Heuristic to extract name from early lines, avoiding contact info, titles, and headings."""
        banned_terms = {
            "resume", "curriculum vitae", "cv", "developer", "engineer", "architect",
            "manager", "director", "lead", "specialist", "analyst", "consultant",
            "intern", "scientist", "designer", "linkedin", "github", "portfolio",
            "profile", "summary", "objective", "experience", "education", "skills",
            "projects", "certifications", "contact", "achievements", "references",
            "languages", "interests", "technical", "software", "frontend", "backend",
            "full stack", "fullstack", "devops", "machine learning", "data science",
            "india", "usa", "uk", "delhi", "bangalore", "bengaluru", "mumbai",
            "hyderabad", "chennai", "pune", "california", "new york", "london", "san francisco",
        }
        for line in lines[:10]:
            normalized = compact_whitespace(line)
            if not normalized or len(normalized) > 50:
                continue
            if any(sym in normalized for sym in ("@", "http", "www.", ":", "|", "/")):
                continue
            lowered = normalized.lower()
            if any(re.search(rf"\b{re.escape(t)}\b", lowered) for t in banned_terms):
                continue
            if email and email.lower() in lowered:
                continue
            if any(char.isdigit() for char in normalized):
                continue
            words = normalized.split()
            if 2 <= len(words) <= 4:
                cleaned_words = [w.strip(".,") for w in words]
                if all(w and w[0].isupper() and re.fullmatch(r"[A-Za-z][A-Za-z'-]*", w) for w in cleaned_words):
                    return " ".join(cleaned_words)
        return None

    def _extract_education(self, lines: list[str]) -> str | None:
        education_lines = [line for line in lines if any(hint in line.lower() for hint in EDUCATION_HINTS)]
        if not education_lines:
            return None
        return "\n".join(education_lines[:4])

    def _extract_experience_years(self, text: str, lines: list[str] | None = None) -> float | None:
        # 1. Explicit years of experience mentions (avoiding "years ago" / "years old")
        explicit_matches = re.findall(
            r"(\d+(?:\.\d+)?)\s*\+?\s*(?:years|yrs)\b(?!\s*(?:ago|old))",
            text,
            flags=re.IGNORECASE,
        )
        explicit_years = 0.0
        for val in explicit_matches:
            num = float(val)
            if 0 < num <= 45:
                explicit_years = max(explicit_years, num)

        # 2. Date-range extraction outside Education lines, merging overlapping spans
        now = datetime.now()
        current_ym = now.year + (now.month - 1) / 12.0
        work_lines: list[str] = []
        in_edu_section = False
        for line in (lines or text.splitlines()):
            low = line.lower().strip()
            if re.match(r"^(education|academic|qualifications?)\b", low):
                in_edu_section = True
                continue
            if in_edu_section and re.match(r"^(experience|employment|work|projects|skills|certifications|summary)\b", low):
                in_edu_section = False
            if in_edu_section or any(h in low for h in EDUCATION_HINTS):
                continue
            work_lines.append(line)

        work_text = "\n".join(work_lines)
        intervals: list[tuple[float, float]] = []

        # Month-Year ranges: e.g. "Jan 2020 - Present", "March 2019 – Dec 2022"
        month_names = "|".join(_MONTH_MAP.keys())
        month_range_re = re.compile(
            rf"(?P<sm>{month_names})\.?\s*(?P<sy>(?:19|20)\d{{2}})\s*(?:[-–—]+|\bto\b)\s*(?:(?P<em>{month_names})\.?\s*(?P<ey>(?:19|20)\d{{2}})|(?P<cur>present|current|now|till\s*date))",
            re.IGNORECASE,
        )
        consumed_spans: list[tuple[int, int]] = []
        for m in month_range_re.finditer(work_text):
            consumed_spans.append(m.span())
            s_month = _MONTH_MAP[m.group("sm").lower()]
            s_year = int(m.group("sy"))
            start = s_year + (s_month - 1) / 12.0
            if m.group("cur"):
                end = current_ym
            else:
                e_month = _MONTH_MAP[m.group("em").lower()]
                e_year = int(m.group("ey"))
                end = e_year + e_month / 12.0
            if start <= end and (end - start) <= 45:
                intervals.append((start, end))

        # Numeric year ranges: e.g. "2019 - 2023", "2021 – Present"
        year_range_re = re.compile(
            r"\b(?P<sy>(?:19|20)\d{2})\s*(?:[-–—]+|\bto\b)\s*(?P<ey>(?:19|20)\d{2}|present|current|now|till\s*date)\b",
            re.IGNORECASE,
        )
        for m in year_range_re.finditer(work_text):
            # Skip matches already covered by month-year ranges
            if any(cs <= m.start() and m.end() <= ce for cs, ce in consumed_spans):
                continue
            start = float(int(m.group("sy")))
            raw_end = m.group("ey").lower()
            end = current_ym if raw_end.startswith(("present", "current", "now", "till")) else float(int(raw_end))
            if start <= end and (end - start) <= 45:
                intervals.append((start, end))

        interval_years = 0.0
        if intervals:
            intervals.sort(key=lambda item: item[0])
            merged: list[list[float]] = [[intervals[0][0], intervals[0][1]]]
            for start, end in intervals[1:]:
                if start <= merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], end)
                else:
                    merged.append([start, end])
            interval_years = sum(end - start for start, end in merged)

        best = max(explicit_years, interval_years)
        if best <= 0:
            return None
        return round(min(best, 45.0), 1)

    def _extract_experience_summary(self, lines: list[str]) -> str | None:
        summary_lines: list[str] = []
        capture = False
        for line in lines:
            lowered = line.lower()
            if any(hint in lowered for hint in EXPERIENCE_HINTS):
                capture = True
                continue
            if capture and re.match(r"^(education|skills|technical skills|certifications|projects|languages|interests|achievements)\b[:\s]*$", lowered):
                break
            if capture:
                summary_lines.append(line)
            if len(summary_lines) >= 6:
                break
        if summary_lines:
            return "\n".join(summary_lines)
        interesting = [line for line in lines if any(token in line.lower() for token in ("developed", "built", "led", "designed", "implemented", "architected"))]
        if interesting:
            return "\n".join(interesting[:4])

        sentences = re.split(r"(?<=[.!?])\s+", "\n".join(lines))
        action_sentences = [
            sent.strip() for sent in sentences
            if any(token in sent.lower() for token in ("developed", "built", "led", "designed", "implemented", "architected"))
        ]
        if action_sentences:
            return "\n".join(action_sentences[:4])
        return None

    def _extract_skills(self, text: str, lines: list[str]) -> list[str]:
        detected: list[str] = []
        for skill, pattern in _SKILL_PATTERNS:
            if pattern.search(text):
                detected.append(skill)
        for canonical, alias_pat in _EXTRA_SKILL_ALIAS_PATTERNS:
            if alias_pat.search(text):
                detected.append(canonical)

        # Also harvest structured skill lines like "Skills: Python, FastAPI, Go"
        skill_header_re = re.compile(
            r"^(?:technical\s+skills|core\s+skills|skills|tech\s+stack|technologies|tools(?:\s*&\s*technologies)?|competencies)\s*[:\-–—|]\s*(.+)$",
            re.IGNORECASE,
        )
        for line in lines:
            m = skill_header_re.match(line)
            if m:
                raw_chunks = re.split(r"[,;|•·]+", m.group(1))
                for chunk in raw_chunks:
                    cleaned = compact_whitespace(chunk).strip("-•· ")
                    if cleaned and len(cleaned) <= 45 and len(cleaned.split()) <= 4:
                        if normalize_skill(cleaned) == "go":
                            detected.append("Go")
                        else:
                            detected.append(cleaned)

        return unique_preserve_order(detected)

    def _extract_certifications(self, lines: list[str]) -> list[str]:
        certs: list[str] = []
        in_cert_section = False
        for line in lines:
            low = line.lower().strip()
            if re.match(r"^(certifications?|licenses?(?:\s*&\s*certifications?)?)\b[:\s]*$", low):
                in_cert_section = True
                continue
            if in_cert_section and re.match(r"^(experience|education|skills|projects|summary|languages|interests)\b[:\s]*$", low):
                in_cert_section = False
                continue

            if in_cert_section:
                certs.append(line.lstrip("-•· ").strip())
                continue

            has_strong = any(re.search(rf"\b{re.escape(h)}\b", low) for h in CERTIFICATION_STRONG_HINTS)
            if has_strong:
                certs.append(line.lstrip("-•· ").strip())
            elif any(ctx in low for ctx in CERTIFICATION_CONTEXT_HINTS) and any(
                kw in low for kw in ("certified", "certification", "certificate", "badge", "credential", "exam")
            ):
                certs.append(line.lstrip("-•· ").strip())

        return unique_preserve_order(certs[:6])

    def _extract_github(self, urls: list[str], text: str) -> str | None:
        for url in urls:
            if "github.com" in url.lower():
                match = GITHUB_RE.search(url)
                if match and validate_github_username(match.group(1)):
                    return self._normalize_url(url)
        match = GITHUB_RE.search(text)
        if match and validate_github_username(match.group(1)):
            return f"https://github.com/{match.group(1)}"
        # Require explicit separator (: or - or @) so "GitHub Actions" doesn't match
        username_match = re.search(r"github\s*[:\-]\s*@?([A-Za-z0-9_.-]+)", text, flags=re.IGNORECASE)
        if username_match:
            username = validate_github_username(username_match.group(1))
            if username:
                return f"https://github.com/{username}"
        return None

    def _normalize_url(self, url: str) -> str:
        cleaned = url.rstrip(")>; ").rstrip(",")
        if cleaned.lower().startswith("www."):
            return f"https://{cleaned}"
        return cleaned

    def _extract_address(self, lines: list[str]) -> str | None:
        candidates = [line for line in lines[:12] if any(re.search(rf"\b{re.escape(hint)}\b", line.lower()) for hint in ADDRESS_HINTS)]
        return "\n".join(candidates[:2]) or None

    def _extract_salary_expectation(self, text: str) -> float | None:
        match = SALARY_RE.search(text)
        if match:
            val = parse_salary_value(match.group(1))
            if val is not None and val > 0:
                return val

        # Fallback: currency-prefixed or explicit LPA/Lakh/Crore amounts in lines mentioning pay/salary/CTC
        for line in text.splitlines():
            low = line.lower()
            if any(kw in low for kw in ("salary", "ctc", "compensation", "expected", "package", "pay", "lpa", "lakh", "crore")):
                cur = CURRENCY_SALARY_RE.search(line)
                if cur:
                    val = parse_salary_value(cur.group(1))
                    if val is not None and val > 0:
                        return val
        return None

    def _missing_flags(
        self,
        *,
        email: str | None,
        experience_years: float | None,
        salary_expectation: float | None,
        skills: list[str],
    ) -> list[str]:
        flags: list[str] = []
        if not email:
            flags.append("missing_email")
        if not experience_years:
            flags.append("missing_experience_years")
        if salary_expectation is None:
            flags.append("missing_salary_expectation")
        if not skills:
            flags.append("missing_skills")
        return flags

    def _redact_text(
        self,
        text: str,
        *,
        name: str | None,
        email: str | None,
        phone: str | None,
        address: str | None,
        github_url: str | None,
        portfolio_url: str | None,
    ) -> tuple[str, list[str]]:
        redacted = text
        actions: list[str] = []

        if email:
            redacted = redacted.replace(email, "[REDACTED_EMAIL]")
            actions.append("email")
        if phone:
            redacted = redacted.replace(phone, "[REDACTED_PHONE]")
            actions.append("phone")
        if name and len(name.strip()) >= 3:
            redacted = re.sub(rf"\b{re.escape(name.strip())}\b", "[REDACTED_NAME]", redacted, flags=re.IGNORECASE)
            actions.append("name")
        if address:
            redacted = redacted.replace(address, "[REDACTED_ADDRESS]")
            actions.append("address")
        if github_url:
            redacted = redacted.replace(github_url, "[GITHUB_LINK]")
            actions.append("github_link")
        if portfolio_url:
            redacted = redacted.replace(portfolio_url, "[PORTFOLIO_LINK]")
            actions.append("portfolio_link")

        if LINKEDIN_RE.search(redacted):
            redacted = LINKEDIN_RE.sub("[LINKEDIN_LINK]", redacted)
            actions.append("linkedin_link")

        if PRONOUN_RE.search(redacted):
            redacted = PRONOUN_RE.sub("[REDACTED_GENDER_MARKER]", redacted)
            actions.append("gender_markers")

        # Hyper-aggressive PII redaction for India-focused contexts
        if MARITAL_STATUS_RE.search(redacted):
            redacted = MARITAL_STATUS_RE.sub(r"\g<1>[REDACTED_MARITAL_STATUS]", redacted)
            actions.append("marital_status")

        if RELIGION_RE.search(redacted):
            redacted = RELIGION_RE.sub(r"\g<1>[REDACTED_RELIGION]", redacted)
            actions.append("religion")

        if DOB_RE.search(redacted):
            redacted = DOB_RE.sub(r"\g<1>[REDACTED_DOB]", redacted)
            actions.append("dob")

        if PARENT_NAME_RE.search(redacted):
            redacted = PARENT_NAME_RE.sub(r"\g<1>[REDACTED_PARENT_NAME]", redacted)
            actions.append("parent_name")

        if CATEGORY_RE.search(redacted):
            redacted = CATEGORY_RE.sub(r"\g<1>[REDACTED_CATEGORY]", redacted)
            actions.append("category")

        for match in EMAIL_RE.findall(redacted):
            redacted = redacted.replace(match, "[REDACTED_EMAIL]")
            if "email" not in actions:
                actions.append("email")
        for match in extract_phone_matches(redacted):
            redacted = redacted.replace(match, "[REDACTED_PHONE]")
            if "phone" not in actions:
                actions.append("phone")

        return redacted, unique_preserve_order(actions)
