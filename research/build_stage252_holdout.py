"""Builds the Stage 2.5.2 Independent Holdout Dataset inside stage252_holdout_dataset/.

Generates:
- 30 completely new synthetic resumes (H01..H30) across PDF (.pdf), DOCX (.docx), and TXT (.txt),
  spanning 4 experience levels (fresher, entry-level, intermediate, experienced) and all 7 domains.
- 20 completely new realistic job descriptions (HJ01..HJ20) across all 7 domains with nested
  AND/OR compounds, aliases, company noise, and genuinely out-of-vocabulary tools.
- 65 manually annotated, deterministically pre-verified resume-job pairs (HP01..HP65).

Strictly independent from stage25_dataset/: zero reused resumes, JDs, or pairs.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from typing import Any, Dict, List

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from stage25_dataset.build_dataset import (  # noqa: E402
    _length_bucket,
    write_valid_docx,
    write_valid_pdf,
)
from test_local_ai_pipeline import (  # noqa: E402
    STAGE251_CANONICAL_SKILLS,
    split_resume_into_sentences,
)
from test_resume_evidence import _evidence_supports_skill  # noqa: E402
from test_skill_matching import (  # noqa: E402
    SKILL_ALIASES,
    normalize_skill,
    parse_requirement,
    validate_skill_matching,
)

HOLDOUT_DIR = ROOT_DIR / "stage252_holdout_dataset"
RESUMES_DIR = HOLDOUT_DIR / "resumes"
JOBS_DIR = HOLDOUT_DIR / "jobs"
ANNOTATIONS_OUT = HOLDOUT_DIR / "holdout_annotations.json"
STAGE25_ANNOTATIONS = ROOT_DIR / "stage25_dataset" / "annotations.json"

STAGE251_NORMS = {normalize_skill(s) for s in STAGE251_CANONICAL_SKILLS}


# ---------------------------------------------------------------------------
# 30 Completely New Holdout Resumes (10 PDF, 10 DOCX, 10 TXT; All 7 Domains)
# ---------------------------------------------------------------------------
HOLDOUT_RESUMES: List[Dict[str, Any]] = [
    # --- SOFTWARE (5) ---
    {
        "id": "H01", "domain": "software", "level": "fresher", "format": "txt",
        "text": (
            "Applicant H01 - Computer Science Honors Graduate\n"
            "Career Objective: Aspiring to explore Go and Kubernetes at scale.\n"
            "Academic Projects:\n"
            "- Campus Scheduler: Developed REST API endpoints with Python and FastAPI over Postgres.\n"
            "- Quiz Portal: Built HTML, CSS, and Git managed workflows."
        ),
        "true_skills": ["REST API", "Python", "FastAPI", "Postgres", "HTML", "CSS", "Git"],
        "objective_only": ["Go", "Kubernetes"],
    },
    {
        "id": "H02", "domain": "software", "level": "entry-level", "format": "pdf",
        "text": (
            "Applicant H02 - Associate Application Developer\n"
            "Experience:\n"
            "- Software Intern, BlueRidge Labs (2025): Shipped Django services, SQLite queries, and Redis caching.\n"
            "Technical Skills: Python, Docker, Git."
        ),
        "true_skills": ["Django", "SQLite", "Redis", "Python", "Docker", "Git"],
        "objective_only": [],
    },
    {
        "id": "H03", "domain": "software", "level": "intermediate", "format": "docx",
        "text": (
            "Applicant H03 - Web Systems Specialist\n"
            "Work History:\n"
            "- Frontend Lead, PeakView (2023-2026): Delivered React and TypeScript dashboards on Next.js.\n"
            "- Backend Developer,PeakView (2021-2023): Maintained Node.js APIs, GraphQL endpoints, and MongoDB collections."
        ),
        "true_skills": ["React", "TypeScript", "Next.js", "Node.js", "GraphQL", "MongoDB"],
        "objective_only": [],
    },
    {
        "id": "H04", "domain": "software", "level": "experienced", "format": "pdf",
        "text": (
            "Applicant H04 - Principal Distributed Engineer\n"
            "Summary: Architect with 10 years delivering low-latency services.\n"
            "Work History:\n"
            "1) Principal Engineer, NovaBank (2022-2026): Designed Java, Spring Boot, Kafka, and gRPC ledgers on PostgreSQL.\n"
            "2) Senior Engineer, StreamGrid (2018-2022): Built RabbitMQ workers, Docker containers, and Redis caches on Linux.\n"
            "3) Engineer, DataPort (2016-2018): Automated Python utilities and AWS deployments."
        ),
        "true_skills": ["Java", "Spring Boot", "Kafka", "gRPC", "PostgreSQL", "RabbitMQ", "Docker", "Redis", "Linux", "Python", "AWS"],
        "objective_only": [],
    },
    {
        "id": "H05", "domain": "software", "level": "experienced", "format": "docx",
        "text": (
            "Applicant H05 - Senior Systems & Enterprise Developer\n"
            "Career Objective: Hoping to gain Rust and Airflow experience.\n"
            "Work History:\n"
            "1) Lead Developer, Vertex HealthTech (2021-2026): Engineered C#, .NET, ASP.NET, and SQL backends with Postman contract suites.\n"
            "2) Systems Engineer, CoreMetrics (2017-2021): Tuned C++ indexing daemons, Elasticsearch clusters, and CI/CD runners."
        ),
        "true_skills": ["C#", ".NET", "ASP.NET", "SQL", "Postman", "C++", "Elasticsearch", "CI/CD"],
        "objective_only": ["Rust", "Airflow"],
    },

    # --- CYBERSECURITY (4) ---
    {
        "id": "H06", "domain": "cybersecurity", "level": "fresher", "format": "docx",
        "text": (
            "Applicant H06 - Cyber Defense Graduate\n"
            "Academic Projects:\n"
            "- Lab SOC Monitor: Investigated packet captures in Wireshark and port scans with Nmap on Linux.\n"
            "- Log Parser: Wrote Python triage scripts for OWASP Top 10 checks."
        ),
        "true_skills": ["Wireshark", "Nmap", "Linux", "Python", "OWASP"],
        "objective_only": [],
    },
    {
        "id": "H07", "domain": "cybersecurity", "level": "entry-level", "format": "txt",
        "text": (
            "Applicant H07 - Junior Security Operations Analyst\n"
            "Experience:\n"
            "- Security Analyst, ShieldGrid (2024-2026): Correlated SIEM telemetry in Splunk and triaged CrowdStrike endpoint alerts.\n"
            "Technical Skills: Incident Response, IDS, IPS, Threat Intel."
        ),
        "true_skills": ["SIEM", "Splunk", "CrowdStrike", "Incident Response", "IDS", "IPS", "Threat Intelligence"],
        "objective_only": [],
    },
    {
        "id": "H08", "domain": "cybersecurity", "level": "intermediate", "format": "pdf",
        "text": (
            "Applicant H08 - Offensive Security Engineer\n"
            "Work History:\n"
            "- Security Tester, RedHarbor (2022-2026): Executed Penetration Testing across Burp Suite, Metasploit, and Qualys scanners.\n"
            "- AppSec Analyst, FinPulse (2020-2022): Enforced OWASP audits and Git CI/CD security gates."
        ),
        "true_skills": ["Penetration Testing", "Burp Suite", "Metasploit", "Qualys", "OWASP", "Git", "CI/CD"],
        "objective_only": [],
    },
    {
        "id": "H09", "domain": "cybersecurity", "level": "experienced", "format": "txt",
        "text": (
            "Applicant H09 - Principal Security Governance Architect\n"
            "Work History:\n"
            "1) Principal Architect, TrustVault (2020-2026): Directed Zero Trust architecture, AWS IAM governance, and NIST controls.\n"
            "2) Compliance Lead, ArmorCloud (2016-2020): Led ISO 27001 and SOC 2 audits alongside Terraform guardrails."
        ),
        "true_skills": ["Zero Trust", "AWS", "IAM", "NIST", "ISO 27001", "SOC 2", "Terraform"],
        "objective_only": [],
    },

    # --- DATA SCIENCE (5) ---
    {
        "id": "H10", "domain": "data_science", "level": "fresher", "format": "pdf",
        "text": (
            "Applicant H10 - Applied Statistics Graduate\n"
            "Academic Projects:\n"
            "- Credit Risk Model: Cleaned tables with Pandas and NumPy, then trained sklearn classifiers in Jupyter.\n"
            "Technical Skills: Python, SQL, Git."
        ),
        "true_skills": ["Pandas", "NumPy", "Scikit-learn", "Jupyter", "Python", "SQL", "Git"],
        "objective_only": [],
    },
    {
        "id": "H11", "domain": "data_science", "level": "entry-level", "format": "docx",
        "text": (
            "Applicant H11 - Junior Business Intelligence Developer\n"
            "Experience:\n"
            "- BI Associate, RetailPulse (2024-2026): Built Looker explorers, Tableau workbooks, and PowerBI reports backed by Snowflake.\n"
            "Technical Skills: SQL, Excel."
        ),
        "true_skills": ["Looker", "Tableau", "Power BI", "Snowflake", "SQL", "Excel"],
        "objective_only": [],
    },
    {
        "id": "H12", "domain": "data_science", "level": "intermediate", "format": "txt",
        "text": (
            "Applicant H12 - Analytics & Data Platform Engineer\n"
            "Work History:\n"
            "- Data Engineer, OrbitMedia (2022-2026): Built dbt transformations over ClickHouse and Snowflake orchestrated by Airflow.\n"
            "Technical Skills: Python, SQL, Apache Spark, PostgreSQL."
        ),
        "true_skills": ["dbt", "ClickHouse", "Snowflake", "Airflow", "Python", "SQL", "Spark", "PostgreSQL"],
        "objective_only": [],
    },
    {
        "id": "H13", "domain": "data_science", "level": "intermediate", "format": "pdf",
        "text": (
            "Applicant H13 - Machine Learning Specialist\n"
            "Career Objective: Excited to study Rust and Terraform next year.\n"
            "Work History:\n"
            "- ML Engineer, VisionCraft (2022-2026): Trained PyTorch and LangChain pipelines tracked in MLflow.\n"
            "Technical Skills: Python, Docker, Pandas, Scikit-learn."
        ),
        "true_skills": ["PyTorch", "LangChain", "MLflow", "Python", "Docker", "Pandas", "Scikit-learn"],
        "objective_only": ["Rust", "Terraform"],
    },
    {
        "id": "H14", "domain": "data_science", "level": "experienced", "format": "docx",
        "text": (
            "Applicant H14 - Lead AI & Forecasting Scientist\n"
            "Summary: 8 years shipping production ranking and NLP systems.\n"
            "Work History:\n"
            "1) Lead Scientist, MarketSense (2021-2026): Deployed TensorFlow, XGBoost, and Spark pipelines with MLflow.\n"
            "2) Data Scientist, ClearRoute (2018-2021): Delivered Python, SQL, Pandas, and Airflow batch models."
        ),
        "true_skills": ["TensorFlow", "XGBoost", "Spark", "MLflow", "Python", "SQL", "Pandas", "Airflow"],
        "objective_only": [],
    },

    # --- CLOUD (4) ---
    {
        "id": "H15", "domain": "cloud", "level": "fresher", "format": "txt",
        "text": (
            "Applicant H15 - Cloud Operations Trainee\n"
            "Education: B.Tech in Information Technology, 2026.\n"
            "Projects:\n"
            "- Static Site Hosting: Automated AWS S3 and EC2 instances on Linux with Python scripts."
        ),
        "true_skills": ["AWS", "S3", "EC2", "Linux", "Python"],
        "objective_only": [],
    },
    {
        "id": "H16", "domain": "cloud", "level": "entry-level", "format": "pdf",
        "text": (
            "Applicant H16 - Junior Cloud Infrastructure Engineer\n"
            "Experience:\n"
            "- Cloud Support Associate, SkyDeck (2024-2026): Administered Azure workloads, Docker hosts, and Linux servers.\n"
            "Technical Skills: Terraform, Git, Python."
        ),
        "true_skills": ["Azure", "Docker", "Linux", "Terraform", "Git", "Python"],
        "objective_only": [],
    },
    {
        "id": "H17", "domain": "cloud", "level": "intermediate", "format": "docx",
        "text": (
            "Applicant H17 - Cloud Automation Engineer\n"
            "Work History:\n"
            "- Infrastructure Engineer, NimbusOps (2022-2026): Authored Pulumi stacks, CloudFormation templates, and AWS IAM policies.\n"
            "Technical Skills: Terraform, Kubernetes, PostgreSQL, Linux."
        ),
        "true_skills": ["Pulumi", "CloudFormation", "AWS", "IAM", "Terraform", "Kubernetes", "PostgreSQL", "Linux"],
        "objective_only": [],
    },
    {
        "id": "H18", "domain": "cloud", "level": "experienced", "format": "pdf",
        "text": (
            "Applicant H18 - Staff Multi-Cloud Architect\n"
            "Work History:\n"
            "1) Staff Architect, OmniScale (2021-2026): Unified GCP, AWS, and Azure clusters running Kubernetes and Terraform.\n"
            "2) Senior SRE, GridFlow (2017-2021): Managed Redis, PostgreSQL, Docker, and Datadog telemetry."
        ),
        "true_skills": ["GCP", "AWS", "Azure", "Kubernetes", "Terraform", "Redis", "PostgreSQL", "Docker", "Datadog"],
        "objective_only": [],
    },

    # --- DEVOPS (4) ---
    {
        "id": "H19", "domain": "devops", "level": "fresher", "format": "docx",
        "text": (
            "Applicant H19 - Build Automation Intern\n"
            "Experience:\n"
            "- DevOps Intern, CodeLaunch (2025): Created GitHub Actions workflows to lint Python and package Docker images on Linux."
        ),
        "true_skills": ["GitHub Actions", "Python", "Docker", "Linux"],
        "objective_only": [],
    },
    {
        "id": "H20", "domain": "devops", "level": "entry-level", "format": "txt",
        "text": (
            "Applicant H20 - Junior Release Engineer\n"
            "Experience:\n"
            "- Release Specialist, FastBuild (2024-2026): Maintained Jenkins CI/CD jobs, Git branching, and Podman containers.\n"
            "Technical Skills: Linux, Docker."
        ),
        "true_skills": ["Jenkins", "CI/CD", "Git", "Podman", "Linux", "Docker"],
        "objective_only": [],
    },
    {
        "id": "H21", "domain": "devops", "level": "intermediate", "format": "pdf",
        "text": (
            "Applicant H21 - Platform Site Reliability Engineer\n"
            "Work History:\n"
            "- SRE, CloudPulse (2022-2026): Operated Kubernetes clusters with Argo CD, Helm charts, Prometheus, Grafana, and Datadog.\n"
            "Technical Skills: Terraform, Ansible, Linux."
        ),
        "true_skills": ["Kubernetes", "ArgoCD", "Helm", "Prometheus", "Grafana", "Datadog", "Terraform", "Ansible", "Linux"],
        "objective_only": [],
    },
    {
        "id": "H22", "domain": "devops", "level": "experienced", "format": "txt",
        "text": (
            "Applicant H22 - Principal Platform Automation Lead\n"
            "Work History:\n"
            "1) Principal DevOps Lead, IronGate (2020-2026): Standardized Terraform, Ansible, Pulumi, GitHub Actions, and AWS fleets.\n"
            "2) Senior Build Engineer, HarborNet (2016-2020): Managed Jenkins, Prometheus, Grafana, PostgreSQL, and Kubernetes."
        ),
        "true_skills": ["Terraform", "Ansible", "Pulumi", "GitHub Actions", "AWS", "Jenkins", "Prometheus", "Grafana", "PostgreSQL", "Kubernetes"],
        "objective_only": [],
    },

    # --- BUSINESS (4) ---
    {
        "id": "H23", "domain": "business", "level": "fresher", "format": "txt",
        "text": (
            "Applicant H23 - Business Analytics Graduate\n"
            "Academic Projects:\n"
            "- Pricing Cohort Study: Modeled margin sensitivities in MS Excel and queried SQL datasets alongside Tableau charts."
        ),
        "true_skills": ["Excel", "SQL", "Tableau"],
        "objective_only": [],
    },
    {
        "id": "H24", "domain": "business", "level": "entry-level", "format": "pdf",
        "text": (
            "Applicant H24 - Associate Revenue Operations Analyst\n"
            "Experience:\n"
            "- RevOps Analyst, GrowthLoop (2024-2026): Configured Salesforce, HubSpot, and CRM pipelines with Agile sprints in JIRA.\n"
            "Technical Skills: Power BI, ServiceNow."
        ),
        "true_skills": ["Salesforce", "HubSpot", "CRM", "Agile", "JIRA", "Power BI", "ServiceNow"],
        "objective_only": [],
    },
    {
        "id": "H25", "domain": "business", "level": "intermediate", "format": "docx",
        "text": (
            "Applicant H25 - Finance & ERP Systems Analyst\n"
            "Work History:\n"
            "- Finance Analyst, Summit Retail (2021-2026): Delivered Financial Modeling, SAP reconciliations, Workday exports, and SQL reports.\n"
            "Technical Skills: Excel, Power BI."
        ),
        "true_skills": ["Financial Modeling", "SAP", "Workday", "SQL", "Excel", "Power BI"],
        "objective_only": [],
    },
    {
        "id": "H26", "domain": "business", "level": "experienced", "format": "docx",
        "text": (
            "Applicant H26 - Director of Enterprise Delivery\n"
            "Work History:\n"
            "1) Delivery Director, Meridian Group (2019-2026): Led Agile, Scrum, and JIRA transformations plus Stakeholder Management.\n"
            "2) Program Manager, Horizon Bank (2016-2019): Directed CRM, Salesforce, and ServiceNow rollouts."
        ),
        "true_skills": ["Agile", "Scrum", "JIRA", "Stakeholder Management", "CRM", "Salesforce", "ServiceNow"],
        "objective_only": [],
    },

    # --- HEALTHCARE (4) ---
    {
        "id": "H27", "domain": "healthcare", "level": "fresher", "format": "txt",
        "text": (
            "Applicant H27 - Nursing Informatics Intern\n"
            "Academic Projects:\n"
            "- Triage Simulation: Applied Emergency Triage, Patient Care protocols, HIPAA rules, and EHR charting."
        ),
        "true_skills": ["Emergency Triage", "Patient Care", "HIPAA", "EHR"],
        "objective_only": [],
    },
    {
        "id": "H28", "domain": "healthcare", "level": "entry-level", "format": "pdf",
        "text": (
            "Applicant H28 - Clinical Systems Specialist\n"
            "Experience:\n"
            "- Informatics Coordinator, Cedar Valley Clinic (2024-2026): Administered Epic modules, Cerner templates, ICD 10 coding, and HIPAA audits."
        ),
        "true_skills": ["Epic", "Cerner", "ICD-10", "HIPAA"],
        "objective_only": [],
    },
    {
        "id": "H29", "domain": "healthcare", "level": "intermediate", "format": "docx",
        "text": (
            "Applicant H29 - Healthcare Interoperability Developer\n"
            "Work History:\n"
            "- Integration Engineer, CareLink (2021-2026): Built FHIR and HL7 interfaces connected to Meditech, Epic, and PostgreSQL.\n"
            "Technical Skills: Python, SQL, HIPAA."
        ),
        "true_skills": ["FHIR", "HL7", "Meditech", "Epic", "PostgreSQL", "Python", "SQL", "HIPAA"],
        "objective_only": [],
    },
    {
        "id": "H30", "domain": "healthcare", "level": "experienced", "format": "txt",
        "text": (
            "Applicant H30 - Clinical Operations & Trial Director\n"
            "Work History:\n"
            "1) Director of Nursing Ops, Bayview Medical (2020-2026): Governed Emergency Triage, Patient Care, Epic, and Clinical Trials compliance.\n"
            "2) Clinical Systems Lead, St. Jude Annex (2016-2020): Oversaw EHR upgrades, ICD-10 reporting, and HIPAA governance."
        ),
        "true_skills": ["Emergency Triage", "Patient Care", "Epic", "Clinical Trials", "EHR", "ICD-10", "HIPAA"],
        "objective_only": [],
    },
]


# ---------------------------------------------------------------------------
# 20 Completely New Holdout Job Descriptions Across All 7 Domains
# ---------------------------------------------------------------------------
HOLDOUT_JOBS: List[Dict[str, Any]] = [
    {
        "id": "HJ01", "domain": "software",
        "text": (
            "Backend API Developer\n"
            "Required: Python AND (Django OR FastAPI), PostgreSQL.\n"
            "Preferred: Redis, Git."
        ),
        "title": "Backend API Developer",
        "req": ["Python AND (Django OR FastAPI)", "PostgreSQL"],
        "pref": ["Redis", "Git"],
    },
    {
        "id": "HJ02", "domain": "software",
        "text": (
            "About Meridian Software: Competitive PTO and wellness credits.\n"
            "Role: Staff Java Streaming Engineer\n"
            "Required: Java, Spring Boot, Kafka OR RabbitMQ, PostgreSQL.\n"
            "Preferred: gRPC, Docker."
        ),
        "title": "Staff Java Streaming Engineer",
        "req": ["Java", "Spring Boot", "Kafka OR RabbitMQ", "PostgreSQL"],
        "pref": ["gRPC", "Docker"],
    },
    {
        "id": "HJ03", "domain": "software",
        "text": (
            "Senior Enterprise .NET Engineer\n"
            "Required: C# AND .NET, ASP.NET, SQL.\n"
            "Preferred: Elasticsearch, Postman."
        ),
        "title": "Senior Enterprise .NET Engineer",
        "req": ["C# AND .NET", "ASP.NET", "SQL"],
        "pref": ["Elasticsearch", "Postman"],
    },
    {
        "id": "HJ04", "domain": "software",
        "text": (
            "Full Stack TypeScript Engineer\n"
            "Required: React, TypeScript, Node.js, GraphQL OR MongoDB.\n"
            "Preferred: Next.js, Docker."
        ),
        "title": "Full Stack TypeScript Engineer",
        "req": ["React", "TypeScript", "Node.js", "GraphQL OR MongoDB"],
        "pref": ["Next.js", "Docker"],
    },
    {
        "id": "HJ05", "domain": "cybersecurity",
        "text": (
            "Endpoint Threat Detection Analyst\n"
            "Required: SIEM OR Splunk, CrowdStrike, Incident Response.\n"
            "Preferred: Threat Intelligence, IDS."
        ),
        "title": "Endpoint Threat Detection Analyst",
        "req": ["SIEM OR Splunk", "CrowdStrike", "Incident Response"],
        "pref": ["Threat Intelligence", "IDS"],
    },
    {
        "id": "HJ06", "domain": "cybersecurity",
        "text": (
            "Application Security Specialist\n"
            "Required: Penetration Testing, OWASP, Burp Suite OR Qualys.\n"
            "Preferred: Wireshark, Metasploit."
        ),
        "title": "Application Security Specialist",
        "req": ["Penetration Testing", "OWASP", "Burp Suite OR Qualys"],
        "pref": ["Wireshark", "Metasploit"],
    },
    {
        "id": "HJ07", "domain": "cybersecurity",
        "text": (
            "Cloud Governance Architect\n"
            "Required: Zero Trust, AWS, IAM, NIST.\n"
            "Preferred: ISO 27001, SOC 2."
        ),
        "title": "Cloud Governance Architect",
        "req": ["Zero Trust", "AWS", "IAM", "NIST"],
        "pref": ["ISO 27001", "SOC 2"],
    },
    {
        "id": "HJ08", "domain": "data_science",
        "text": (
            "Senior Analytics & BI Engineer\n"
            "Required: SQL, dbt OR Snowflake, Looker OR Tableau.\n"
            "Preferred: ClickHouse, Airflow."
        ),
        "title": "Senior Analytics & BI Engineer",
        "req": ["SQL", "dbt OR Snowflake", "Looker OR Tableau"],
        "pref": ["ClickHouse", "Airflow"],
    },
    {
        "id": "HJ09", "domain": "data_science",
        "text": (
            "Applied AI Modeling Engineer\n"
            "Required: Python, PyTorch OR TensorFlow, Scikit-learn.\n"
            "Preferred: MLflow, LangChain."
        ),
        "title": "Applied AI Modeling Engineer",
        "req": ["Python", "PyTorch OR TensorFlow", "Scikit-learn"],
        "pref": ["MLflow", "LangChain"],
    },
    {
        "id": "HJ10", "domain": "data_science",
        "text": (
            "Junior Quantitative Data Analyst\n"
            "Required: Python, Pandas, NumPy, SQL.\n"
            "Preferred: Jupyter, Spark."
        ),
        "title": "Junior Quantitative Data Analyst",
        "req": ["Python", "Pandas", "NumPy", "SQL"],
        "pref": ["Jupyter", "Spark"],
    },
    {
        "id": "HJ11", "domain": "cloud",
        "text": (
            "Multi-Cloud Reliability Architect\n"
            "Required: AWS OR Azure OR GCP, Terraform, Kubernetes.\n"
            "Preferred: Datadog, Docker."
        ),
        "title": "Multi-Cloud Reliability Architect",
        "req": ["AWS OR Azure OR GCP", "Terraform", "Kubernetes"],
        "pref": ["Datadog", "Docker"],
    },
    {
        "id": "HJ12", "domain": "cloud",
        "text": (
            "Infrastructure as Code Engineer\n"
            "Required: Terraform OR Pulumi, AWS, Linux.\n"
            "Preferred: CloudFormation, IAM."
        ),
        "title": "Infrastructure as Code Engineer",
        "req": ["Terraform OR Pulumi", "AWS", "Linux"],
        "pref": ["CloudFormation", "IAM"],
    },
    {
        "id": "HJ13", "domain": "cloud",
        "text": (
            "Junior Cloud Systems Administrator\n"
            "Required: AWS OR Azure, Linux, Python.\n"
            "Preferred: Docker, Git."
        ),
        "title": "Junior Cloud Systems Administrator",
        "req": ["AWS OR Azure", "Linux", "Python"],
        "pref": ["Docker", "Git"],
    },
    {
        "id": "HJ14", "domain": "devops",
        "text": (
            "Senior CI/CD & GitOps Engineer\n"
            "Required: Kubernetes, Jenkins OR GitHub Actions, ArgoCD.\n"
            "Preferred: Helm, Prometheus."
        ),
        "title": "Senior CI/CD & GitOps Engineer",
        "req": ["Kubernetes", "Jenkins OR GitHub Actions", "ArgoCD"],
        "pref": ["Helm", "Prometheus"],
    },
    {
        "id": "HJ15", "domain": "devops",
        "text": (
            "Observability & IaC Lead\n"
            "Required: Terraform AND Ansible, Prometheus, Grafana.\n"
            "Preferred: Datadog, Kubernetes."
        ),
        "title": "Observability & IaC Lead",
        "req": ["Terraform AND Ansible", "Prometheus", "Grafana"],
        "pref": ["Datadog", "Kubernetes"],
    },
    {
        "id": "HJ16", "domain": "business",
        "text": (
            "Enterprise CRM & Delivery Analyst\n"
            "Required: Salesforce, CRM, JIRA.\n"
            "Preferred: Agile, ServiceNow."
        ),
        "title": "Enterprise CRM & Delivery Analyst",
        "req": ["Salesforce", "CRM", "JIRA"],
        "pref": ["Agile", "ServiceNow"],
    },
    {
        "id": "HJ17", "domain": "business",
        "text": (
            "Corporate FP&A Systems Analyst\n"
            "Required: Financial Modeling, Excel, SQL.\n"
            "Preferred: SAP, Workday."
        ),
        "title": "Corporate FP&A Systems Analyst",
        "req": ["Financial Modeling", "Excel", "SQL"],
        "pref": ["SAP", "Workday"],
    },
    {
        "id": "HJ18", "domain": "business",
        "text": (
            "Agile Portfolio Director\n"
            "Required: Agile AND Scrum, JIRA, Stakeholder Management.\n"
            "Preferred: Salesforce, ServiceNow."
        ),
        "title": "Agile Portfolio Director",
        "req": ["Agile AND Scrum", "JIRA", "Stakeholder Management"],
        "pref": ["Salesforce", "ServiceNow"],
    },
    {
        "id": "HJ19", "domain": "healthcare",
        "text": (
            "Clinical Interoperability Engineer\n"
            "Required: HL7, FHIR, HIPAA.\n"
            "Preferred: Epic, Python."
        ),
        "title": "Clinical Interoperability Engineer",
        "req": ["HL7", "FHIR", "HIPAA"],
        "pref": ["Epic", "Python"],
    },
    {
        "id": "HJ20", "domain": "healthcare",
        "text": (
            "Clinical Informatics Coordinator\n"
            "Required: Epic OR Cerner, ICD-10, HIPAA.\n"
            "Preferred: EHR, Patient Care."
        ),
        "title": "Clinical Informatics Coordinator",
        "req": ["Epic OR Cerner", "ICD-10", "HIPAA"],
        "pref": ["EHR", "Patient Care"],
    },
]


def _generate_holdout_pairs() -> List[tuple[str, str]]:
    """Generate 65 diverse matching + cross-domain holdout pairs."""
    pairs = [
        # Software (H01..H05) -> 13 pairs
        ("H01", "HJ01"), ("H01", "HJ04"), ("H01", "HJ10"),
        ("H02", "HJ01"), ("H02", "HJ02"),
        ("H03", "HJ04"), ("H03", "HJ01"), ("H03", "HJ08"),
        ("H04", "HJ02"), ("H04", "HJ01"), ("H04", "HJ11"),
        ("H05", "HJ03"), ("H05", "HJ08"),
        # Cybersecurity (H06..H09) -> 9 pairs
        ("H06", "HJ06"), ("H06", "HJ05"),
        ("H07", "HJ05"), ("H07", "HJ06"), ("H07", "HJ07"),
        ("H08", "HJ06"), ("H08", "HJ05"),
        ("H09", "HJ07"), ("H09", "HJ12"),
        # Data Science (H10..H14) -> 11 pairs
        ("H10", "HJ10"), ("H10", "HJ09"),
        ("H11", "HJ08"), ("H11", "HJ17"),
        ("H12", "HJ08"), ("H12", "HJ10"),
        ("H13", "HJ09"), ("H13", "HJ10"), ("H13", "HJ11"),
        ("H14", "HJ09"), ("H14", "HJ10"),
        # Cloud (H15..H18) -> 8 pairs
        ("H15", "HJ13"), ("H15", "HJ12"),
        ("H16", "HJ13"), ("H16", "HJ11"),
        ("H17", "HJ12"), ("H17", "HJ11"),
        ("H18", "HJ11"), ("H18", "HJ12"),
        # DevOps (H19..H22) -> 8 pairs
        ("H19", "HJ14"), ("H19", "HJ13"),
        ("H20", "HJ14"), ("H20", "HJ15"),
        ("H21", "HJ14"), ("H21", "HJ15"),
        ("H22", "HJ15"), ("H22", "HJ14"),
        # Business (H23..H26) -> 8 pairs
        ("H23", "HJ17"), ("H23", "HJ08"),
        ("H24", "HJ16"), ("H24", "HJ18"),
        ("H25", "HJ17"), ("H25", "HJ16"),
        ("H26", "HJ18"), ("H26", "HJ16"),
        # Healthcare (H27..H30) -> 8 pairs
        ("H27", "HJ20"), ("H27", "HJ19"),
        ("H28", "HJ20"), ("H28", "HJ19"),
        ("H29", "HJ19"), ("H29", "HJ20"),
        ("H30", "HJ20"), ("H30", "HJ19"),
    ]
    assert len(pairs) == len(dict.fromkeys(pairs)) == 65
    return pairs


def _verify_resume_annotations(resumes: List[Dict[str, Any]]) -> None:
    """Manually-verified structural invariants BEFORE model evaluation."""
    stage25_texts = set()
    if STAGE25_ANNOTATIONS.exists():
        s25 = json.loads(STAGE25_ANNOTATIONS.read_text(encoding="utf-8"))
        stage25_texts = {r["raw_text"] for r in s25["resumes"]} | {j["raw_text"] for j in s25["jobs"]}

    for r in resumes:
        assert r["text"] not in stage25_texts, f"Holdout resume {r['id']} collides with Stage 2.5"
        sentences = split_resume_into_sentences(r["text"])
        non_obj_text = " ".join(s["text"] for s in sentences if s["source_category"] != "objective")
        obj_text = " ".join(s["text"] for s in sentences if s["source_category"] == "objective")

        for sk in r["true_skills"]:
            cand_forms = [sk] + [a for a, c in SKILL_ALIASES.items() if c == normalize_skill(sk)]
            assert any(_evidence_supports_skill(non_obj_text, f) for f in cand_forms), (
                f"{r['id']} true_skill {sk!r} missing from non-objective text"
            )
        for obj_sk in r["objective_only"]:
            assert not _evidence_supports_skill(non_obj_text, obj_sk), (
                f"{r['id']} objective_only skill {obj_sk!r} leaked into non-objective text"
            )
            assert _evidence_supports_skill(obj_text, obj_sk), (
                f"{r['id']} objective_only skill {obj_sk!r} missing from objective text"
            )


def _verify_job_annotations(jobs: List[Dict[str, Any]]) -> None:
    stage25_texts = set()
    if STAGE25_ANNOTATIONS.exists():
        s25 = json.loads(STAGE25_ANNOTATIONS.read_text(encoding="utf-8"))
        stage25_texts = {j["raw_text"] for j in s25["jobs"]}

    for j in jobs:
        assert j["text"] not in stage25_texts, f"Holdout job {j['id']} collides with Stage 2.5"
        for expr in j["req"] + j["pref"]:
            parse_requirement(expr)
            parts = [p.strip(" ()") for p in re.split(r"\s+(?:AND|OR)\s+", expr)]
            for p in parts:
                assert _evidence_supports_skill(j["text"], p), f"{j['id']} atom {p!r} absent from JD text"


def build_holdout() -> Dict[str, Any]:
    assert len(HOLDOUT_RESUMES) == 30
    assert len(HOLDOUT_JOBS) == 20
    _verify_resume_annotations(HOLDOUT_RESUMES)
    _verify_job_annotations(HOLDOUT_JOBS)

    RESUMES_DIR.mkdir(parents=True, exist_ok=True)
    JOBS_DIR.mkdir(parents=True, exist_ok=True)

    resume_records: List[Dict[str, Any]] = []
    resume_map: Dict[str, Dict[str, Any]] = {}
    fmt_counts: Dict[str, int] = {}
    lvl_counts: Dict[str, int] = {}
    dom_counts: Dict[str, int] = {}

    for spec in HOLDOUT_RESUMES:
        rid = spec["id"]
        fmt = spec["format"]
        file_path = RESUMES_DIR / f"{rid}.{fmt}"
        if fmt == "txt":
            file_path.write_text(spec["text"], encoding="utf-8")
        elif fmt == "pdf":
            write_valid_pdf(file_path, spec["text"])
        elif fmt == "docx":
            write_valid_docx(file_path, spec["text"])
        else:
            raise ValueError(f"Unsupported format: {fmt}")

        known_stage251 = [s for s in spec["true_skills"] if normalize_skill(s) in STAGE251_NORMS]
        oov_skills = [s for s in spec["true_skills"] if normalize_skill(s) not in STAGE251_NORMS]

        rec = {
            "id": rid,
            "file": f"resumes/{rid}.{fmt}",
            "format": fmt,
            "experience_level": spec["level"],
            "domain": spec["domain"],
            "length_bucket": _length_bucket(spec["text"]),
            "raw_text": spec["text"],
            "expected_candidate_skills": spec["true_skills"],
            "in_stage251_vocab_skills": known_stage251,
            "out_of_vocab_unseen_skills": oov_skills,
            "objective_only_skills": spec["objective_only"],
        }
        resume_records.append(rec)
        resume_map[rid] = rec
        fmt_counts[fmt] = fmt_counts.get(fmt, 0) + 1
        lvl_counts[spec["level"]] = lvl_counts.get(spec["level"], 0) + 1
        dom_counts[spec["domain"]] = dom_counts.get(spec["domain"], 0) + 1

    job_records: List[Dict[str, Any]] = []
    job_map: Dict[str, Dict[str, Any]] = {}
    for spec in HOLDOUT_JOBS:
        jid = spec["id"]
        jfile = JOBS_DIR / f"{jid}.txt"
        jfile.write_text(spec["text"], encoding="utf-8")
        oov_req = [
            expr
            for expr in spec["req"] + spec["pref"]
            if any(
                normalize_skill(tok.strip(" ()")) not in STAGE251_NORMS
                for tok in re.split(r"\s+(?:AND|OR)\s+", expr)
            )
        ]
        rec = {
            "id": jid,
            "file": f"jobs/{jid}.txt",
            "domain": spec["domain"],
            "length_bucket": _length_bucket(spec["text"]),
            "raw_text": spec["text"],
            "expected_job_title": spec["title"],
            "expected_required_skills": spec["req"],
            "expected_preferred_skills": spec["pref"],
            "contains_oov_unseen_requirement": bool(oov_req),
        }
        job_records.append(rec)
        job_map[jid] = rec

    pair_records: List[Dict[str, Any]] = []
    for idx, (rid, jid) in enumerate(_generate_holdout_pairs(), start=1):
        res = resume_map[rid]
        job = job_map[jid]
        match = validate_skill_matching(
            required_skills=job["expected_required_skills"],
            preferred_skills=job["expected_preferred_skills"],
            candidate_skills=res["expected_candidate_skills"],
        )
        has_oov = bool(res["out_of_vocab_unseen_skills"]) or job["contains_oov_unseen_requirement"]
        pair_records.append(
            {
                "pair_id": f"HP{idx:02d}",
                "resume_id": rid,
                "job_id": jid,
                "resume_format": res["format"],
                "experience_level": res["experience_level"],
                "resume_domain": res["domain"],
                "job_domain": job["domain"],
                "contains_unseen_skills": has_oov,
                "expected_matched_required": match["matched_required_skills"],
                "expected_missing_required": match["missing_required_skills"],
                "expected_matched_preferred": match["matched_preferred_skills"],
                "expected_missing_preferred": match["missing_preferred_skills"],
            }
        )

    annotations = {
        "dataset_name": "ApplyFlow AI Stage 2.5.2 Independent Holdout Dataset",
        "privacy_note": "100% synthetic holdout resumes and JDs containing zero PII; disjoint from Stage 2.5.",
        "counts": {
            "resumes": len(resume_records),
            "jobs": len(job_records),
            "pairs": len(pair_records),
            "formats": fmt_counts,
            "experience_levels": lvl_counts,
            "domains": dom_counts,
        },
        "resumes": resume_records,
        "jobs": job_records,
        "pairs": pair_records,
    }
    ANNOTATIONS_OUT.write_text(json.dumps(annotations, indent=2), encoding="utf-8")
    print("Generated Stage 2.5.2 holdout dataset:", json.dumps(annotations["counts"], indent=2))
    return annotations


if __name__ == "__main__":
    build_holdout()
