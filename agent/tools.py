"""LLM이 요청할 수 있는 함수와 인자. 기존 프로필과 직무 ID는 화면에서 받는다."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Filters(Arguments):
    role: str | None = Field(default=None, description="사용자가 쓴 직무명을 그대로 복사. 직무명 뒤에 '가', '직', '개발자' 등을 덧붙이지 않는다")
    location: str | None = None
    career: Literal["신입", "경력"] | None = None
    employment_type: str | None = None
    company_size: str | None = Field(default=None, description="기업 규모·유형. 공공기관, 공기업도 이 필드에 넣는다")
    sector: str | None = Field(default=None, description="산업 분야. 예: 금융, 유통")

    @model_validator(mode="after")
    def normalize_company_size(self):
        # DB에서 한 분류로 집계하는 두 표현을 같은 필터로 변환한다.
        aliases = ("공공기관", "공기업", "공공기관·공기업", "국내 공공기관·공기업")
        if self.sector in aliases:
            if self.company_size and self.company_size not in aliases:
                raise ValueError("공공기관과 기업 규모 필터를 동시에 지정할 수 없습니다.")
            self.company_size, self.sector = self.sector, None
        if self.company_size in aliases:
            self.company_size = "국내 공공기관·공기업"
        return self


class ProfileUpdate(Arguments):
    """이번 발화에서 본인이 밝힌 정보만 기록한다."""
    career: Literal["신입", "경력"] | None = None
    experience_years: float | None = Field(default=None, ge=0, le=100)
    major: str | None = None
    skills: list[str] | None = None
    certificates: list[str] | None = None
    projects: list[str] | None = Field(default=None, description=(
        "본인이 말한 프로젝트·인턴 업무, 실습 결과물, 수강·부트캠프·참여 경험을 근거 문장으로 기록. "
        "인턴은 관련 기술·실제 결과물·경험 없음을 명시한 대로 보존한다. 보유 기술만 보고 경험을 만들지 않는다."
    ))
    required_filters: Filters | None = Field(default=None, description="반드시 지켜야 한다고 밝힌 근무 조건")
    preferences: Filters | None = Field(default=None, description="희망 직무나 선호 조건. 필수가 아닌 조건")


class Search(Arguments):
    query: str = Field(default="", description="업무·기술 검색어. 지정하지 않았으면 생략")
    filters: Filters | None = None
    top_k: int = Field(default=5, ge=1, le=20)
    use_profile: bool = Field(default=False, description="내 조건에 맞춘 추천 또는 막연한 구직 의사이면 true")
    profile_update: ProfileUpdate | None = Field(default=None, description="이번에 본인이 새로 말한 스펙과 희망 조건")


class Statistics(Arguments):
    skill: str = Field(min_length=1, description="집계할 기술 또는 자격증 한 가지")
    filters: Filters | None = None


# 각 도구의 설명과 실제 Python 검증에 같은 스키마를 사용한다.
TOOLS = {
    "save_profile": ("사용자가 스펙이나 희망 조건을 알려 주거나 수정할 때 저장한다. 추천도 원하면 search_jobs 사용.", ProfileUpdate),
    "search_jobs": ("조건에 맞는 채용공고를 검색하거나 추천한다.", Search),
    "get_job_detail": ("선택한 직무의 공고 내용이나 필수·우대 요건을 조회한다.", Arguments),
    "get_skill_stats": ("기술이나 자격증이 언급된 직무 수와 비율을 조회한다.", Statistics),
    "analyze_skills": ("선택한 직무의 요건과 사용자 역량을 비교해 직무적합도와 항목별 근거를 알려 준다.", Arguments),
    "build_roadmap": ("선택한 직무를 분석한 뒤 준비 순서와 자격증 일정을 안내한다.", Arguments),
}

FUNCTION_TOOLS = [
    {
        "type": "function",
        "name": name,
        "description": description,
        "parameters": schema.model_json_schema(),
        # v3의 선택 인자는 생략할 수 있다. 실행 전에 Python에서 다시 검증한다.
        "strict": False,
    }
    for name, (description, schema) in TOOLS.items()
]
