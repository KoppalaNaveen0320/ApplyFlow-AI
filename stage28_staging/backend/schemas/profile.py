from typing import List, Optional
from datetime import datetime, timezone
import re
from pydantic import BaseModel, model_validator

YM_REGEX = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class EducationBase(BaseModel):
    institution: Optional[str] = None
    degree: Optional[str] = None
    field_of_study: Optional[str] = None
    start_year: Optional[int] = None
    end_year: Optional[int] = None
    gpa: Optional[str] = None


class EducationOut(EducationBase):
    id: int
    model_config = {"from_attributes": True}


class ExperienceBase(BaseModel):
    company: Optional[str] = None
    title: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    current: Optional[bool] = False
    description: Optional[str] = None

    @model_validator(mode="after")
    def validate_experience_dates(self):
        now_ym = datetime.now(timezone.utc).strftime("%Y-%m")
        start = (self.start_date or "").strip() or None
        end = (self.end_date or "").strip() or None

        if end and end.lower() == "present":
            self.current = True
            end = None

        if start:
            if not YM_REGEX.match(start):
                raise ValueError("Start date must be in YYYY-MM format")
            if start > now_ym:
                raise ValueError("Start date cannot be in the future")

        if self.current:
            self.end_date = None
        else:
            if end:
                if not YM_REGEX.match(end):
                    raise ValueError("End date must be in YYYY-MM format")
                if start and end < start:
                    raise ValueError("End date cannot be earlier than start date")
            if "end_date" in self.model_fields_set:
                self.end_date = end

        if "start_date" in self.model_fields_set:
            self.start_date = start
        return self


class ExperienceOut(ExperienceBase):
    id: int
    model_config = {"from_attributes": True}


class SkillBase(BaseModel):
    name: Optional[str] = None
    category: Optional[str] = None
    level: Optional[int] = 1


class SkillOut(SkillBase):
    id: int
    model_config = {"from_attributes": True}


class ProjectBase(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    technologies: Optional[str] = None
    url: Optional[str] = None


class ProjectOut(ProjectBase):
    id: int
    model_config = {"from_attributes": True}


class CertificationBase(BaseModel):
    name: Optional[str] = None
    issuer: Optional[str] = None
    date: Optional[str] = None


class CertificationOut(CertificationBase):
    id: int
    model_config = {"from_attributes": True}


class LanguageBase(BaseModel):
    name: Optional[str] = None
    proficiency: Optional[str] = None


class LanguageOut(LanguageBase):
    id: int
    model_config = {"from_attributes": True}


class LinkBase(BaseModel):
    platform: Optional[str] = None
    url: Optional[str] = None


class LinkOut(LinkBase):
    id: int
    model_config = {"from_attributes": True}


class ProfileBase(BaseModel):
    headline: Optional[str] = None
    summary: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    target_role: Optional[str] = None
    work_style: Optional[str] = None
    target_locations: Optional[str] = None
    experience_level: Optional[str] = None
    work_authorization: Optional[str] = None
    notice_period: Optional[str] = None
    onboarding_completed: Optional[bool] = False
    educations: Optional[List[EducationBase]] = None
    experiences: Optional[List[ExperienceBase]] = None
    skills: Optional[List[SkillBase]] = None
    projects: Optional[List[ProjectBase]] = None
    certifications: Optional[List[CertificationBase]] = None
    languages: Optional[List[LanguageBase]] = None
    links: Optional[List[LinkBase]] = None


class CompletenessSectionOut(BaseModel):
    key: str
    section_id: str
    index: str
    label: str
    earned: int
    weight: int
    remaining: int
    status: str
    missing: List[str] = []


class ProfileOut(BaseModel):
    id: int
    user_id: int
    headline: Optional[str] = None
    summary: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    target_role: Optional[str] = None
    work_style: Optional[str] = None
    target_locations: Optional[str] = None
    experience_level: Optional[str] = None
    work_authorization: Optional[str] = None
    notice_period: Optional[str] = None
    onboarding_completed: bool = False
    completeness: int = 0
    completeness_breakdown: List[CompletenessSectionOut] = []
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    educations: List[EducationOut] = []
    experiences: List[ExperienceOut] = []
    skills: List[SkillOut] = []
    projects: List[ProjectOut] = []
    certifications: List[CertificationOut] = []
    languages: List[LanguageOut] = []
    links: List[LinkOut] = []

    model_config = {"from_attributes": True}


class ProfileCreate(ProfileBase):
    pass


class ProfileUpdate(ProfileBase):
    pass
