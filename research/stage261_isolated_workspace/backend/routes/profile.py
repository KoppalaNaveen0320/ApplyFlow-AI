"""Career profile routes with full CRUD and completeness tracking."""
from typing import Type
from fastapi import APIRouter, Depends, HTTPException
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


def compute_profile_completeness(profile: Profile) -> int:
    score = 0
    if (profile.headline or profile.target_role) and (profile.phone or profile.address):
        score += 15
    elif profile.headline or profile.target_role or profile.phone or profile.address:
        score += 8
    if profile.summary and profile.summary.strip():
        score += 15
    if profile.experiences:
        score += 20
    if profile.educations:
        score += 15
    if len(profile.skills) >= 3:
        score += 15
    elif len(profile.skills) >= 1:
        score += 8
    if profile.projects or profile.certifications:
        score += 10
    if profile.links or profile.languages:
        score += 5
    if profile.work_authorization or profile.target_locations:
        score += 5
    return min(100, score)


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
        return ProfileOut(id=0, user_id=user.id)
    return _save_completeness(db, profile)


@router.post("/", response_model=ProfileOut, status_code=201)
@router.post("", response_model=ProfileOut, status_code=201, include_in_schema=False)
def create_profile(data: ProfileCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if db.query(Profile).filter(Profile.user_id == user.id).first():
        raise HTTPException(status_code=409, detail="Profile already exists")

    profile_dict = data.model_dump(exclude_unset=True)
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

    return _save_completeness(db, profile)


@router.patch("/", response_model=ProfileOut)
@router.patch("", response_model=ProfileOut, include_in_schema=False)
def update_profile(data: ProfileUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    profile = _get_or_create_profile(db, user.id)
    profile_dict = data.model_dump(exclude_unset=True)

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
    return _save_completeness(db, profile)


def _add_child(model_class: Type, payload: dict, db: Session, user: User) -> Profile:
    profile = _get_or_create_profile(db, user.id)
    child = model_class(profile_id=profile.id, **payload)
    db.add(child)
    db.commit()
    return _save_completeness(db, profile)


def _update_child(model_class: Type, item_id: int, label: str, payload: dict, db: Session, user: User) -> Profile:
    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    item = db.query(model_class).filter(model_class.id == item_id, model_class.profile_id == profile.id).first()
    if not item:
        raise HTTPException(status_code=404, detail=f"{label} not found")
    for k, v in payload.items():
        if hasattr(item, k):
            setattr(item, k, v)
    db.commit()
    return _save_completeness(db, profile)


def _delete_child(model_class: Type, item_id: int, label: str, db: Session, user: User) -> Profile:
    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    item = db.query(model_class).filter(model_class.id == item_id, model_class.profile_id == profile.id).first()
    if not item:
        raise HTTPException(status_code=404, detail=f"{label} not found")
    db.delete(item)
    db.commit()
    return _save_completeness(db, profile)


@router.post("/educations/", response_model=ProfileOut)
def add_education(data: EducationBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _add_child(Education, data.model_dump(exclude_unset=True), db, user)


@router.patch("/educations/{edu_id}", response_model=ProfileOut)
def update_education(edu_id: int, data: EducationBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _update_child(Education, edu_id, "Education", data.model_dump(exclude_unset=True), db, user)


@router.delete("/educations/{edu_id}", response_model=ProfileOut)
def delete_education(edu_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _delete_child(Education, edu_id, "Education", db, user)


@router.post("/experiences/", response_model=ProfileOut)
def add_experience(data: ExperienceBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _add_child(Experience, data.model_dump(exclude_unset=True), db, user)


@router.patch("/experiences/{exp_id}", response_model=ProfileOut)
def update_experience(exp_id: int, data: ExperienceBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _update_child(Experience, exp_id, "Experience", data.model_dump(exclude_unset=True), db, user)


@router.delete("/experiences/{exp_id}", response_model=ProfileOut)
def delete_experience(exp_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _delete_child(Experience, exp_id, "Experience", db, user)


@router.post("/skills/", response_model=ProfileOut)
def add_skill(data: SkillBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    profile = _get_or_create_profile(db, user.id)
    name_clean = (data.name or "").strip()
    if name_clean:
        existing = (
            db.query(Skill)
            .filter(Skill.profile_id == profile.id, Skill.name.ilike(name_clean))
            .first()
        )
        if existing:
            raise HTTPException(status_code=409, detail=f"Skill '{name_clean}' already exists in your profile")
    return _add_child(Skill, data.model_dump(exclude_unset=True), db, user)


@router.patch("/skills/{skill_id}", response_model=ProfileOut)
def update_skill(skill_id: int, data: SkillBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _update_child(Skill, skill_id, "Skill", data.model_dump(exclude_unset=True), db, user)


@router.delete("/skills/{skill_id}", response_model=ProfileOut)
def delete_skill(skill_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _delete_child(Skill, skill_id, "Skill", db, user)


@router.post("/projects/", response_model=ProfileOut)
def add_project(data: ProjectBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _add_child(Project, data.model_dump(exclude_unset=True), db, user)


@router.patch("/projects/{project_id}", response_model=ProfileOut)
def update_project(project_id: int, data: ProjectBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _update_child(Project, project_id, "Project", data.model_dump(exclude_unset=True), db, user)


@router.delete("/projects/{project_id}", response_model=ProfileOut)
def delete_project(project_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _delete_child(Project, project_id, "Project", db, user)


@router.post("/certifications/", response_model=ProfileOut)
def add_certification(data: CertificationBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _add_child(Certification, data.model_dump(exclude_unset=True), db, user)


@router.patch("/certifications/{cert_id}", response_model=ProfileOut)
def update_certification(cert_id: int, data: CertificationBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _update_child(Certification, cert_id, "Certification", data.model_dump(exclude_unset=True), db, user)


@router.delete("/certifications/{cert_id}", response_model=ProfileOut)
def delete_certification(cert_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _delete_child(Certification, cert_id, "Certification", db, user)


@router.post("/languages/", response_model=ProfileOut)
def add_language(data: LanguageBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _add_child(Language, data.model_dump(exclude_unset=True), db, user)


@router.patch("/languages/{lang_id}", response_model=ProfileOut)
def update_language(lang_id: int, data: LanguageBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _update_child(Language, lang_id, "Language", data.model_dump(exclude_unset=True), db, user)


@router.delete("/languages/{lang_id}", response_model=ProfileOut)
def delete_language(lang_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _delete_child(Language, lang_id, "Language", db, user)


@router.post("/links/", response_model=ProfileOut)
def add_link(data: LinkBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _add_child(Link, data.model_dump(exclude_unset=True), db, user)


@router.patch("/links/{link_id}", response_model=ProfileOut)
def update_link(link_id: int, data: LinkBase, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _update_child(Link, link_id, "Link", data.model_dump(exclude_unset=True), db, user)


@router.delete("/links/{link_id}", response_model=ProfileOut)
def delete_link(link_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _delete_child(Link, link_id, "Link", db, user)