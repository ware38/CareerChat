"""A·B의 기능이 합쳐지기 전에 화면을 확인하는 가상 예제. 실제 공고나 실제 판정이 아니다."""


def _job(job_id, company, role, location, *requirements):
    source = dict(posting_id=job_id // 100, posting_job_id=job_id, company=company, company_size="중견기업",
                  sector="민간", source_url=None, role=role, location=location, career="신입",
                  employment_type="정규직", experienced_min_years=None, experienced_max_years=None,
                  excerpt=" / ".join(r[2] for r in requirements))
    return source, [dict(kind=k, name=n, evidence=e) for k, n, e in requirements]


JOBS = [
    _job(101, "예시기업 가", "데이터 분석", "서울", ("required", "SQL", "SQL 활용이 필수"),
         ("preferred", "Python 프로젝트 경험", "Python 프로젝트 경험을 우대")),
    _job(201, "예시기업 나", "IT 서비스 운영", "서울", ("required", "Linux", "Linux 활용이 필수"),
         ("preferred", "정보처리기사", "정보처리기사 우대")),
    _job(301, "예시기업 다", "서비스 기획", "부산", ("required", "콘텐츠 기획 경험", "콘텐츠 기획 경험이 필수")),
]


def _reply(status, answer, sources=(), checks=()):
    return dict(status=status, answer=answer, sources=list(sources), checks=list(checks), stats=None)


def analyze_skills(posting_job_id, profile):
    for source, requirements in JOBS:
        if source["posting_job_id"] == posting_job_id:
            known = {v.casefold() for v in profile["skills"] + profile["certificates"]}
            checks = [dict(r, result="met" if r["name"].casefold() in known else "unknown") for r in requirements]
            return _reply("ok", f"{source['company']} {source['role']}의 조건을 프로필과 비교했어요.", [source], checks)
    return _reply("no_data", "해당 포지션이 없습니다.")


def chat(message, profile, posting_job_id=None):
    if not profile.get("_learning") and any(w in message for w in ("준비", "로드맵", "뭐부터")):
        return dict(_reply("ok", ""), action="roadmap")
    if any(w in message for w in ("찾아", "추천", "좁혀")):
        posting_job_id = None
    if posting_job_id is not None:
        return analyze_skills(posting_job_id, profile)
    region = next((r for r in ("서울", "부산") if r in message), None)
    rows = [s for s, _ in JOBS if region in (None, s["location"])]
    return _reply("ok", f"조건에 맞는 공고 {len(rows)}개를 찾았어요.", rows)
