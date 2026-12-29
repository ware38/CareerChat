# CareerChat 팀 연동 가이드

[공통 함수 명세](../examples/career_api_v3/CareerChat_API_v3.md) · [공고 입력](../examples/career_api_v3/posting_format.json) · [예상 응답](../examples/career_api_v3/handoff.json)

## 팀원이 호출할 함수

아래는 기본 v3 규격이다. 로컬 통합본에서 추가한 선택 인자와 점수 기준은 아래에 따로 정리했다.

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
- 챗봇의 맞춤 검색은 질문, 희망 조건, 기술, 자격증, 전공으로 검색어를 한 번 구성한다. 공고 조회에는 전형과 경력 연수만 별도로 전달한다. 프로젝트 원문은 적합도 분석에 사용한다.
- 일반 검색과 필수·우대 키워드를 명시한 검색에는 보유 기술·자격증을 자동으로 덧붙이지 않는다. 위 예시처럼 `search_jobs`를 직접 호출하면 전달한 프로필의 기술·자격증을 검색어와 중복 없이 합친다.
- 일반 검색은 기본 5개, `top_k` 범위는 1~20이다. 맞춤 추천은 같은 검색의 상위 20개부터 평가한다. 상세 조회에 성공한 후보가 부족하거나, 산정 가능한 후보가 부족하면서 희망 직무 후보가 더 남아 있을 때 예비 후보 최대 40개를 추가 평가한다. 지역·전형·경력·고용형태와 이전 목록 범위는 그대로 유지한다.
- 맞춤 추천은 희망 직무군부터 보여 준다. DB 엔지니어를 요청하면 DBA를 포함한 같은 직무군에서 적합도 내림차순으로 정렬하고 동점이면 검색 순서를 유지한다. 그다음 같은 직무군의 산정 보류 공고를 사유와 함께 표시한다. 요청한 수에 못 미치면 관련 직무를 원래 검색 순서대로 덧붙이고 두 그룹의 건수를 안내한다.
- 통계는 추천 목록과 별개로 접수 중인 검수 포지션 전체에 조건을 적용한다. `rate=None`은 대상이 없다는 뜻이다.
- 건수와 표는 같은 기준을 쓴다. 필수·우대 요건의 태그나 원문에 키워드가 있으면 해당 포지션을 한 번 센다. 양쪽에 모두 나온 포지션도 합산할 때는 한 번만 센다.
- `정보처리 기사`와 `정보처리기사`는 같은 자격증이다. `SQL Server`는 SQL 언급에 포함하고 `MySQL`, `SQLD`는 제외한다. 언급 횟수만으로 지원자의 역량을 판단하지 않는다.
- 직무별 표에서는 포지션마다 하나의 직무군을 배정한다. 기업 규모별 표는 규모 미확인 포지션을 제외하고 그 수를 별도로 표시한다.
- 직무 통계에서 서버개발자는 백엔드에 포함한다. 보안 직무는 정보보안으로 집계하고 건물 경비는 시설보안으로 구분한다. 분류하기 어려운 제목은 기타에 둔다. 요건에 ‘보안’이 언급된 횟수는 직무 분류와 별도로 조회한다.

## 로컬 통합본의 B → C 연동

공통 채팅은 사용자가 선택한 순번을 `Dialog.jobs`의 `posting_job_id`로 변환한다. 같은 포지션과 전형을 유지한 채 최신 프로필로 다시 분석한다. B등급 직무 참고 자료는 공고 선택 대상에서 제외한다.

입문 상담 도중 분석이나 로드맵을 요청하면 기존 문답을 종료한다. 같은 포지션과 전형에서 확인한 답변은 유지한다. 입문 상담에서 만든 로드맵은 일반 로드맵과 같은 `turn["plan"]`으로 전달하므로 화면에서 자격증 일정을 다시 조회할 필요가 없다.

```python
from agent.analysis import analyze_skills
from agent.roadmap import build_roadmap

analysis = analyze_skills(posting_job_id, profile, include_fit=True)
if analysis["status"] == "ok" and analysis["checks"]:
    plan = build_roadmap(analysis, profile)
```

기본 호출은 v3의 다섯 필드를 유지한다. `include_fit=True`를 지정하면 분석이 끝난 응답에 `fit`이 추가된다. 전형을 다시 묻거나 조회에 실패하면 먼저 `answer`를 표시한다. 목표 계획은 활동을 추가한 가상 프로필로 같은 공고를 다시 분석한다. 원래 프로필과 판정은 유지하며 자격증에 대한 활성 점수표는 최대 10분간 재사용한다.

| 필드 | 의미 |
|---|---|
| `fit.rate` | 0~1의 필수 역량 평균. 평가할 역량이 없으면 null |
| `fit.check_notes` | `checks` 순서에 맞춘 추가 확인 안내. 안내가 없으면 빈 문자열. 이전 대화에는 이 필드가 없을 수 있다. |
| `fit.items[].check_index` | 같은 응답의 `checks`에서 0부터 시작하는 위치. 한 요건의 독립적인 기술 절은 같은 위치를 공유 |
| `name`, `evidence`, `reason` | 표시 이름, 공고의 해당 구절, 점수 근거 |
| 기술과 작업 | `skills`는 기술 코드, `actions`는 작업, `concepts`는 세부 개념, `level`은 요구 수준 |
| 선택 조건 | `operator`는 기술 간 AND·OR, `action_operator`는 작업 간 AND·OR. ‘SQL Server 운영 또는 개발’은 SQL Server 한 기술과 두 작업 중 하나를 요구 |
| `score`, `has_evidence` | 0·50·100점과 근거 유무. 확인되지 않은 경우도 0점으로 평균에 포함 |
| `review`, `duration` | 혼합 조건 검수 여부와 별도 기간 확인이 필요한 문구의 존재 여부 |

### 팀 검토용 점수 기준

- 원문 요건의 충족 여부와 직무적합도는 별도로 계산한다. 학력·경력 기간만 있는 요건과 우대사항은 직무적합도 평균에서 제외한다.
- 기술 보유·수강·인턴 참여는 50점, 요구 작업을 직접 수행하거나 관련 인턴 결과물이 확인되면 100점으로 본다. 여러 증거는 가장 높은 점수 하나만 쓴다.
- 지원 조건과 적합도 계산에서 수강 내용, 이후에 직접 수행한 작업, 희망 사항을 구분한다. ‘Python 강의 수강 후 Java로 개발하고 싶어요’만 입력하면 Python 학습은 50점이고 Java 개발은 확인 필요로 0점이다.
- 교육·인턴을 추천할 때는 공고와 해당 과정에서 공통으로 확인한 주제만 이력 예시에 넣는다. 기간이 명시된 업무는 원래 평가에 남기고 실제 수행 기간을 따로 확인한다. 활동 계획에 기간 요건을 복사하거나 총경력을 늘리지 않는다.
- 여러 작업의 이해나 지식을 요구하면 같은 기술과 작업 맥락에서 일부만 직접 수행한 경우 50점을 인정하고 확인이 필요한 작업을 표시한다. 예를 들어 DB 보안·백업·복구 이해를 요구할 때 AWS RDS 백업·복구 수행은 50점이며 보안은 추가 확인한다. 실무 경험·기간 요건에는 이 부분점 규칙을 적용하지 않는다.
- 독립 요건으로 분리한 뒤 같은 필수 문구가 반복되면 평균에 한 번만 넣는다. 명시한 자격증의 ‘또는’은 하나, ‘및’은 모두 보유해야 해당 조건을 충족한다. 교육 수료로 자격증 취득을 대신할 수 없다.
- A의 `rag.jobs.certificate_scores`가 보유 자격증의 활성 매핑에서 역량별 최고점을 읽는다. B의 `scoring_profile`이 한 추천 요청 안에서 재사용한다. 단일 지식 요건에는 50·100점을 적용하고 복합 요건의 기초 지식은 최대 50점으로 제한한다. 운영·구축 등 실무 증명은 별도로 요구한다.
- C는 100점 작업의 반복 질문을 생략한다. 연수가 함께 적혀 있으면 기간만 확인한다. 50점은 실습 보완, 명시적 미충족은 보완, 근거 부족과 해석이 모호한 조건은 확인으로 안내한다. `steps`의 외부 필드는 `order`, `action`, `name`을 유지한다.
- 팀 합의 전에는 로컬 통합본에서 검증한다. `python -m ingestion.competencies`는 직무와 역량 구조를 로컬 SQLite에만 만든다. 앱은 같은 규칙으로 조회 원문을 해석한다. 공용 DB에 새 테이블을 추가할 필요가 없다.

## 배포 전 확인

`database.audit_team`은 포지션, 필수·우대 구분, 전형, 근거 문장별로 원문과 모델이 일치하는 벡터 연결이 정확히 하나인지 검사한다. 다른 포지션의 중복 연결로 누락을 상쇄할 수 없다. 로컬 검수본에 없는 DB 포지션은 별도 건수로 표시한다.

검수본 원문에만 있는 요건도 채점에 쓰인다. 구조화 테이블만으로 대체하면 일부 필수 역량이 평균에서 빠지므로 이번 통합본은 기존 조회 방식을 유지한다. 검수본을 보유한 A는 `python -m ingestion.competencies`로 직무와 역량을 검수하고, 팀 계정 설정이 있는 PC에서 `python -m database.audit_team`으로 DB 원문과 벡터 연결을 읽기 전용으로 대조한다. 서버 실행과 롤백은 [OCI 배포 점검](OCI.md)을 참고한다.

## Git

각자 기능 브랜치에서 작업하고 `develop`으로 PR을 보낸다. 통합 시 실제 추천 목록에서 공고를 선택해 동일한 ID가 분석과 로드맵까지 전달되는지 확인한다. API 키, DB 비밀번호, 사용자 프로필과 수집 원문은 커밋하지 않는다.
