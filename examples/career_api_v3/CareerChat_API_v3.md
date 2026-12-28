# CareerChat v3 · 팀 공통 함수 명세

Python 3.12에서 동기 함수와 JSON 호환 dict를 사용한다. 표의 경로는 각 담당자가 구현할 위치다. 함수명과 인자 순서를 유지한다. 화면에서는 사용자 프로필을 세션에 두고 포지션 선택 시 내부 정수 키인 posting_job_id를 전달한다. 공고 번호나 사이트의 positionId와 구분한다.

## 1. 구현 담당과 호출 순서

| 담당 · 모듈 | 함수 | 호출자 | 반환 |
|---|---|---|---|
| B · agent/parser.py | `parse_posting(raw_text, client=None)` | A 수집기 | company, jobs. 실제 파서 추출 실패 시 PostingParseError |
| A · rag/jobs.py | `search_jobs(query, filters=None, top_k=5, *, profile=None, semantic=True)` | 화면 또는 B | 추천순 Source 목록. 결과 없으면 [] |
| A · rag/jobs.py | `get_job_detail(posting_job_id)` | B 또는 상세 화면 | 포지션 한 건과 requirements 전체. 미존재 시 None |
| A · rag/jobs.py | `get_skill_stats(skill, filters=None)` | B | skill, matched, total, rate |
| B · agent/analysis.py | `analyze_skills(posting_job_id, profile)` | 화면 또는 B의 chat | 포지션 한 건에 대한 Reply |
| B · agent/chat.py | `chat(message, profile, posting_job_id=None)` | 채팅 화면 | 기존 5개 키의 Reply |
| C · agent/roadmap.py | `build_roadmap(analysis, profile)` | 로드맵 화면 | status, answer, steps, certificates |

A가 DB 조회와 통계 계산을 구현하고 B가 질문에 따른 조건 선택과 결과 해석을 담당한다. B가 LLM 호출을, C가 Streamlit 공통 화면과 공식 일정 조회를 담당한다. 각자 기능 화면은 직접 연결한다. 기존 v1 함수의 위치 인자를 유지한다. profile은 검색에서 키워드 인자로 추가한다.

## 2. 첫 연동

아래 코드는 A·B·C 모듈을 합친 뒤 사용하는 예시다. 사용자 프로필은 3절의 형식을 따른다.

```python
from agent.analysis import analyze_skills
from agent.roadmap import build_roadmap


def prepare_for_job(profile, selected_id):
    analysis = analyze_skills(selected_id, profile)
    if analysis["status"] != "ok":
        return analysis
    return build_roadmap(analysis, profile)
```

`rag.jobs.search_jobs("데이터 분석", {"career": "신입"}, profile=profile)`로 받은 목록에서 사용자가 선택한 항목의 `posting_job_id`를 `selected_id`로 전달한다.

- 수집 시 A가 원문을 B의 parse_posting에 전달한다. 반환된 company와 jobs에 A가 raw_text, 기업 분류, 출처, 접수 기간, 마감 상태와 포지션별 외부 ID를 결합한다. 같은 직무라도 근무지와 고용형태를 대조하고 연결이 불명확하면 적재를 보류한다.
- 공통 채팅에서 추천은 search_jobs, 분석은 analyze_skills를 호출한다. C는 분석 결과 전체를 그대로 받는다. 선택한 ID나 프로필이 달라지면 분석을 다시 한다.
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
- query와 message, skill은 문자열이다. 빈 message는 error다. top_k는 1~20 정수이며 기본 5개다.
- 검색과 통계는 접수 중인 A등급 포지션에 적용한다. location은 접두어로 비교하므로 서울은 서울 송파구를 포함한다. prefer=True는 지역 제한을 해제한다. employment_type, company_size, sector는 값이 일치해야 한다.
- career와 experience_years는 검색 시 filters에 명시한 값이 profile보다 우선이다. 경력 전형에는 최소·최대 연수를 양끝 포함해 적용한다. 신입에게는 경력자 전용 요건과 연수 제한을 적용하지 않는다. 통계는 profile을 받지 않으므로 필요한 값을 filters에 전달한다.
- 채팅의 region, track, years, employment는 각각 location, career, experience_years, employment_type과 같다. 전형·고용형태의 전체와 지역의 전국은 해당 제한을 해제한다.
- 의미 검색은 role, query, profile의 skills와 certificates를 묶어 임베딩한다. 직무명 일치를 요구하지 않으며 별도 선호 점수는 없다. 포지션별 최고 코사인 유사도 내림차순, 동점은 ID 오름차순이다.
- 검색 문자열이 비면 ID순으로 조회한다. semantic=False는 임베딩 없이 query를 키워드로 조회하고 role은 정확히 일치시킨다. 통계의 role은 해당 직무군으로 대상을 제한한다.
- 고용형태는 정규직, 계약직, 인턴, 채용연계형 인턴, 기타, 미확인(null)이다. 경력 최소·최대는 0 이상 정수 또는 null이다. 신입에게 경력자 전용 연수를 적용하지 않는다.

## 4. 반환값과 예외

| 이름 | 규격 |
|---|---|
| Source | posting_id, posting_job_id, company, company_size, sector, source_url, role, location, career, employment_type, experienced_min_years, experienced_max_years, excerpt. 벡터 검색 시 similarity 포함 |
| 상세 | Source에서 excerpt 대신 requirements 배열을 포함한다. 각 원소는 kind, name, evidence, applies_to, keywords를 가진다. |
| Reply | status, answer, sources, checks, stats. status는 ok / no_data / error. 목록이 없으면 [], 통계가 없으면 null |
| checks 원소 | kind(required 또는 preferred), name, evidence, result(met / unmet / unknown) |
| stats | skill, matched, total, rate. filters.kind가 required면 필수, preferred면 우대, 생략하면 둘 다 집계한다. 한 포지션에서 같은 키워드는 한 번만 센다. top_k와 별개이며 rate는 0~1, 분모 0이면 null |
| steps 원소 | order(1부터), action(보완 또는 확인), name(요건명) |
| certificates 원소 | name, exam_code, registration_start, registration_end, exam_date, source_url. 한 회차당 한 건. 날짜는 YYYY-MM-DD, 미확인은 null |

B는 상세 요건 중 공통 및 해당 전형만 비교한다. 명시적 미충족은 unmet, 정보 부족은 unknown이다. 우대 미충족만으로 지원 불가 판정을 하지 않는다. C는 필수 미충족, 우대 미충족 순으로 보완 계획을 만들고 unknown은 확인 질문으로 구분한다. 일정은 공식 출처를 확인한 값만 쓴다. 확인이 안 되면 일정 미확인으로 안내한다.

잘못된 검색 인자는 ValueError로 처리한다. 화면과 chat에서 예외를 처리해 사용자에게 짧게 안내한다. DB나 모델 장애를 검색 결과 없음으로 표시하지 않는다. C는 분석이 no_data 또는 error이면 같은 상태와 빈 배열을 반환한다.

## 5. 입출력 예시

[공고 입력](posting_format.json)과 [모듈 간 전달 예시](handoff.json)는 팀이 합의한 v3 데이터 형식을 보여 준다. 실제 연동에서는 추천 결과에 포함된 포지션 ID를 사용한다.
