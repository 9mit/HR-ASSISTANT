import io
import zipfile

from talentlens.parser import ResumeParser
from talentlens.utils import extract_phone_matches, normalize_skill, parse_salary_value, sanitize_csv_cell


def _build_docx_bytes(document_xml: str, header_xml: str | None = None, rels_xml: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", document_xml)
        if header_xml:
            zf.writestr("word/header1.xml", header_xml)
        if rels_xml:
            zf.writestr("word/_rels/document.xml.rels", rels_xml)
    return buf.getvalue()


def test_salary_parsing_indian_and_western_formats():
    assert parse_salary_value("1,200,000") == 1_200_000.0
    assert parse_salary_value("12,50,000") == 1_250_000.0
    assert parse_salary_value("15.5 LPA") == 1_550_000.0
    assert parse_salary_value("15,5 lpa") == 1_550_000.0
    assert parse_salary_value("$140k") == 140_000.0
    assert parse_salary_value("1.2 Cr") == 12_000_000.0


def test_phone_matching_rejects_date_ranges():
    text = "Work History: 2019 - 2023 Senior Engineer\nPhone: +91 98765 43210\nAlt: (415) 555-0199"
    matches = extract_phone_matches(text)
    assert "+91 98765 43210" in matches
    assert "(415) 555-0199" in matches
    assert all("2019" not in m for m in matches)


def test_skill_extraction_respects_boundaries_and_aliases():
    parser = ResumeParser()
    resume = """
    Priya Nair
    priya@example.com
    Summary: Built a good trusted solution with great access controls and digital workflows.
    Also migrated PostgreSQL, k8s, ReactJS, and C#/.NET services.
    Skills: Python, FastAPI, Docker, Go
    """
    parsed = parser.parse("priya.txt", resume)
    norm = {normalize_skill(s) for s in parsed.skills}
    assert "python" in norm
    assert "fastapi" in norm
    assert "docker" in norm
    assert "go" in norm
    assert "postgresql" in norm
    assert "kubernetes" in norm
    assert "react" in norm
    assert "c#" in norm
    assert ".net" in norm
    # False substring triggers must NOT match
    assert "rust" not in norm
    assert "css" not in norm
    assert "git" not in norm
    assert "java" not in norm
    assert "sql" not in norm


def test_go_not_matched_in_prose():
    parser = ResumeParser()
    resume = """
    Alex Rivera
    alex@example.com
    Led go-to-market initiatives and ready to go production launches using Python and PostgreSQL.
    """
    parsed = parser.parse("alex.txt", resume)
    norm = {normalize_skill(s) for s in parsed.skills}
    assert "go" not in norm
    assert "python" in norm


def test_experience_years_merges_intervals_and_ignores_education():
    parser = ResumeParser()
    resume = """
    Rohan Verma
    rohan@example.com
    Experience
    Senior Engineer, Acme (Jan 2020 – Jan 2024)
    Engineer, Beta Corp (Jan 2018 – Jan 2020)
    Education
    B.Tech Computer Science, National Institute (2014 – 2018)
    """
    parsed = parser.parse("rohan.txt", resume)
    # 2018..2020 (2 yrs) + 2020..2024 (4 yrs) = ~6 years, NOT counting 2014..2018 education
    assert parsed.experience_years is not None
    assert 5.8 <= parsed.experience_years <= 6.3


def test_salary_expectation_ignores_zip_codes_and_traffic_numbers():
    parser = ResumeParser()
    resume = """
    Neha Kapoor
    neha@example.com
    Current Location: 560001
    Scaled API to 100k requests per second and 10M monthly active users.
    Expected Salary: 18 LPA
    Skills: Python, FastAPI
    """
    parsed = parser.parse("neha.txt", resume)
    assert parsed.salary_expectation == 1_800_000.0


def test_salary_expectation_missing_when_only_traffic_mentions():
    parser = ResumeParser()
    resume = """
    Samir Patel
    samir@example.com
    Current Location: 400001
    Built pipelines handling 500k events/sec and 4k video streams.
    Skills: Python, Kafka
    """
    parsed = parser.parse("samir.txt", resume)
    assert parsed.salary_expectation is None


def test_github_ignores_github_actions_and_extracts_real_handle():
    parser = ResumeParser()
    resume = """
    Maya Lin
    maya@example.com
    Automated CI/CD pipelines using GitHub Actions and Docker.
    Skills: Python, Docker, GitHub Actions
    """
    parsed = parser.parse("maya.txt", resume)
    assert parsed.github_url is None

    resume_with_handle = resume + "\nGitHub: @maya-codes\n"
    parsed2 = parser.parse("maya2.txt", resume_with_handle)
    assert parsed2.github_url == "https://github.com/maya-codes"


def test_certifications_ignores_plain_cloud_experience():
    parser = ResumeParser()
    resume = """
    Karan Mehta
    karan@example.com
    Experience:
    - Deployed containerized APIs on AWS ECS and Azure AKS.
    - AWS Certified Solutions Architect Associate
    """
    parsed = parser.parse("karan.txt", resume)
    assert len(parsed.certifications) == 1
    assert "AWS Certified Solutions Architect" in parsed.certifications[0]


def test_redaction_preserves_dates_and_tracks_real_gender_markers():
    parser = ResumeParser()
    resume_no_pronouns = """
    Arjun Rao
    arjun.rao@example.com
    +91 98765 43210
    Experience: Software Engineer (2019 - 2023)
    Skills: Python, React
    """
    parsed = parser.parse("arjun.txt", resume_no_pronouns)
    assert "2019 - 2023" in parsed.redacted_text
    assert "[REDACTED_NAME]" in parsed.redacted_text
    assert "[REDACTED_EMAIL]" in parsed.redacted_text
    assert "[REDACTED_PHONE]" in parsed.redacted_text
    assert "gender_markers" not in parsed.redactions_applied


def test_docx_preserves_split_runs_headers_and_hyperlinks():
    parser = ResumeParser()
    header_xml = (
        '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:p><w:r><w:t>Elena </w:t></w:r><w:r><w:t>Gilbert</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>elena</w:t></w:r><w:r><w:t>@example.com</w:t></w:r></w:p>'
        '</w:hdr>'
    )
    doc_xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body>'
        '<w:p><w:r><w:t>Skills: Py</w:t></w:r><w:r><w:t>thon, FastAPI, Docker</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>Expected Salary: $150k</w:t></w:r></w:p>'
        '</w:body></w:document>'
    )
    rels_xml = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
        'Target="https://github.com/elena-dev" TargetMode="External"/>'
        '</Relationships>'
    )
    docx_bytes = _build_docx_bytes(doc_xml, header_xml=header_xml, rels_xml=rels_xml)
    text = parser.extract_text_from_bytes("elena.docx", docx_bytes)
    parsed = parser.parse("elena.docx", text)
    assert parsed.name == "Elena Gilbert"
    assert parsed.email == "elena@example.com"
    assert parsed.github_url == "https://github.com/elena-dev"
    assert parsed.salary_expectation == 150_000.0
    assert {normalize_skill(s) for s in parsed.skills} >= {"python", "fastapi", "docker"}


def test_csv_formula_sanitization():
    assert sanitize_csv_cell("=CMD|'/C calc'!A0") == "'=CMD|'/C calc'!A0"
    assert sanitize_csv_cell("+1234") == "'+1234"
    assert sanitize_csv_cell("-SUM(A1:A2)") == "'-SUM(A1:A2)"
    assert sanitize_csv_cell("@malicious") == "'@malicious"
    assert sanitize_csv_cell("Jane Doe") == "Jane Doe"
