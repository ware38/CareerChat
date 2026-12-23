# CareerChat v3 · 팀 공통 함수 명세

Python 3.10 이상에서 동기 함수와 JSON 호환 dict를 사용한다. 표의 경로는 각 담당자가 구현할 위치다. 함수명과 인자 순서를 유지한다. 화면에서는 사용자 프로필을 세션에 두고 포지션 선택 시 내부 정수 키인 posting_job_id를 전달한다. 공고 번호나 사이트의 positionId와 구분한다.

## 1. 구현 담당과 호출 순서

| 담당 · 모듈 | 함수 | 호출자 | 반환 |
|---|---|---|---|
| B · agent/parser.py | `parse_posting(raw_text, client=None)` | A 수집기 | company, jobs. 실제 파서 추출 실패 시 PostingParseError |
| A · rag/jobs.py | `search_jobs(query, filters=None, top_k=5, *, profile=None)` | 화면 또는 B | 추천순 Source 목록. 결과 없으면 [] |
| A · rag/jobs.py | `get_job_detail(posting_job_id)` | B 또는 상세 화면 | 포지션 한 건과 requirements 전체. 미존재 시 None |
| A · rag/jobs.py | `get_skill_stats(skill, filters=None)` | B | skill, matched, total, rate |
| B · agent/analysis.py | `analyze_skills(posting_job_id, profile)` | 화면 또는 B의 chat | 포지션 한 건에 대한 Reply |
| B · agent/chat.py | `chat(message, profile, posting_job_id=None)` | 채팅 화면 | 기존 5개 키의 Reply |
| C · agent/roadmap.py | `build_roadmap(analysis, profile)` | 로드맵 화면 | status, answer, steps, certificates |

A가 DB 조회와 통계 계산을 구현하고 B가 집계 기준과 해석을 담당한다. B가 LLM 호출을, C가 Streamlit 공통 화면과 공식 일정 조회를 담당한다. 각자 기능 화면은 직접 연결한다. 기존 v1 함수의 위치 인자를 유지한다. profile은 검색에서 키워드 인자로 추가한다.

## 2. 첫 연동

동봉한 contracts.py와 같은 폴더에서 아래 호출을 시험한다. 실제 연동 때는 표의 모듈에서 같은 이름으로 가져온다.

```python
from contracts import PROFILE, search_jobs, analyze_skills, build_roadmap

hits = search_jobs("데이터 분석", {"career": "신입"}, profile=PROFILE)
if hits:
    # 실제 화면에서는 사용자가 선택한 행의 ID를 쓴다.
    analysis = analyze_skills(hits[0]["posting_job_id"], PROFILE)
    if analysis["status"] == "ok":
        plan = build_roadmap(analysis, PROFILE)
        print(plan["steps"])
```

- 수집 시 A가 원문을 B의 parse_posting에 전달한다. 반환된 company와 jobs에 A가 raw_text, 기업 분류, 출처, 접수 기간, 마감 상태와 포지션별 외부 ID를 결합한다. 같은 직무라도 근무지와 고용형태를 대조하고 연결이 불명확하면 적재를 보류한다.
- 추천 화면은 search_jobs, 분석 화면은 analyze_skills를 직접 호출한다. C는 분석 결과 전체를 그대로 받는다. 선택한 ID나 프로필이 달라지면 분석을 다시 한다.
- 채팅에서는 B가 질문에 맞춰 검색·상세·통계 함수를 호출한다. 로드맵 요청은 분석 후 C에 전달하고 chat의 answer에 요약한다. 별도 로드맵 화면은 구조화된 steps와 certificates를 받는다.

## 3. 입력과 추천 기준

```json
{
  "major": "소프트웨어",
  "gpa": 3.7,
  "gpa_scale": 4.5,
  "career": "신입",
  "experience_years": 0,
  "skills": ["SQL"],
  "certificates": ["SQLD"],
  "projects": [],
  "preferences": {"employment_type": ["정규직", "인턴"]}
}
```

- profile은 dict다. 미입력 키는 생략하고 목록은 문자열 배열을 쓴다. 빈 배열만으로 역량이 없다고 단정하지 않는다. 지원 전형 career는 신입 또는 경력이다. 전형별 요건이 있는데 전형이 누락되면 먼저 질문한다.
- query와 message, skill은 문자열이다. 빈 query는 전체 후보, 빈 message는 error다. top_k는 1~20 정수다.
- filters는 필수 조건이다. role, location, career, employment_type, company_size, sector에 단일 문자열을 넣고 여러 키는 모두 만족해야 한다. 신입·경력 동시 모집과 경력 무관은 양쪽에 포함한다.
- preferences는 같은 키에 선호순 배열을 넣는다. 예시에서 정규직은 2점, 인턴은 1점, 나머지는 0점이다. 필드별 점수를 합산한다. 실제 검색은 접수 중인 공고에 필수 조건을 적용하고 관련 후보 안에서 선호 점수, 검색 유사도, ID 오름차순 순으로 정렬한 뒤 top_k를 적용한다. 점수와 유사도는 높은 순이다.
- 고용형태는 정규직, 계약직, 인턴, 채용연계형 인턴, 기타, 미확인(null)이다. 경력 최소·최대는 0 이상 정수 또는 null이다. 신입에게 경력자 전용 연수를 적용하지 않는다.

## 4. 반환값과 예외

| 이름 | 규격 |
|---|---|
| Source | posting_id, posting_job_id, company, company_size, sector, source_url, role, location, career, employment_type, experienced_min_years, experienced_max_years, excerpt |
| 상세 | Source에서 excerpt 대신 requirements 배열을 포함한다. 각 원소는 kind, name, evidence, applies_to, keywords를 가진다. |
| Reply | status, answer, sources, checks, stats. status는 ok / no_data / error. 목록이 없으면 [], 통계가 없으면 null |
| checks 원소 | kind(required 또는 preferred), name, evidence, result(met / unmet / unknown) |
| stats | skill, matched, total, rate. 필터를 통과한 검수 포지션 전체에서 필수 또는 우대에 해당 키워드를 언급한 포지션을 한 번씩 센다. top_k와 별개이며 rate는 0~1, 분모 0이면 null |
| steps 원소 | order(1부터), action(보완 또는 확인), name(요건명) |
| certificates 원소 | name, exam_code, registration_start, registration_end, exam_date, source_url. 한 회차당 한 건. 날짜는 YYYY-MM-DD, 미확인은 null |

B는 상세 요건 중 공통 및 해당 전형만 비교한다. 명시적 미충족은 unmet, 정보 부족은 unknown이다. 우대 미충족만으로 지원 불가 판정을 하지 않는다. C는 필수 미충족, 우대 미충족 순으로 보완 계획을 만들고 unknown은 확인 질문으로 구분한다. 일정은 공식 출처를 확인한 값만 쓴다. 확인이 안 되면 일정 미확인으로 안내한다.

잘못된 검색 인자는 ValueError로 처리한다. 화면과 chat에서 예외를 처리해 사용자에게 짧게 안내한다. DB나 모델 장애를 검색 결과 없음으로 표시하지 않는다. C는 분석이 no_data 또는 error이면 같은 상태와 빈 배열을 반환한다.

## 5. 테스트 범위

압축을 풀고 `python contracts.py`를 실행한다. posting_format.json은 가상 공고 입력이고 handoff.json은 추천과 분석, 로드맵, 통계의 예상 결과다. SQL은 2개 포지션 중 1개에 등장한다. 데이터 분석 직무에서 SQL은 충족, Python 프로젝트 경험은 확인 필요다.

이 예시는 문자열 검색과 단순 일치로 모듈 연결을 검사한다. 실제 DB·임베딩·LLM·MCP 호출, 마감 처리, 자연어 해석과 일정 조회는 각 기능에서 구현한다. 데모의 parse_posting은 제공한 원문만 허용한다.
