"""Career profile routes with full CRUD and completeness tracking."""
from typing import Type
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from models.database import get_db
from models.user import User
from models.profile import (
    Profile,
    Education,
    Experience,
    Skill,
    Project,
    Certification,
    Language,
    Link,
)
from schemas.profile import (
    ProfileOut,
    ProfileCreate,
    ProfileUpdate,
    CompletenessSectionOut,
    EducationBase,
    ExperienceBase,
    SkillBase,
    ProjectBase,
    CertificationBase,
    LanguageBase,
    LinkBase,
)
from security.dependencies import get_current_user

router = APIRouter()

CHILD_MODEL_MAP = {
    "educations": Education,
    "experiences": Experience,
    "skills": Skill,
    "projects": Project,
    "certifications": Certification,
    "languages": Language,
    "links": Link,
}


def _has_text(val) -> bool:
    return bool((val or "").strip())


def _section_entry(
    key: str,
    section_id: str,
    index: str,
    label: str,
    earned: int,
    weight: int,
    missing: list[str],
) -> dict:
    earned_clamped = max(0, min(weight, int(earned)))
    remaining = weight - earned_clamped
    if remaining == 0:
        status = "complete"
    elif earned_clamped > 0:
        status = "partial"
    else:
        status = "missing"
    return {
        "key": key,
        "section_id": section_id,
        "index": index,
        "label": label,
        "earned": earned_clamped,
        "weight": weight,
        "remaining": remaining,
        "status": status,
        "missing": missing,
    }


def compute_profile_completeness_breakdown(profile: Profile | None) -> list[dict]:
    """Compute exact per-section profile completeness summing to 100%."""
    headline = getattr(profile, "headline", None) if profile else None
    target_role = getattr(profile, "target_role", None) if profile else None
    phone = getattr(profile, "phone", None) if profile else None
    address = getattr(profile, "address", None) if profile else None
    work_auth = getattr(profile, "work_authorization", None) if profile else None
    target_locs = getattr(profile, "target_locations", None) if profile else None
    summary = getattr(profile, "summary", None) if profile else None
    experiences = list(getattr(profile, "experiences", None) or []) if profile else []
    educations = list(getattr(profile, "educations", None) or []) if profile else []
    skills_raw = list(getattr(profile, "skills", None) or []) if profile else []
    projects = list(getattr(profile, "projects", None) or []) if profile else []
    certs = list(getattr(profile, "certifications", None) or []) if profile else []
    languages = list(getattr(profile, "languages", None) or []) if profile else []
    links = list(getattr(profile, "links", None) or []) if profile else []

    # 01 Personal information — 20%
    p_earned = 0
    p_missing: list[str] = []
    for label_txt, val, pts in (
        ("Headline", headline, 4),
        ("Target role", target_role, 4),
        ("Phone", phone, 4),
        ("Address", address, 4),
        ("Work authorization", work_auth, 2),
        ("Target locations", target_locs, 2),
    ):
        if _has_text(val):
            p_earned += pts
        else:
            p_missing.append(f"{label_txt} (+{pts}%)")

    # 02 Professional summary — 15%
    sum_text = (summary or "").strip()
    if len(sum_text) >= 50:
        s_earned, s_missing = 15, []
    elif sum_text:
        s_earned, s_missing = 8, ["Expand summary to 50+ characters (+7%)"]
    else:
        s_earned, s_missing = 0, ["Professional summary (+15%)"]

    # 03 Work experience — 20%
    exp_valid = [e for e in experiences if _has_text(e.title) or _has_text(e.company)]
    e_earned = 0
    e_missing: list[str] = []
    if exp_valid:
        e_earned += 12
        if any(_has_text(e.start_date) for e in exp_valid):
            e_earned += 4
        else:
            e_missing.append("Start date (+4%)")
        if any(_has_text(e.description) for e in exp_valid):
            e_earned += 4
        else:
            e_missing.append("Role description (+4%)")
    else:
        e_missing.append("At least 1 role or internship (+20%)")

    # 04 Education — 15%
    edu_valid = [e for e in educations if _has_text(e.institution) or _has_text(e.degree)]
    ed_earned = 0
    ed_missing: list[str] = []
    if edu_valid:
        ed_earned += 9
        if any(_has_text(e.field_of_study) for e in edu_valid):
            ed_earned += 2
        else:
            ed_missing.append("Field of study (+2%)")
        if any(e.start_year or e.end_year for e in edu_valid):
            ed_earned += 2
        else:
            ed_missing.append("Graduation year (+2%)")
        if any(_has_text(e.gpa) for e in edu_valid):
            ed_earned += 2
        else:
            ed_missing.append("GPA / score (+2%)")
    else:
        ed_missing.append("At least 1 education entry (+15%)")

    # 05 Skills — 15% (5% per unique skill, capped at 15%)
    unique_skills = {(sk.name or "").strip().casefold() for sk in skills_raw} - {""}
    sk_count = len(unique_skills)
    sk_earned = min(3, sk_count) * 5
    sk_need = max(0, 3 - sk_count)
    sk_missing = [f"Add {sk_need} more skill{'s' if sk_need != 1 else ''} (+{sk_need * 5}%)"] if sk_need else []

    # 06 Projects — 5%
    proj_valid = [p for p in projects if _has_text(p.name)]
    pr_earned = 0
    pr_missing: list[str] = []
    if proj_valid:
        pr_earned += 3
        if any(_has_text(p.technologies) or _has_text(p.description) for p in proj_valid):
            pr_earned += 2
        else:
            pr_missing.append("Technologies or description (+2%)")
    else:
        pr_missing.append("At least 1 project (+5%)")

    # 07 Certifications — 5%
    cert_valid = [c for c in certs if _has_text(c.name)]
    c_earned = 0
    c_missing: list[str] = []
    if cert_valid:
        c_earned += 3
        if any(_has_text(c.issuer) or _has_text(c.date) for c in cert_valid):
            c_earned += 2
        else:
            c_missing.append("Issuer or date (+2%)")
    else:
        c_missing.append("At least 1 certification (+5%)")

    # 08 Languages & links — 5% (Language 2%, Social link 3%)
    lang_ok = any(_has_text(l.name) for l in languages)
    link_ok = any(_has_text(l.url) for l in links)
    ll_earned = (2 if lang_ok else 0) + (3 if link_ok else 0)
    ll_missing: list[str] = []
    if not lang_ok:
        ll_missing.append("Language (+2%)")
    if not link_ok:
        ll_missing.append("Social link (+3%)")

    return [
        _section_entry("personal", "profile-sec-1", "01", "Personal information", p_earned, 20, p_missing),
        _section_entry("summary", "profile-sec-2", "02", "Professional summary", s_earned, 15, s_missing),
        _section_entry("experiences", "profile-sec-3", "03", "Work experience", e_earned, 20, e_missing),
        _section_entry("educations", "profile-sec-4", "04", "Education", ed_earned, 15, ed_missing),
        _section_entry("skills", "profile-sec-5", "05", "Skills", sk_earned, 15, sk_missing),
        _section_entry("projects", "profile-sec-6", "06", "Projects", pr_earned, 5, pr_missing),
        _section_entry("certifications", "profile-sec-7", "07", "Certifications", c_earned, 5, c_missing),
        _section_entry("languages_links", "profile-sec-8", "08", "Languages & links", ll_earned, 5, ll_missing),
    ]


def compute_profile_completeness(profile: Profile) -> int:
    return min(100, sum(sec["earned"] for sec in compute_profile_completeness_breakdown(profile)))


def _serialize_profile(profile: Profile) -> ProfileOut:
    breakdown = compute_profile_completeness_breakdown(profile)
    out = ProfileOut.model_validate(profile)
    out.completeness = min(100, sum(sec["earned"] for sec in breakdown))
    out.completeness_breakdown = [CompletenessSectionOut(**sec) for sec in breakdown]
    return out


def _get_or_create_profile(db: Session, user_id: int) -> Profile:
    profile = db.query(Profile).filter(Profile.user_id == user_id).first()
    if not profile:
        try:
            profile = Profile(user_id=user_id, completeness=0, onboarding_completed=False)
            db.add(profile)
            db.commit()
            db.refresh(profile)
        except IntegrityError:
            db.rollback()
            profile = db.query(Profile).filter(Profile.user_id == user_id).first()
    return profile


def _save_completeness(db: Session, profile: Profile) -> Profile:
    db.refresh(profile)
    new_score = compute_profile_completeness(profile)
    if profile.completeness != new_score:
        profile.completeness = new_score
        db.commit()
        db.refresh(profile)
    return profile


@router.get("/", response_model=ProfileOut)
@router.get("", response_model=ProfileOut, include_in_schema=False)
def get_profile(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    if not profile:
        return ProfileOut(
            id=0,
            user_id=user.id,
            completeness_breakdown=[CompletenessSectionOut(**sec) for sec in compute_profile_completeness_breakdown(None)],
        )
    return _serialize_profile(_save_completeness(db, profile))


@router.post("/", response_model=ProfileOut, status_code=201)
@router.post("", response_model=ProfileOut, status_code=201, include_in_schema=False)
def create_profile(data: ProfileCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if db.query(Profile).filter(Profile.user_id == user.id).first():
        raise HTTPException(status_code=409, detail="Profile already exists")

    profile_dict = _profile_payload(data)
    nested_data = {k: v for k, v in profile_dict.items() if k in CHILD_MODEL_MAP and v is not None}
    basic_fields = {k: v for k, v in profile_dict.items() if k not in CHILD_MODEL_MAP}

    try:
        profile = Profile(user_id=user.id, **basic_fields)
        db.add(profile)
        db.flush()

        for field, items in nested_data.items():
            model_class = CHILD_MODEL_MAP[field]
            for item in items:
                db.add(model_class(profile_id=profile.id, **item))

        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Profile already exists")

    return _serialize_profile(_save_completeness(db, profile))


@router.patch("/", response_model=ProfileOut)
@router.patch("", response_model=ProfileOut, include_in_schema=False)
def update_profile(data: ProfileUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    profile_dict = _profile_payload(data)
    profile = _get_or_create_profile(db, user.id)

    for field, value in profile_dict.items():
        if field in CHILD_MODEL_MAP:
            if value is not None:
                model_class = CHILD_MODEL_MAP[field]
                db.query(model_class).filter(model_class.profile_id == profile.id).delete()
                for item in value:
                    db.add(model_class(profile_id=profile.id, **item))
        elif hasattr(profile, field):
            setattr(profile, field, value)

    db.commit()
    return _serialize_profile(_save_completeness(db, profile))


def _add_child(model_class: Type, payload: dict, db: Session, user: User) -> ProfileOut:
    profile = _get_or_create_profile(db, user.id)
    child = model_class(profile_id=profile.id, **payload)
    db.add(child)
    db.commit()
    return _serialize_profile(_save_completeness(db, profile))


def _update_child(model_class: Type, item_id: int, label: str, payload: dict, db: Session, user: User) -> ProfileOut:
    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    item = db.query(model_class).filter(model_class.id == item_id, model_class.profile_id == profile.id).first()
    if not item:
        raise HTTPException(status_code=404, detail=f"{label} not found")
    if model_class is Education:
        _validate_years({"start_year": item.start_year, "end_year": item.end_year, **payload})
    if model_class is Experience:
        current = payload.get("current", item.current)
        if current:
            payload["end_date"] = None
        start = payload.get("start_date", item.start_date)
        end = payload.get("end_date", item.end_date)
        if start and end and end < start:
            raise HTTPException(status_code=422, detail="End date cannot be earlier than start date")
    for k, v in payload.items():
        if hasattr(item, k):
            setattr(item, k, v)
    db.commit()
    return _serialize_profile(_save_completeness(db, profile))


def _delete_child(model_class: Type, item_id: int, label: str, db: Session, user: User) -> ProfileOut:
    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    item = db.query(model_class).filter(model_class.id == item_id, model_class.profile_id == profile.id).first()
    if not item:
        raise HTTPException(status_code=404, detail=f"{label} not found")
    db.delete(item)
    db.commit()
    return _serialize_profile(_save_completeness(db, profile))


def _validate_years(values):
    start, end = values.get("start_year"), values.get("end_year")
    if any(year is not None and not 1000 <= year <= 9999 for year in (start, end)):
        raise HTTPException(status_code=422, detail="Enter a four-digit education year")
    if start and end and end < start:
        raise HTTPException(status_code=422, detail="End year cannot be earlier than start year")


@router.post("/educations/", response_model=ProfileOut)
@router.post("/educations", response_model=ProfileOut, include_in_schema=False)
def add_education(data: EducationBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    _validate_years(data.model_dump())
    return _add_child(Education, data.model_dump(exclude_unset=True), db, user)


@router.patch("/educations/{edu_id}", response_model=ProfileOut)
def update_education(edu_id: int, data: EducationBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _update_child(Education, edu_id, "Education", data.model_dump(exclude_unset=True), db, user)


@router.delete("/educations/{edu_id}", response_model=ProfileOut)
def delete_education(edu_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _delete_child(Education, edu_id, "Education", db, user)


@router.post("/experiences/", response_model=ProfileOut)
@router.post("/experiences", response_model=ProfileOut, include_in_schema=False)
def add_experience(data: ExperienceBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _add_child(Experience, data.model_dump(exclude_unset=True), db, user)


@router.patch("/experiences/{exp_id}", response_model=ProfileOut)
def update_experience(exp_id: int, data: ExperienceBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _update_child(Experience, exp_id, "Experience", data.model_dump(exclude_unset=True), db, user)


@router.delete("/experiences/{exp_id}", response_model=ProfileOut)
def delete_experience(exp_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _delete_child(Experience, exp_id, "Experience", db, user)


@router.post("/skills/", response_model=ProfileOut)
@router.post("/skills", response_model=ProfileOut, include_in_schema=False)
def add_skill(data: SkillBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    profile = _get_or_create_profile(db, user.id)
    payload = _skill_payload(db, profile.id, data)
    return _add_child(Skill, payload, db, user)


def _profile_payload(data):
    payload = data.model_dump(exclude_unset=True)
    for education in payload.get("educations") or []:
        _validate_years(education)
    if data.skills is not None:
        skills = [_validate_skill(skill) for skill in data.skills]
        if len({skill["name"].casefold() for skill in skills}) != len(skills):
            raise HTTPException(status_code=409, detail="Remove duplicate skills before saving")
        payload["skills"] = skills
    return payload


def _validate_skill(data: SkillBase, skill_id=None):
    payload = data.model_dump(exclude_unset=True)
    if "level" in payload and payload["level"] not in range(1, 6):
        raise HTTPException(status_code=422, detail="Choose a skill level from 1 to 5")
    if skill_id is None or "name" in payload:
        name = (data.name or "").strip()
        if not name or len(name) > 100:
            raise HTTPException(status_code=422, detail="Enter a skill name of 1 to 100 characters")
        payload["name"] = name
    if len(data.category or "") > 50:
        raise HTTPException(status_code=422, detail="Skill category must be at most 50 characters")
    return payload


def _skill_payload(db: Session, profile_id: int, data: SkillBase, skill_id=None):
    payload = _validate_skill(data, skill_id)
    if "name" in payload:
        name = payload["name"]
        existing = db.query(Skill.id).filter(
            Skill.profile_id == profile_id, func.lower(func.trim(Skill.name)) == func.lower(name)
        )
        if skill_id is not None:
            existing = existing.filter(Skill.id != skill_id)
        if existing.first():
            raise HTTPException(status_code=409, detail="This skill is already in your profile")
    return payload


@router.patch("/skills/{skill_id}", response_model=ProfileOut)
def update_skill(skill_id: int, data: SkillBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    profile_id = db.query(Profile.id).filter(Profile.user_id == user.id).scalar()
    payload = _skill_payload(db, profile_id, data, skill_id)
    return _update_child(Skill, skill_id, "Skill", payload, db, user)


@router.delete("/skills/{skill_id}", response_model=ProfileOut)
def delete_skill(skill_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _delete_child(Skill, skill_id, "Skill", db, user)


@router.post("/projects/", response_model=ProfileOut)
@router.post("/projects", response_model=ProfileOut, include_in_schema=False)
def add_project(data: ProjectBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _add_child(Project, data.model_dump(exclude_unset=True), db, user)


@router.patch("/projects/{project_id}", response_model=ProfileOut)
def update_project(project_id: int, data: ProjectBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _update_child(Project, project_id, "Project", data.model_dump(exclude_unset=True), db, user)


@router.delete("/projects/{project_id}", response_model=ProfileOut)
def delete_project(project_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _delete_child(Project, project_id, "Project", db, user)


@router.post("/certifications/", response_model=ProfileOut)
@router.post("/certifications", response_model=ProfileOut, include_in_schema=False)
def add_certification(data: CertificationBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _add_child(Certification, data.model_dump(exclude_unset=True), db, user)


@router.patch("/certifications/{cert_id}", response_model=ProfileOut)
def update_certification(cert_id: int, data: CertificationBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _update_child(Certification, cert_id, "Certification", data.model_dump(exclude_unset=True), db, user)


@router.delete("/certifications/{cert_id}", response_model=ProfileOut)
def delete_certification(cert_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _delete_child(Certification, cert_id, "Certification", db, user)


@router.post("/languages/", response_model=ProfileOut)
@router.post("/languages", response_model=ProfileOut, include_in_schema=False)
def add_language(data: LanguageBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _add_child(Language, data.model_dump(exclude_unset=True), db, user)


@router.patch("/languages/{lang_id}", response_model=ProfileOut)
def update_language(lang_id: int, data: LanguageBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _update_child(Language, lang_id, "Language", data.model_dump(exclude_unset=True), db, user)


@router.delete("/languages/{lang_id}", response_model=ProfileOut)
def delete_language(lang_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _delete_child(Language, lang_id, "Language", db, user)


@router.post("/links/", response_model=ProfileOut)
@router.post("/links", response_model=ProfileOut, include_in_schema=False)
def add_link(data: LinkBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _add_child(Link, data.model_dump(exclude_unset=True), db, user)


@router.patch("/links/{link_id}", response_model=ProfileOut)
def update_link(link_id: int, data: LinkBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _update_child(Link, link_id, "Link", data.model_dump(exclude_unset=True), db, user)


@router.delete("/links/{link_id}", response_model=ProfileOut)
def delete_link(link_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _delete_child(Link, link_id, "Link", db, user)