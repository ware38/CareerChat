"""LLM이 요청할 수 있는 함수와 인자. 기존 프로필과 직무 ID는 화면에서 받는다."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Filters(Arguments):
    role: str | None = Field(default=None, description="사용자가 쓴 직무명을 그대로 복사. 직무명 뒤에 '가', '직', '개발자' 등을 덧붙이지 않는다")
    location: str | None = Field(default=None, description="근무 지역 원문. 수도권, 영남, 경상, 전라, 호남, 충청권 등은 그대로 유지하고 여러 곳은 쉼표로 연결한다.")
    career: Literal["신입", "경력"] | None = None
    employment_type: str | None = Field(None, description="인턴은 채용연계형 포함. 구체적으로 지정하면 '채용연계형 인턴' 또는 '일반 인턴'으로 구분")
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


class Analysis(Arguments):
    profile_update: ProfileUpdate | None = Field(
        None, description="선택된 공고를 평가하기 전에 반영할 이번 발화의 새 이력만 입력한다. 없으면 생략한다.")


Term = Annotated[str, Field(min_length=1, max_length=100)]
Kind = Literal["required", "preferred"]


class LookupFilters(Filters):
    locations: list[Term] | None = Field(None, min_length=1, max_length=20, description="여러 지역 중 한 곳이라도 허용. 예: 서울, 경기")
    experience_years: float | None = Field(None, ge=0, le=100)

    @model_validator(mode="after")
    def check_scope(self):
        if self.locations and self.location:
            raise ValueError("location과 locations 중 하나만 지정하세요")
        if self.career == "신입" and self.experience_years is not None:
            if self.experience_years != 0:
                raise ValueError("신입 검색에는 경력 연수를 생략하세요")
            self.experience_years = None  # 모델이 신입을 0년으로 중복 표기한 경우
        return self


class Lookup(Arguments):
    filters: LookupFilters | None = None
    requirement_type: Kind | None = Field(None, description="공고 요건 구분. 필수 required, 우대 preferred, 구분이 없으면 생략")


class Search(Lookup):
    mode: Literal["new", "refine", "within_results"] = Field(
        "new", description="새 검색, 직전 조건 수정 후 전체 재조회, 직전 화면 목록 안에서만 검색")
    add_locations: list[Term] | None = Field(None, min_length=1, max_length=20, description="기존 지역에 추가할 지역")
    clear: list[Literal["location", "role", "career", "experience_years", "employment_type",
                        "company_size", "sector", "query", "certificates", "skills", "requirement_type"]] | None = None
    certificates: list[Term] | None = Field(None, min_length=1, max_length=10, description="공고에 명시되어야 하는 자격증. 보유 자격증과 구분")
    skills: list[Term] | None = Field(None, min_length=1, max_length=10, description="공고 요건에 모두 있어야 하는 기술. 'SQL을 쓰는 공고'는 ['SQL']. 본인 기술은 profile_update.skills")

    query: str = Field(default="", description="업무·기술 검색어. 지정하지 않았으면 생략")
    top_k: int = Field(default=5, ge=1, le=20)
    use_profile: bool = Field(default=False, description="내 조건에 맞춘 추천 또는 막연한 구직 의사이면 true")
    profile_update: ProfileUpdate | None = Field(default=None, description="이번에 본인이 새로 말한 스펙과 희망 조건")


class Statistics(Lookup):
    skill: str = Field(min_length=1, description="집계할 기술 또는 자격증 한 가지")


class Summary(Lookup):
    group_by: Literal["role", "company_size", "all"]
    skill: Term | None = None
    certificates_only: bool = False


class References(Arguments):
    role: Term


def tool_args(call):
    """모델 도구 형식을 검증한 뒤 기존 조회 함수가 받는 지역 문자열로 변환한다."""
    from rag.regions import AREA, GROUPS, region_text

    parsed = TOOLS[call.name][1].model_validate_json(call.arguments)
    args = parsed.model_dump(exclude_none=True)
    filters = args.get("filters", {})
    locations = filters.pop("locations", None)
    if locations:
        filters["location"] = ", ".join(dict.fromkeys(locations))
    if filters.get("location"):
        filters["location"] = region_text(filters["location"])
    # 모델이 지역을 업무 검색어에 중복 기재한 경우에만 정규화한다.
    query = region_text(args.get("query", ""))
    areas = [a for a in AREA.findall(query) if a in GROUPS]
    if len(areas) == 1 and filters.get("location") in GROUPS[areas[0]] + areas:
        filters["location"] = areas[0]
        args["query"] = query.replace(areas[0], "").strip()
    if call.name == "search_jobs":
        if args["mode"] != "new":
            for field in ("query", "top_k", "use_profile"):
                if field not in parsed.model_fields_set:
                    args.pop(field, None)
        exact = args.get("certificates", []) + args.get("skills", [])
        if args.get("query", "").casefold() in {term.casefold() for term in exact}:
            args["query"] = ""
    return args


# 각 도구의 설명과 실제 Python 검증에 같은 스키마를 사용한다.
TOOLS = {
    "summarize_jobs": ("기술·자격증의 전체, 기업 규모별, 직무별 언급 통계나 순위를 표로 보여준다.", Summary),
    "find_references": ("특정 직무에 필요한 역량이나 자격증에 관해 참고용 공고 원문을 찾는다.", References),
    "save_profile": ("사용자가 스펙이나 희망 조건을 알려 주거나 수정할 때 저장한다. 추천도 원하면 search_jobs 사용.", ProfileUpdate),
    "search_jobs": ("조건에 맞는 채용공고를 검색하거나 추천한다.", Search),
    "get_job_detail": ("선택한 직무의 공고 내용이나 필수·우대 요건을 조회한다.", Arguments),
    "get_skill_stats": ("기술이나 자격증 하나가 언급된 포지션 수와 비율을 조회한다.", Statistics),
    "analyze_skills": ("이번에 밝힌 이력을 반영해 선택한 공고의 직무적합도와 지원 조건을 비교한다.", Analysis),
    "build_roadmap": ("선택한 직무를 분석한 뒤 준비 순서와 자격증 일정을 안내한다.", Analysis),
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
