from pydantic import BaseModel
from typing import Literal


class Requirement(BaseModel):
    kind: Literal["required", "preferred"]
    name: str
    evidence: str
    applies_to: Literal["공통", "신입", "경력"]
    keywords: list[str]


class Job(BaseModel):
    role: str
    location: str | None
    career: str
    employment_type: str | None
    experienced_min_years: int | None
    experienced_max_years: int | None
    requirements: list[Requirement]


class Posting(BaseModel):
    company: str | None
    jobs: list[Job]