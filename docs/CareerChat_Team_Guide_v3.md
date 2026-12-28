# CareerChat 팀 연동 가이드

[공통 함수 명세](../examples/career_api_v3/CareerChat_API_v3.md) · [공고 입력](../examples/career_api_v3/posting_format.json) · [예상 응답](../examples/career_api_v3/handoff.json)

## 팀원이 호출할 함수

아래 표는 통합을 위한 약속이다. A 브랜치에서는 공고 파서와 조회 함수를 사용할 수 있다. B의 분석과 C의 로드맵은 각 담당 브랜치와 연동하고 확인한다.

| 제공자 | 공통 호출 규격 | 호출 결과 |
|---|---|---|
| B | `parse_posting(raw_text, client=None)` | `company`, `jobs` |
| A | `search_jobs(query, filters=None, top_k=5, *, profile=None, semantic=True)` | 기본 검색은 role을 검색어에 합쳐 벡터 유사도순으로 정렬한다. `semantic=False`는 키워드 조회. 프로필의 기술·자격증은 검색어에 포함한다 |
| A | `get_job_detail(posting_job_id)` | 포지션 한 건과 전체 요건. 없으면 `None` |
| A | `get_skill_stats(skill, filters=None)` | `skill`, `matched`, `total`, `rate` |
| B | `analyze_skills(posting_job_id, profile)` | `status`, `answer`, `sources`, `checks`, `stats` |
| B | `chat(message, profile, posting_job_id=None)` | 같은 다섯 필드의 채팅 응답 |
| C | `build_roadmap(analysis, profile)` | `status`, `answer`, `steps`, `certificates` |

## B에서 A의 검색과 통계 호출하기

```python
from rag.jobs import get_skill_stats, search_jobs

filters = {"location": "서울", "career": "경력", "experience_years": 1,
           "employment_type": "정규직"}
profile = {"skills": ["SQL"], "certificates": ["SQLD"]}
jobs = search_jobs("쿼리 튜닝", {**filters, "role": "DBA"}, profile=profile)
stats = get_skill_stats("SQL", {**filters, "kind": "required"})
```

- 검색은 직무명까지 임베딩한다. 예시의 통계는 직무에 관계없이 서울 경력 1년 정규직 조건에서 SQL이 필수인 비율이다. 직무별 통계라면 `filters`에 `role`도 넣는다.
- 챗봇과 팀 함수는 기본 5개를 같은 순서로 돌려준다. 팀 함수는 `top_k`로 1~20개까지 지정할 수 있다. 빈 목록일 때는 공고 선택을 요청하지 않는다.
- 통계는 추천 목록과 별개로 접수 중인 검수 포지션 전체에 조건을 적용한다. `rate=None`은 대상이 없다는 뜻이다.

## 선택한 공고를 전달하는 방법

1. A의 공고 추천 결과에서 사용자가 고른 순번을 찾는다. 화면 카드의 `id`는 Supabase의 `posting_job_id`다. 원본 사이트의 공고 번호와 구분한다.
2. 사용자가 한 포지션을 선택하면 A 화면은 `st.session_state["posting_job_id"]`와 `st.session_state["profile"]`을 제공한다. 예를 들어 2번을 선택하면 두 번째 카드의 ID를 넘긴다.
3. B가 그 ID로 상세 요건을 조회하고 공통 요건과 해당 전형의 요건을 비교한다. 미입력 정보는 `unknown`으로 남긴다.
4. C는 분석 결과와 프로필을 받아 준비 순서와 자격증 일정을 안내한다.

A의 화면 응답은 `answer`, `sources`, `detail`, `mode`를 사용한다. C의 공통 채팅은 B의 응답 형식을 기대하므로 A의 화면 응답을 바로 전달하지 않는다. B등급 직무 참고 자료에는 선택용 포지션 ID가 없다.

## Git

각자 기능 브랜치에서 작업하고 `develop`으로 PR을 보낸다. 통합 시 실제 추천 목록에서 공고를 선택해 동일한 ID가 분석과 로드맵까지 전달되는지 확인한다. API 키, DB 비밀번호, 사용자 프로필과 수집 원문은 커밋하지 않는다.
