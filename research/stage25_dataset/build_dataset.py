"""Builds the independent Stage 2.5 real-world evaluation dataset inside stage25_dataset/.

Generates:
- 50 diverse synthetic resumes across PDF (.pdf), DOCX (.docx), and TXT (.txt),
  spanning 4 experience levels (fresher, entry-level, intermediate, experienced),
  7 domains (software, cybersecurity, data_science, cloud, devops, business, healthcare),
  and short/medium/long lengths, including unseen domain skills and objective-only traps.
- 30 diverse realistic job descriptions (.txt) across all 7 domains with AND/OR clauses.
- 105 annotated resume-job pairs in stage25_dataset/annotations.json.

Ground-truth expectations are computed deterministically from manual annotations
before any model evaluation and never modified afterwards.
"""

import json
from pathlib import Path
import sys
from xml.sax.saxutils import escape as xml_escape
import zipfile

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from pypdf import PdfReader  # noqa: E402
from test_local_ai_pipeline import CONTROLLED_CANONICAL_SKILLS  # noqa: E402
from test_skill_matching import normalize_skill, validate_skill_matching  # noqa: E402


DATASET_DIR = Path(__file__).resolve().parent
RESUMES_DIR = DATASET_DIR / "resumes"
JOBS_DIR = DATASET_DIR / "jobs"
KNOWN_CANONICAL_NORMS = {normalize_skill(s) for s in CONTROLLED_CANONICAL_SKILLS}


def _pdf_escape(text: str) -> str:
    ascii_text = (
        text.replace("\u2014", "-")
        .replace("\u2013", "-")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2022", "-")
    )
    ascii_text = ascii_text.encode("latin-1", errors="replace").decode("latin-1")
    return ascii_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def write_valid_pdf(path: Path, text: str) -> None:
    """Write a clean, valid PDF 1.4 document readable by pypdf without external dependencies."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    wrapped: list[str] = []
    for line in lines:
        words = line.split()
        cur: list[str] = []
        for w in words:
            if sum(len(x) + 1 for x in cur) + len(w) > 88:
                wrapped.append(" ".join(cur))
                cur = [w]
            else:
                cur.append(w)
        if cur:
            wrapped.append(" ".join(cur))

    # Split across pages (48 lines per page)
    pages_lines = [wrapped[i : i + 48] for i in range(0, len(wrapped), 48)] or [[""]]
    objects: list[bytes] = []

    # Object 1: Catalog, Object 2: Pages, Object 3: Font
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    page_obj_nums = []
    next_obj_num = 4
    page_entries = []

    for p_lines in pages_lines:
        stream_cmds = ["BT", "/F1 10 Tf", "50 750 Td", "14 TL"]
        for idx, pl in enumerate(p_lines):
            esc = _pdf_escape(pl)
            if idx == 0:
                stream_cmds.append(f"({esc}) Tj")
            else:
                stream_cmds.append(f"T* ({esc}) Tj")
        stream_cmds.append("ET")
        stream_bytes = ("\n".join(stream_cmds) + "\n").encode("latin-1")
        content_num = next_obj_num
        page_num = next_obj_num + 1
        next_obj_num += 2
        page_obj_nums.append(page_num)
        page_entries.append(
            f"{content_num} 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
            + stream_bytes
            + b"endstream\nendobj\n"
        )
        page_entries.append(
            (
                f"{page_num} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_num} 0 R >>\nendobj\n"
            ).encode("latin-1")
        )

    kids = " ".join(f"{n} 0 R" for n in page_obj_nums)
    objects.append(f"2 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {len(page_obj_nums)} >>\nendobj\n".encode("latin-1"))
    objects.append(b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n")
    objects.extend(page_entries)

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    path.write_bytes(bytes(out))


def write_valid_docx(path: Path, text: str) -> None:
    """Write a standards-compliant OOXML .docx document using stdlib zipfile + XML."""
    paragraphs = []
    for line in text.splitlines():
        clean = line.rstrip()
        if clean:
            paragraphs.append(
                f"<w:p><w:r><w:t xml:space=\"preserve\">{xml_escape(clean)}</w:t></w:r></w:p>"
            )
    body_xml = "".join(paragraphs)
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body_xml}</w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels_xml)
        zf.writestr("word/document.xml", doc_xml)


def _length_bucket(text: str) -> str:
    n = len(text.splitlines())
    if n <= 5:
        return "short"
    if n <= 10:
        return "medium"
    return "long"


# ---------------------------------------------------------------------------
# 50 Curated Synthetic Resumes (All 7 Domains, 4 Levels, 3 Formats)
# ---------------------------------------------------------------------------
RESUME_SPECS = [
    # --- SOFTWARE DEVELOPMENT (10) ---
    {
        "id": "R01", "domain": "software", "level": "fresher", "format": "txt",
        "text": (
            "Candidate R01 - Computer Science Graduate\n"
            "Education: B.S. in Computer Science, 2026.\n"
            "Academic Projects:\n"
            "- Course Portal: Built REST APIs in Python and FastAPI backed by PostgreSQL.\n"
            "- UI Dashboard: Created HTML and CSS views with Git version control."
        ),
        "true_skills": ["REST APIs", "Python", "FastAPI", "PostgreSQL", "HTML", "CSS", "Git"],
        "objective_only": [],
    },
    {
        "id": "R02", "domain": "software", "level": "entry-level", "format": "pdf",
        "text": (
            "Candidate R02 - Junior Backend Developer\n"
            "Career Objective: Seeking a distributed systems role to learn Go and Kafka.\n"
            "Experience:\n"
            "- Software Engineering Intern (2025): Built Flask microservices using Python and SQLite.\n"
            "Technical Skills: Docker, PostgreSQL, Git."
        ),
        "true_skills": ["Flask", "Python", "SQLite", "Docker", "PostgreSQL", "Git"],
        "objective_only": ["Go", "Kafka"],
    },
    {
        "id": "R03", "domain": "software", "level": "intermediate", "format": "docx",
        "text": (
            "Candidate R03 - Full Stack Engineer\n"
            "Summary: Full Stack developer specializing in web platforms.\n"
            "Work History:\n"
            "- Senior Associate Developer (2022-2026): Engineered React and TypeScript interfaces and Node.js services.\n"
            "- Backend Engineer (2020-2022): Designed GraphQL schemas and Postgres databases.\n"
            "Projects:\n"
            "- Realtime Cache: Built Next.js SSR pages cached with Redis."
        ),
        "true_skills": ["React", "TypeScript", "Node.js", "GraphQL", "Postgres", "Next.js", "Redis"],
        "objective_only": [],
    },
    {
        "id": "R04", "domain": "software", "level": "experienced", "format": "pdf",
        "text": (
            "Candidate R04 - Staff Backend Architect\n"
            "Professional Summary: 9 years designing distributed enterprise systems.\n"
            "Work History:\n"
            "1) Staff Engineer, CorePay (2023-2026): Led Java and Spring Boot payment platforms with Kafka event streams and gRPC APIs.\n"
            "2) Senior Engineer, LedgerFlow (2019-2023): Scaled PostgreSQL clusters, Redis caches, and Docker microservices on AWS.\n"
            "3) Software Developer, NetApps (2017-2019): Maintained Python automation scripts, REST APIs, and Linux tooling.\n"
            "Certifications:\n"
            "- Oracle Certified Professional Java Developer."
        ),
        "true_skills": ["Java", "Spring Boot", "Kafka", "gRPC", "PostgreSQL", "Redis", "Docker", "AWS", "Python", "REST APIs", "Linux"],
        "objective_only": [],
    },
    {
        "id": "R05", "domain": "software", "level": "experienced", "format": "docx",
        "text": (
            "Candidate R05 - Principal .NET Systems Engineer\n"
            "Work Experience:\n"
            "- Principal Engineer (2020-2026): Architected ASP.NET and C# enterprise services running on .NET with SQL databases.\n"
            "- Systems Developer (2017-2020): Built C++ low-latency pricing modules and RabbitMQ message queues.\n"
            "Technical Skills: CI/CD, Docker, Azure, Git."
        ),
        "true_skills": ["ASP.NET", "C#", ".NET", "SQL", "C++", "RabbitMQ", "CI/CD", "Docker", "Azure", "Git"],
        "objective_only": [],
    },
    {
        "id": "R06", "domain": "software", "level": "fresher", "format": "pdf",
        "text": (
            "Candidate R06 - Software Fresher\n"
            "Career Objective: Aspiring to learn Rust and Kubernetes in production.\n"
            "Projects:\n"
            "- Blog Engine: Implemented Django endpoints, HTML templates, and CSS styling.\n"
            "- CLI Tool: Wrote Python utilities tracked in Git."
        ),
        "true_skills": ["Django", "HTML", "CSS", "Python", "Git"],
        "objective_only": ["Rust", "Kubernetes"],
    },
    {
        "id": "R07", "domain": "software", "level": "entry-level", "format": "docx",
        "text": (
            "Candidate R07 - Frontend Developer\n"
            "Experience:\n"
            "- Junior Frontend Engineer (2024-2026): Built React and JavaScript components with Next.js.\n"
            "- Intern (2023): Wrote GraphQL client queries and CSS modules."
        ),
        "true_skills": ["React", "JavaScript", "Next.js", "GraphQL", "CSS"],
        "objective_only": [],
    },
    {
        "id": "R08", "domain": "software", "level": "intermediate", "format": "txt",
        "text": (
            "Candidate R08 - Systems & Research Software Engineer\n"
            "Summary: Experienced in Research and Development software tooling.\n"
            "Experience:\n"
            "- Software Engineer (2021-2025): Built Go backend workers, MongoDB storage pipelines, and Docker containers.\n"
            "- Academic Projects: Implemented Objective-C mobile utilities."
        ),
        "true_skills": ["Research and Development", "Go", "MongoDB", "Docker", "Objective-C"],
        "objective_only": [],
    },
    {
        "id": "R09", "domain": "software", "level": "intermediate", "format": "pdf",
        "text": (
            "Candidate R09 - Python Backend Engineer\n"
            "Work History:\n"
            "- Backend Engineer (2022-2026): Built asynchronous FastAPI services with Celery workers and PostgreSQL.\n"
            "- Software Developer (2020-2022): Created Django web portals backed by MySQL and Redis."
        ),
        "true_skills": ["FastAPI", "Celery", "PostgreSQL", "Django", "MySQL", "Redis"],
        "objective_only": [],
    },
    {
        "id": "R10", "domain": "software", "level": "experienced", "format": "docx",
        "text": (
            "Candidate R10 - Distributed Services Engineer\n"
            "Experience:\n"
            "1) Lead Developer (2021-2026): Built Rust microservices, Kafka pipelines, and PostgreSQL storage.\n"
            "2) Senior Engineer (2018-2021): Designed Python APIs with Docker deployments on Linux."
        ),
        "true_skills": ["Rust", "Kafka", "PostgreSQL", "Python", "Docker", "Linux"],
        "objective_only": [],
    },
    # --- CYBERSECURITY (7) ---
    {
        "id": "R11", "domain": "cybersecurity", "level": "fresher", "format": "txt",
        "text": (
            "Candidate R11 - Cybersecurity Graduate\n"
            "Academic Projects:\n"
            "- Packet Analyzer: Inspected network traffic in Wireshark and scanned lab hosts with Nmap.\n"
            "Technical Skills: Linux, Python, OWASP."
        ),
        "true_skills": ["Wireshark", "Nmap", "Linux", "Python", "OWASP"],
        "objective_only": [],
    },
    {
        "id": "R12", "domain": "cybersecurity", "level": "entry-level", "format": "pdf",
        "text": (
            "Candidate R12 - SOC Analyst I\n"
            "Experience:\n"
            "- Junior SOC Analyst (2024-2026): Triaged alerts in Splunk SIEM and supported Incident Response on Linux endpoints.\n"
            "Certifications: CompTIA Security+."
        ),
        "true_skills": ["Splunk", "SIEM", "Incident Response", "Linux"],
        "objective_only": [],
    },
    {
        "id": "R13", "domain": "cybersecurity", "level": "intermediate", "format": "docx",
        "text": (
            "Candidate R13 - Application Security Engineer\n"
            "Work History:\n"
            "- AppSec Engineer (2021-2026): Executed Penetration Testing using Burp Suite against REST APIs built with Python.\n"
            "- Security Analyst (2019-2021): Enforced OWASP Top 10 controls and Git CI/CD security gates."
        ),
        "true_skills": ["Penetration Testing", "Burp Suite", "REST APIs", "Python", "OWASP", "Git", "CI/CD"],
        "objective_only": [],
    },
    {
        "id": "R14", "domain": "cybersecurity", "level": "experienced", "format": "pdf",
        "text": (
            "Candidate R14 - Principal Cloud Security Architect\n"
            "Work History:\n"
            "1) Security Architect (2020-2026): Implemented AWS IAM policies, Zero Trust networks, and NIST frameworks.\n"
            "2) Senior SecOps Engineer (2016-2020): Managed ISO 27001 audits, Splunk SIEM pipelines, and Terraform guardrails.\n"
            "Certifications:\n"
            "- Certified Information Systems Security Professional."
        ),
        "true_skills": ["AWS", "IAM", "Zero Trust", "NIST", "ISO 27001", "Splunk", "SIEM", "Terraform"],
        "objective_only": [],
    },
    {
        "id": "R15", "domain": "cybersecurity", "level": "entry-level", "format": "txt",
        "text": (
            "Candidate R15 - Vulnerability Analyst\n"
            "Career Objective: Seeking to learn CloudFormation and Kubernetes security.\n"
            "Experience:\n"
            "- Security Intern (2025): Ran Nmap scans, Wireshark captures, and Metasploit lab validations on Linux."
        ),
        "true_skills": ["Nmap", "Wireshark", "Metasploit", "Linux"],
        "objective_only": ["CloudFormation", "Kubernetes"],
    },
    {
        "id": "R16", "domain": "cybersecurity", "level": "intermediate", "format": "docx",
        "text": (
            "Candidate R16 - Security Compliance Lead\n"
            "Experience:\n"
            "- GRC Specialist (2021-2026): Conducted SOC 2 and ISO 27001 readiness reviews plus NIST risk assessments.\n"
            "Technical Skills: Python, SQL, AWS."
        ),
        "true_skills": ["SOC 2", "ISO 27001", "NIST", "Python", "SQL", "AWS"],
        "objective_only": [],
    },
    {
        "id": "R17", "domain": "cybersecurity", "level": "experienced", "format": "pdf",
        "text": (
            "Candidate R17 - Lead Threat Detection Engineer\n"
            "Work History:\n"
            "1) Lead Security Engineer (2021-2026): Authored SIEM detection rules in Splunk using Python and SQL.\n"
            "2) Incident Responder (2017-2021): Led Incident Response across AWS and Linux servers."
        ),
        "true_skills": ["SIEM", "Splunk", "Python", "SQL", "Incident Response", "AWS", "Linux"],
        "objective_only": [],
    },
    # --- DATA SCIENCE (8) ---
    {
        "id": "R18", "domain": "data_science", "level": "fresher", "format": "docx",
        "text": (
            "Candidate R18 - Data Science Graduate\n"
            "Academic Projects:\n"
            "- Churn Predictor: Trained Scikit-learn and XGBoost models in Python with Pandas and NumPy using Jupyter."
        ),
        "true_skills": ["Scikit-learn", "XGBoost", "Python", "Pandas", "NumPy", "Jupyter"],
        "objective_only": [],
    },
    {
        "id": "R19", "domain": "data_science", "level": "entry-level", "format": "txt",
        "text": (
            "Candidate R19 - Junior Data Analyst\n"
            "Experience:\n"
            "- Data Analyst (2024-2026): Built SQL dashboards in Tableau and Power BI, plus Python scripts with Pandas."
        ),
        "true_skills": ["SQL", "Tableau", "Power BI", "Python", "Pandas"],
        "objective_only": [],
    },
    {
        "id": "R20", "domain": "data_science", "level": "intermediate", "format": "pdf",
        "text": (
            "Candidate R20 - Machine Learning Engineer\n"
            "Work History:\n"
            "- ML Engineer (2022-2026): Deployed PyTorch and TensorFlow vision models in Docker and tracked runs with MLflow.\n"
            "- Data Scientist (2020-2022): Engineered PostgreSQL feature stores and Scikit-learn pipelines."
        ),
        "true_skills": ["PyTorch", "TensorFlow", "Docker", "MLflow", "PostgreSQL", "Scikit-learn"],
        "objective_only": [],
    },
    {
        "id": "R21", "domain": "data_science", "level": "experienced", "format": "docx",
        "text": (
            "Candidate R21 - Staff Analytics Engineer\n"
            "Work History:\n"
            "1) Staff Data Engineer (2021-2026): Built dbt transformations on Snowflake orchestrated by Airflow and Spark.\n"
            "2) Senior Data Engineer (2018-2021): Tuned PostgreSQL analytics and Python ETL services on AWS."
        ),
        "true_skills": ["dbt", "Snowflake", "Airflow", "Spark", "PostgreSQL", "Python", "AWS"],
        "objective_only": [],
    },
    {
        "id": "R22", "domain": "data_science", "level": "fresher", "format": "pdf",
        "text": (
            "Candidate R22 - Applied AI Graduate\n"
            "Projects:\n"
            "- NLP Classifier: Built PyTorch text classifiers using Python, NumPy, and FastAPI endpoints."
        ),
        "true_skills": ["PyTorch", "Python", "NumPy", "FastAPI"],
        "objective_only": [],
    },
    {
        "id": "R23", "domain": "data_science", "level": "intermediate", "format": "txt",
        "text": (
            "Candidate R23 - BI & Data Engineer\n"
            "Experience:\n"
            "- Data Engineer (2021-2025): Designed Snowflake warehouses, SQL transformations, dbt models, and Power BI reports.\n"
            "Technical Skills: Python, Git."
        ),
        "true_skills": ["Snowflake", "SQL", "dbt", "Power BI", "Python", "Git"],
        "objective_only": [],
    },
    {
        "id": "R24", "domain": "data_science", "level": "experienced", "format": "docx",
        "text": (
            "Candidate R24 - Lead Data Scientist\n"
            "Work History:\n"
            "1) Lead Scientist (2020-2026): Built XGBoost and PyTorch forecasting engines on Spark and Airflow.\n"
            "2) Data Scientist (2017-2020): Analyzed SQL cohorts with Pandas and Tableau."
        ),
        "true_skills": ["XGBoost", "PyTorch", "Spark", "Airflow", "SQL", "Pandas", "Tableau"],
        "objective_only": [],
    },
    {
        "id": "R25", "domain": "data_science", "level": "entry-level", "format": "pdf",
        "text": (
            "Candidate R25 - ML Intern\n"
            "Career Objective: Aspiring to work with Snowflake and dbt.\n"
            "Experience:\n"
            "- Intern (2025): Built Pandas preprocessing scripts and Scikit-learn baselines in Python."
        ),
        "true_skills": ["Pandas", "Scikit-learn", "Python"],
        "objective_only": ["Snowflake", "dbt"],
    },
    # --- CLOUD (7) ---
    {
        "id": "R26", "domain": "cloud", "level": "fresher", "format": "txt",
        "text": (
            "Candidate R26 - Cloud Computing Graduate\n"
            "Academic Projects:\n"
            "- Cloud Lab: Provisioned AWS EC2 and S3 buckets using Terraform and Linux shell scripts."
        ),
        "true_skills": ["AWS", "EC2", "S3", "Terraform", "Linux"],
        "objective_only": [],
    },
    {
        "id": "R27", "domain": "cloud", "level": "entry-level", "format": "docx",
        "text": (
            "Candidate R27 - Junior Cloud Engineer\n"
            "Experience:\n"
            "- Cloud Associate (2024-2026): Maintained Azure virtual networks, Docker images, and Python scripts."
        ),
        "true_skills": ["Azure", "Docker", "Python"],
        "objective_only": [],
    },
    {
        "id": "R28", "domain": "cloud", "level": "intermediate", "format": "pdf",
        "text": (
            "Candidate R28 - Cloud Infrastructure Engineer\n"
            "Work History:\n"
            "- Cloud Engineer (2021-2026): Automated AWS CloudFormation and Terraform stacks with Kubernetes clusters.\n"
            "Certifications: AWS Solutions Architect."
        ),
        "true_skills": ["AWS", "CloudFormation", "Terraform", "Kubernetes"],
        "objective_only": [],
    },
    {
        "id": "R29", "domain": "cloud", "level": "experienced", "format": "txt",
        "text": (
            "Candidate R29 - Multi-Cloud Architect\n"
            "Work History:\n"
            "1) Principal Cloud Architect (2021-2026): Designed GCP and AWS landing zones using Terraform and Kubernetes.\n"
            "2) Cloud Lead (2017-2021): Migrated Azure workloads, Docker containers, and PostgreSQL databases."
        ),
        "true_skills": ["GCP", "AWS", "Terraform", "Kubernetes", "Azure", "Docker", "PostgreSQL"],
        "objective_only": [],
    },
    {
        "id": "R30", "domain": "cloud", "level": "intermediate", "format": "docx",
        "text": (
            "Candidate R30 - GCP Platform Specialist\n"
            "Experience:\n"
            "- Platform Engineer (2022-2026): Managed GCP Kubernetes clusters with Helm charts and Prometheus monitoring.\n"
            "Technical Skills: Terraform, Linux, Python."
        ),
        "true_skills": ["GCP", "Kubernetes", "Helm", "Prometheus", "Terraform", "Linux", "Python"],
        "objective_only": [],
    },
    {
        "id": "R31", "domain": "cloud", "level": "entry-level", "format": "pdf",
        "text": (
            "Candidate R31 - Cloud Operations Analyst\n"
            "Experience:\n"
            "- Cloud Ops Intern (2025): Monitored AWS EC2 health on Linux and updated Terraform templates."
        ),
        "true_skills": ["AWS", "EC2", "Linux", "Terraform"],
        "objective_only": [],
    },
    {
        "id": "R32", "domain": "cloud", "level": "experienced", "format": "docx",
        "text": (
            "Candidate R32 - Senior Cloud Security & Infra Engineer\n"
            "Work History:\n"
            "1) Senior Engineer (2019-2026): Deployed AWS CloudFormation, IAM roles, Docker, and Redis.\n"
            "2) Systems Engineer (2016-2019): Administered Linux fleets and Ansible playbooks."
        ),
        "true_skills": ["AWS", "CloudFormation", "IAM", "Docker", "Redis", "Linux", "Ansible"],
        "objective_only": [],
    },
    # --- DEVOPS (6) ---
    {
        "id": "R33", "domain": "devops", "level": "fresher", "format": "txt",
        "text": (
            "Candidate R33 - DevOps Trainee\n"
            "Projects:\n"
            "- CI Pipeline: Built GitHub Actions workflows to test Python apps and build Docker images on Linux."
        ),
        "true_skills": ["GitHub Actions", "Python", "Docker", "Linux"],
        "objective_only": [],
    },
    {
        "id": "R34", "domain": "devops", "level": "entry-level", "format": "pdf",
        "text": (
            "Candidate R34 - Junior Build Engineer\n"
            "Experience:\n"
            "- DevOps Analyst (2024-2026): Maintained Jenkins CI/CD jobs, Git repositories, and Docker registries."
        ),
        "true_skills": ["Jenkins", "CI/CD", "Git", "Docker"],
        "objective_only": [],
    },
    {
        "id": "R35", "domain": "devops", "level": "intermediate", "format": "docx",
        "text": (
            "Candidate R35 - Site Reliability Engineer\n"
            "Work History:\n"
            "- SRE (2021-2026): Operated Kubernetes clusters with ArgoCD, Helm, Prometheus, and Grafana observability.\n"
            "Technical Skills: Terraform, AWS, Python."
        ),
        "true_skills": ["Kubernetes", "ArgoCD", "Helm", "Prometheus", "Grafana", "Terraform", "AWS", "Python"],
        "objective_only": [],
    },
    {
        "id": "R36", "domain": "devops", "level": "experienced", "format": "pdf",
        "text": (
            "Candidate R36 - Principal DevOps Engineer\n"
            "Work History:\n"
            "1) Principal DevOps (2020-2026): Standardized Terraform, Ansible, Kubernetes, and GitHub Actions across AWS.\n"
            "2) Senior SRE (2017-2020): Managed Jenkins, Prometheus, Grafana, and PostgreSQL failover on Linux."
        ),
        "true_skills": ["Terraform", "Ansible", "Kubernetes", "GitHub Actions", "AWS", "Jenkins", "Prometheus", "Grafana", "PostgreSQL", "Linux"],
        "objective_only": [],
    },
    {
        "id": "R37", "domain": "devops", "level": "intermediate", "format": "txt",
        "text": (
            "Candidate R37 - Release Automation Engineer\n"
            "Experience:\n"
            "- Automation Engineer (2022-2026): Built CI/CD workflows with Jenkins, GitHub Actions, Docker, and Podman."
        ),
        "true_skills": ["CI/CD", "Jenkins", "GitHub Actions", "Docker", "Podman"],
        "objective_only": [],
    },
    {
        "id": "R38", "domain": "devops", "level": "experienced", "format": "docx",
        "text": (
            "Candidate R38 - Platform Operations Lead\n"
            "Work History:\n"
            "1) Lead SRE (2019-2026): Managed ArgoCD GitOps delivery, Helm charts, Prometheus alerts, and Azure AKS.\n"
            "Technical Skills: Terraform, Linux, Git."
        ),
        "true_skills": ["ArgoCD", "Helm", "Prometheus", "Azure", "Terraform", "Linux", "Git"],
        "objective_only": [],
    },
    # --- BUSINESS (6) ---
    {
        "id": "R39", "domain": "business", "level": "fresher", "format": "pdf",
        "text": (
            "Candidate R39 - Business Analytics Graduate\n"
            "Academic Projects:\n"
            "- Revenue Forecasting: Built Financial Modeling workbooks in Excel and queried sales data with SQL."
        ),
        "true_skills": ["Financial Modeling", "Excel", "SQL"],
        "objective_only": [],
    },
    {
        "id": "R40", "domain": "business", "level": "entry-level", "format": "docx",
        "text": (
            "Candidate R40 - Junior Business Systems Analyst\n"
            "Experience:\n"
            "- Business Analyst (2024-2026): Configured Salesforce CRM workflows, gathered Agile JIRA stories, and built Power BI dashboards."
        ),
        "true_skills": ["Salesforce", "CRM", "Agile", "JIRA", "Power BI"],
        "objective_only": [],
    },
    {
        "id": "R41", "domain": "business", "level": "intermediate", "format": "txt",
        "text": (
            "Candidate R41 - Product Operations Manager\n"
            "Work History:\n"
            "- Product Ops (2021-2026): Led Scrum ceremonies in JIRA, HubSpot CRM integrations, and Tableau reporting.\n"
            "Technical Skills: SQL, Excel."
        ),
        "true_skills": ["Scrum", "JIRA", "HubSpot", "CRM", "Tableau", "SQL", "Excel"],
        "objective_only": [],
    },
    {
        "id": "R42", "domain": "business", "level": "experienced", "format": "pdf",
        "text": (
            "Candidate R42 - Senior Enterprise Business Consultant\n"
            "Work History:\n"
            "1) Senior Consultant (2019-2026): Directed SAP ERP rollouts, Salesforce CRM governance, and Stakeholder Management.\n"
            "2) Business Analyst (2015-2019): Delivered Financial Modeling in Excel and SQL audits."
        ),
        "true_skills": ["SAP", "Salesforce", "CRM", "Stakeholder Management", "Financial Modeling", "Excel", "SQL"],
        "objective_only": [],
    },
    {
        "id": "R43", "domain": "business", "level": "intermediate", "format": "docx",
        "text": (
            "Candidate R43 - Revenue Operations Specialist\n"
            "Experience:\n"
            "- RevOps Analyst (2021-2025): Administered HubSpot and Salesforce CRM metrics with Snowflake SQL."
        ),
        "true_skills": ["HubSpot", "Salesforce", "CRM", "Snowflake", "SQL"],
        "objective_only": [],
    },
    {
        "id": "R44", "domain": "business", "level": "experienced", "format": "txt",
        "text": (
            "Candidate R44 - Agile Delivery Director\n"
            "Work History:\n"
            "- Delivery Lead (2018-2026): Oversaw Agile and Scrum portfolios in JIRA alongside Stakeholder Management."
        ),
        "true_skills": ["Agile", "Scrum", "JIRA", "Stakeholder Management"],
        "objective_only": [],
    },
    # --- HEALTHCARE (6) ---
    {
        "id": "R45", "domain": "healthcare", "level": "fresher", "format": "txt",
        "text": (
            "Candidate R45 - Nursing Graduate\n"
            "Academic Clinical Rotations:\n"
            "- Assisted with Patient Care, EHR documentation, and HIPAA privacy procedures."
        ),
        "true_skills": ["Patient Care", "EHR", "HIPAA"],
        "objective_only": [],
    },
    {
        "id": "R46", "domain": "healthcare", "level": "entry-level", "format": "pdf",
        "text": (
            "Candidate R46 - Clinical Informatics Coordinator\n"
            "Experience:\n"
            "- Informatics Associate (2024-2026): Supported Epic EHR workflows, ICD-10 coding checks, and HIPAA compliance."
        ),
        "true_skills": ["Epic", "EHR", "ICD-10", "HIPAA"],
        "objective_only": [],
    },
    {
        "id": "R47", "domain": "healthcare", "level": "intermediate", "format": "docx",
        "text": (
            "Candidate R47 - Healthcare Integration Engineer\n"
            "Work History:\n"
            "- Integration Specialist (2021-2026): Built HL7 and FHIR interfaces for Epic EHR systems using Python and PostgreSQL under HIPAA."
        ),
        "true_skills": ["HL7", "FHIR", "Epic", "EHR", "Python", "PostgreSQL", "HIPAA"],
        "objective_only": [],
    },
    {
        "id": "R48", "domain": "healthcare", "level": "experienced", "format": "pdf",
        "text": (
            "Candidate R48 - Senior Clinical Operations Lead\n"
            "Work History:\n"
            "1) Emergency Lead RN (2020-2026): Directed Emergency Triage, Patient Care protocols, and Epic EHR optimization.\n"
            "2) Clinical Trials Nurse (2017-2020): Coordinated Clinical Trials audits and HIPAA governance."
        ),
        "true_skills": ["Emergency Triage", "Patient Care", "Epic", "EHR", "Clinical Trials", "HIPAA"],
        "objective_only": [],
    },
    {
        "id": "R49", "domain": "healthcare", "level": "intermediate", "format": "txt",
        "text": (
            "Candidate R49 - Healthcare Data Analyst\n"
            "Experience:\n"
            "- Health Data Analyst (2022-2026): Audited ICD-10 claims in SQL and Meditech EHR under HIPAA rules."
        ),
        "true_skills": ["ICD-10", "SQL", "Meditech", "EHR", "HIPAA"],
        "objective_only": [],
    },
    {
        "id": "R50", "domain": "healthcare", "level": "experienced", "format": "docx",
        "text": (
            "Candidate R50 - Director of Clinical Systems\n"
            "Work History:\n"
            "1) Clinical Systems Director (2019-2026): Led FHIR interoperability, HL7 messaging, Epic EHR migrations, and HIPAA risk reviews."
        ),
        "true_skills": ["FHIR", "HL7", "Epic", "EHR", "HIPAA"],
        "objective_only": [],
    },
]

# ---------------------------------------------------------------------------
# 30 Diverse Job Descriptions Across All 7 Domains
# ---------------------------------------------------------------------------
JOB_SPECS = [
    # Software (6)
    {
        "id": "J01", "domain": "software",
        "text": "Junior Python Backend Developer\nRequired: Python, Django or FastAPI, PostgreSQL.\nPreferred: Docker, Git.",
        "title": "Junior Python Backend Developer",
        "req": ["Python", "Django OR FastAPI", "PostgreSQL"],
        "pref": ["Docker", "Git"],
    },
    {
        "id": "J02", "domain": "software",
        "text": "Full Stack React Engineer\nRequired: React, TypeScript, Node.js.\nPreferred: Next.js, GraphQL.",
        "title": "Full Stack React Engineer",
        "req": ["React", "TypeScript", "Node.js"],
        "pref": ["Next.js", "GraphQL"],
    },
    {
        "id": "J03", "domain": "software",
        "text": (
            "About Horizon Tech: We provide commuter stipends and ergonomic desks.\n"
            "Role: Staff Java Platform Engineer\n"
            "Required: Java, Spring Boot, PostgreSQL, Kafka.\n"
            "Preferred: Redis, gRPC."
        ),
        "title": "Staff Java Platform Engineer",
        "req": ["Java", "Spring Boot", "PostgreSQL", "Kafka"],
        "pref": ["Redis", "gRPC"],
    },
    {
        "id": "J04", "domain": "software",
        "text": "Enterprise .NET Developer\nRequired: C#, ASP.NET, .NET, SQL.\nPreferred: Azure, Docker.",
        "title": "Enterprise .NET Developer",
        "req": ["C#", "ASP.NET", ".NET", "SQL"],
        "pref": ["Azure", "Docker"],
    },
    {
        "id": "J05", "domain": "software",
        "text": "Web UI Fresher\nRequired: HTML, CSS, Git.\nPreferred: Python, Django.",
        "title": "Web UI Fresher",
        "req": ["HTML", "CSS", "Git"],
        "pref": ["Python", "Django"],
    },
    {
        "id": "J06", "domain": "software",
        "text": "Systems Backend Engineer\nRequired: Go or Rust, Docker, Linux.\nPreferred: Kafka, PostgreSQL.",
        "title": "Systems Backend Engineer",
        "req": ["Go OR Rust", "Docker", "Linux"],
        "pref": ["Kafka", "PostgreSQL"],
    },
    # Cybersecurity (4)
    {
        "id": "J07", "domain": "cybersecurity",
        "text": "SOC Analyst\nRequired: SIEM or Splunk, Incident Response, Linux.\nPreferred: Python, Wireshark.",
        "title": "SOC Analyst",
        "req": ["SIEM OR Splunk", "Incident Response", "Linux"],
        "pref": ["Python", "Wireshark"],
    },
    {
        "id": "J08", "domain": "cybersecurity",
        "text": "Application Security Engineer\nRequired: OWASP, Penetration Testing, Burp Suite, REST APIs.\nPreferred: Python, CI/CD.",
        "title": "Application Security Engineer",
        "req": ["OWASP", "Penetration Testing", "Burp Suite", "REST APIs"],
        "pref": ["Python", "CI/CD"],
    },
    {
        "id": "J09", "domain": "cybersecurity",
        "text": "Cloud Security Architect\nRequired: AWS, IAM, Zero Trust, NIST.\nPreferred: ISO 27001, Terraform.",
        "title": "Cloud Security Architect",
        "req": ["AWS", "IAM", "Zero Trust", "NIST"],
        "pref": ["ISO 27001", "Terraform"],
    },
    {
        "id": "J10", "domain": "cybersecurity",
        "text": "Junior Network Security Analyst\nRequired: Nmap, Wireshark, Linux.\nPreferred: Metasploit, Python.",
        "title": "Junior Network Security Analyst",
        "req": ["Nmap", "Wireshark", "Linux"],
        "pref": ["Metasploit", "Python"],
    },
    # Data Science (5)
    {
        "id": "J11", "domain": "data_science",
        "text": "Junior Data Scientist\nRequired: Python, Pandas, Scikit-learn.\nPreferred: NumPy, XGBoost.",
        "title": "Junior Data Scientist",
        "req": ["Python", "Pandas", "Scikit-learn"],
        "pref": ["NumPy", "XGBoost"],
    },
    {
        "id": "J12", "domain": "data_science",
        "text": "Analytics Engineer\nRequired: SQL, dbt, Snowflake.\nPreferred: Airflow, Power BI or Tableau.",
        "title": "Analytics Engineer",
        "req": ["SQL", "dbt", "Snowflake"],
        "pref": ["Airflow", "Power BI OR Tableau"],
    },
    {
        "id": "J13", "domain": "data_science",
        "text": "Applied Machine Learning Engineer\nRequired: PyTorch or TensorFlow, Docker, Python.\nPreferred: MLflow, PostgreSQL.",
        "title": "Applied Machine Learning Engineer",
        "req": ["PyTorch OR TensorFlow", "Docker", "Python"],
        "pref": ["MLflow", "PostgreSQL"],
    },
    {
        "id": "J14", "domain": "data_science",
        "text": "Business Intelligence Analyst\nRequired: SQL, Power BI or Tableau.\nPreferred: Pandas, Python.",
        "title": "Business Intelligence Analyst",
        "req": ["SQL", "Power BI OR Tableau"],
        "pref": ["Pandas", "Python"],
    },
    {
        "id": "J15", "domain": "data_science",
        "text": "Big Data Platform Engineer\nRequired: Spark, Airflow, Python, SQL.\nPreferred: Snowflake, AWS.",
        "title": "Big Data Platform Engineer",
        "req": ["Spark", "Airflow", "Python", "SQL"],
        "pref": ["Snowflake", "AWS"],
    },
    # Cloud (4)
    {
        "id": "J16", "domain": "cloud",
        "text": "AWS Cloud Infrastructure Engineer\nRequired: AWS, Terraform, Linux.\nPreferred: CloudFormation, Kubernetes.",
        "title": "AWS Cloud Infrastructure Engineer",
        "req": ["AWS", "Terraform", "Linux"],
        "pref": ["CloudFormation", "Kubernetes"],
    },
    {
        "id": "J17", "domain": "cloud",
        "text": "Multi-Cloud Platform Architect\nRequired: AWS or Azure or GCP, Terraform, Kubernetes.\nPreferred: Docker, PostgreSQL.",
        "title": "Multi-Cloud Platform Architect",
        "req": ["AWS", "Terraform", "Kubernetes"],
        "pref": ["Docker", "PostgreSQL"],
    },
    {
        "id": "J18", "domain": "cloud",
        "text": "Junior Cloud Support Engineer\nRequired: Azure or AWS, Linux, Docker.\nPreferred: Python, Terraform.",
        "title": "Junior Cloud Support Engineer",
        "req": ["Azure OR AWS", "Linux", "Docker"],
        "pref": ["Python", "Terraform"],
    },
    {
        "id": "J19", "domain": "cloud",
        "text": "GCP Kubernetes Engineer\nRequired: GCP, Kubernetes, Helm.\nPreferred: Prometheus, Terraform.",
        "title": "GCP Kubernetes Engineer",
        "req": ["GCP", "Kubernetes", "Helm"],
        "pref": ["Prometheus", "Terraform"],
    },
    # DevOps (4)
    {
        "id": "J20", "domain": "devops",
        "text": "Build & Release Engineer\nRequired: CI/CD, Jenkins or GitHub Actions, Docker.\nPreferred: Git, Linux.",
        "title": "Build & Release Engineer",
        "req": ["CI/CD", "Jenkins OR GitHub Actions", "Docker"],
        "pref": ["Git", "Linux"],
    },
    {
        "id": "J21", "domain": "devops",
        "text": "Site Reliability Engineer\nRequired: Kubernetes, Prometheus, Grafana, Terraform.\nPreferred: ArgoCD, Helm.",
        "title": "Site Reliability Engineer",
        "req": ["Kubernetes", "Prometheus", "Grafana", "Terraform"],
        "pref": ["ArgoCD", "Helm"],
    },
    {
        "id": "J22", "domain": "devops",
        "text": "Principal DevOps Architect\nRequired: Terraform, Ansible, Kubernetes, AWS.\nPreferred: GitHub Actions, Jenkins.",
        "title": "Principal DevOps Architect",
        "req": ["Terraform", "Ansible", "Kubernetes", "AWS"],
        "pref": ["GitHub Actions", "Jenkins"],
    },
    {
        "id": "J23", "domain": "devops",
        "text": "GitOps Platform Engineer\nRequired: ArgoCD, Helm, Kubernetes.\nPreferred: Azure, Terraform.",
        "title": "GitOps Platform Engineer",
        "req": ["ArgoCD", "Helm", "Kubernetes"],
        "pref": ["Azure", "Terraform"],
    },
    # Business (3)
    {
        "id": "J24", "domain": "business",
        "text": "Business Systems Analyst\nRequired: Salesforce, CRM, SQL.\nPreferred: Agile, JIRA.",
        "title": "Business Systems Analyst",
        "req": ["Salesforce", "CRM", "SQL"],
        "pref": ["Agile", "JIRA"],
    },
    {
        "id": "J25", "domain": "business",
        "text": "Financial & Revenue Analyst\nRequired: Excel, SQL, Financial Modeling.\nPreferred: Power BI or Tableau.",
        "title": "Financial & Revenue Analyst",
        "req": ["Excel", "SQL", "Financial Modeling"],
        "pref": ["Power BI OR Tableau"],
    },
    {
        "id": "J26", "domain": "business",
        "text": "Agile Program Lead\nRequired: Agile, Scrum, JIRA, Stakeholder Management.\nPreferred: SAP, Salesforce.",
        "title": "Agile Program Lead",
        "req": ["Agile", "Scrum", "JIRA", "Stakeholder Management"],
        "pref": ["SAP", "Salesforce"],
    },
    # Healthcare (4)
    {
        "id": "J27", "domain": "healthcare",
        "text": "Clinical Informatics Analyst\nRequired: EHR, Epic, HIPAA.\nPreferred: ICD-10, SQL.",
        "title": "Clinical Informatics Analyst",
        "req": ["EHR", "Epic", "HIPAA"],
        "pref": ["ICD-10", "SQL"],
    },
    {
        "id": "J28", "domain": "healthcare",
        "text": "Healthcare Interoperability Engineer\nRequired: HL7, FHIR, EHR, HIPAA.\nPreferred: Python, PostgreSQL.",
        "title": "Healthcare Interoperability Engineer",
        "req": ["HL7", "FHIR", "EHR", "HIPAA"],
        "pref": ["Python", "PostgreSQL"],
    },
    {
        "id": "J29", "domain": "healthcare",
        "text": "Registered Nurse - Emergency Department\nRequired: Patient Care, Emergency Triage, EHR, HIPAA.\nPreferred: Clinical Trials, Epic.",
        "title": "Registered Nurse - Emergency Department",
        "req": ["Patient Care", "Emergency Triage", "EHR", "HIPAA"],
        "pref": ["Clinical Trials", "Epic"],
    },
    {
        "id": "J30", "domain": "healthcare",
        "text": "Healthcare Data Compliance Specialist\nRequired: HIPAA, ICD-10, SQL.\nPreferred: EHR, Meditech.",
        "title": "Healthcare Data Compliance Specialist",
        "req": ["HIPAA", "ICD-10", "SQL"],
        "pref": ["EHR", "Meditech"],
    },
]


def _generate_pairs(resumes: list[dict], jobs: list[dict]) -> list[tuple[str, str]]:
    """Build >= 100 diverse matching + cross-domain + mismatch resume-job pairs."""
    pairs: list[tuple[str, str]] = []
    jobs_by_domain: dict[str, list[str]] = {}
    for j in jobs:
        jobs_by_domain.setdefault(j["domain"], []).append(j["id"])
    all_job_ids = [j["id"] for j in jobs]

    for idx, r in enumerate(resumes):
        dom_jobs = jobs_by_domain[r["domain"]]
        # 2 in-domain pairs per resume (100 total!)
        j1 = dom_jobs[idx % len(dom_jobs)]
        j2 = dom_jobs[(idx + 1) % len(dom_jobs)]
        pairs.append((r["id"], j1))
        if j2 != j1:
            pairs.append((r["id"], j2))
        else:
            pairs.append((r["id"], dom_jobs[0]))
        # Plus 10 strategic cross-domain / zero-match pairs across levels
        if idx < 10:
            cross_jid = all_job_ids[(idx * 7 + 5) % len(all_job_ids)]
            if (r["id"], cross_jid) not in pairs:
                pairs.append((r["id"], cross_jid))

    # Deduplicate while preserving >= 105 pairs cleanly
    deduped = list(dict.fromkeys(pairs))
    # Ensure at least 105 unique pairs
    r_idx = 0
    while len(deduped) < 105:
        rid = resumes[r_idx % len(resumes)]["id"]
        jid = all_job_ids[(r_idx * 5 + 3) % len(all_job_ids)]
        if (rid, jid) not in deduped:
            deduped.append((rid, jid))
        r_idx += 1
    return deduped


def build() -> None:
    RESUMES_DIR.mkdir(parents=True, exist_ok=True)
    JOBS_DIR.mkdir(parents=True, exist_ok=True)

    resume_records = []
    for r in RESUME_SPECS:
        ext = r["format"]
        rel_path = f"resumes/{r['id']}.{ext}"
        full_path = DATASET_DIR / rel_path
        if ext == "txt":
            full_path.write_text(r["text"], encoding="utf-8")
        elif ext == "pdf":
            write_valid_pdf(full_path, r["text"])
            # Sanity-verify generated PDF reads cleanly
            reader = PdfReader(str(full_path))
            extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
            assert extracted.strip(), f"Empty PDF readback for {rel_path}"
        elif ext == "docx":
            write_valid_docx(full_path, r["text"])
        else:
            raise ValueError(f"Unsupported format {ext}")

        known = [s for s in r["true_skills"] if normalize_skill(s) in KNOWN_CANONICAL_NORMS]
        unseen = [s for s in r["true_skills"] if normalize_skill(s) not in KNOWN_CANONICAL_NORMS]
        resume_records.append(
            {
                "id": r["id"],
                "file": rel_path,
                "format": ext,
                "experience_level": r["level"],
                "domain": r["domain"],
                "length_bucket": _length_bucket(r["text"]),
                "raw_text": r["text"],
                "expected_candidate_skills": r["true_skills"],
                "known_canonical_skills": known,
                "unseen_skills": unseen,
                "objective_only_skills": r["objective_only"],
            }
        )

    job_records = []
    for j in JOB_SPECS:
        rel_path = f"jobs/{j['id']}.txt"
        (DATASET_DIR / rel_path).write_text(j["text"], encoding="utf-8")
        job_records.append(
            {
                "id": j["id"],
                "file": rel_path,
                "domain": j["domain"],
                "length_bucket": _length_bucket(j["text"]),
                "raw_text": j["text"],
                "expected_job_title": j["title"],
                "expected_required_skills": j["req"],
                "expected_preferred_skills": j["pref"],
            }
        )

    r_by_id = {r["id"]: r for r in resume_records}
    j_by_id = {j["id"]: j for j in job_records}
    pair_ids = _generate_pairs(resume_records, job_records)

    pair_records = []
    for p_idx, (rid, jid) in enumerate(pair_ids, start=1):
        r = r_by_id[rid]
        j = j_by_id[jid]
        truth_match = validate_skill_matching(
            j["expected_required_skills"],
            j["expected_preferred_skills"],
            r["expected_candidate_skills"],
        )
        pair_records.append(
            {
                "pair_id": f"P{p_idx:03d}",
                "resume_id": rid,
                "job_id": jid,
                "resume_format": r["format"],
                "experience_level": r["experience_level"],
                "resume_domain": r["domain"],
                "job_domain": j["domain"],
                "contains_unseen_skills": bool(r["unseen_skills"]),
                "expected_matched_required": truth_match["matched_required_skills"],
                "expected_missing_required": truth_match["missing_required_skills"],
                "expected_matched_preferred": truth_match["matched_preferred_skills"],
                "expected_missing_preferred": truth_match["missing_preferred_skills"],
            }
        )

    annotations = {
        "dataset_name": "ApplyFlow AI Stage 2.5 Independent Synthetic Validation Dataset",
        "privacy_note": "100% synthetic resumes and job descriptions containing zero PII.",
        "counts": {
            "resumes": len(resume_records),
            "jobs": len(job_records),
            "pairs": len(pair_records),
            "formats": {
                fmt: sum(1 for r in resume_records if r["format"] == fmt)
                for fmt in ("pdf", "docx", "txt")
            },
            "experience_levels": {
                lvl: sum(1 for r in resume_records if r["experience_level"] == lvl)
                for lvl in ("fresher", "entry-level", "intermediate", "experienced")
            },
            "domains": {
                dom: sum(1 for r in resume_records if r["domain"] == dom)
                for dom in sorted({r["domain"] for r in resume_records})
            },
        },
        "resumes": resume_records,
        "jobs": job_records,
        "pairs": pair_records,
    }
    (DATASET_DIR / "annotations.json").write_text(json.dumps(annotations, indent=2), encoding="utf-8")
    print("Generated Stage 2.5 dataset:", json.dumps(annotations["counts"], indent=2))


if __name__ == "__main__":
    build()
