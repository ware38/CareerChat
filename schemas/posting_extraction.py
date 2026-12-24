from pydantic import BaseModel, ConfigDict
from typing import Literal


class ExtractionModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Requirement(ExtractionModel):
    kind: Literal["required", "preferred"]
    name: str
    evidence: str
    applies_to: Literal["공통", "신입", "경력"]
    keywords: list[str]


class Job(ExtractionModel):
    role: str
    location: str | None
    career: Literal["신입", "경력", "신입·경력", "무관"] | None
    employment_type: Literal["정규직", "계약직", "인턴", "채용연계형 인턴", "기타"] | None
    experienced_min_years: int | None
    experienced_max_years: int | None
    requirements: list[Requirement]


class Posting(ExtractionModel):
    company: str | None
    jobs: list[Job]
