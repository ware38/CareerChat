# 취업 챗봇 팀 연동 예제

> 이 문서는 기능별 분담으로 전환하기 전의 v1 예제입니다. 아래 담당자와 일정은 당시 기준입니다. 현재 브랜치와 역할은 [저장소 안내](../../README.md#협업)를 따릅니다.

수업 실습을 바탕으로 제안한 첫 개발 규격이다. 공고 1건에 모집 직무가 2개인 가상 데이터를 사용한다. 팀 저장소 안의 별도 폴더에서 시험할 수 있다.

## 실행

1. 압축을 풀고 해당 폴더에서 `python contracts.py`를 실행한다. 외부 연결 없이 샘플 응답과 검증 결과를 확인할 수 있다. 함께 제공하는 sample_response.json은 C가 화면 작업에 바로 쓸 수 있다.
2. B는 수업 가상환경에서 openai, python-dotenv를 준비하고 .env.example을 .env로 복사해 본인에게 발급된 키를 설정한다. 이미 환경변수로 설정했다면 키를 다시 기록할 필요가 없다.
3. `python check_models.py --live`는 소액의 API 비용이 발생한다. 모델이 함수 호출을 요청하는지와 임베딩 차원을 확인한다. 실서버 DB, 웹 검색 및 MCP는 이 테스트에 포함되지 않는다. 모델 접근이 제한되면 수업용 프로젝트 허용 모델을 확인한다.

## 입출력 약속

| 제공자 | 호출자 | 호출 | 반환 |
|---|---|---|---|
| B | A | parse_posting(raw_text) | company와 jobs. A가 원문, URL, 마감일과 검수한 기업 정보를 붙여 sample_posting.json 형식으로 적재 |
| A | B | search_jobs(query, filters=None, top_k=5) | 모집 직무 검색 결과 목록. 근거와 출처 포함. 결과가 없으면 [] |
| A | B | get_job_detail(posting_job_id) | 한 모집 직무의 전체 요건. 없으면 None |
| A | B | get_skill_stats(skill, filters=None) | matched, total, rate와 skill. 비율은 0~1, 분모가 0이면 None |
| B | C | chat(message, profile, posting_job_id=None) | status, answer, sources, checks, stats |

- 필터 키는 role, career, sector, company_size다. 조건이 없으면 생략하거나 null을 전달한다. top_k는 1~20이다.
- posting_id는 공고, posting_job_id는 해당 공고의 세부 모집 직무를 식별한다. 예시의 101과 102는 같은 공고의 다른 모집 직무다. 실제 ID는 DB가 생성한다.
- 통계는 필터에 맞는 전체 모집 직무가 분모다. 한 모집 직무에서 같은 역량을 여러 번 언급해도 한 번만 센다. 실제 통계는 SQL로 계산한다.
- required는 필수, preferred는 우대다. 실제 분석에서 met는 충족, unmet은 미충족, unknown은 추가 확인이 필요한 상태다. 사용자 입력 누락은 unknown으로 처리한다. 우대 미충족만으로 지원 불가 판정을 하지 않는다.
- C는 status가 ok, no_data, error일 때 모두 answer를 표시한다. sources와 checks는 없으면 빈 목록, stats는 없으면 null이다. source_url이 없으면 링크를 숨긴다. Python에서 None은 JSON의 null에 해당한다.
- 현재 검색은 키워드 일치, 비교는 가상 프로필의 skills 일치만 확인한다. 실제 RAG, 모델 분석, DB 저장을 대신하는 샘플이다. A는 검색·상세·통계를 실제 DB로 바꾸고 B는 공고 추출과 답변 생성을 구현한다. C는 chat 결과를 화면에 표시한다.

## 첫 통합

- [ ] 팀이 같은 공고 파일과 답변 파일로 확인한다.
- [ ] A는 공동 ERD를 반영한 SQL 변경 파일을 Git에서 관리하고 공유 개발 DB에 적용한다. DB 비밀번호, API 키, 원본 덤프는 커밋하지 않는다.
- [ ] B는 24일까지 parse_posting을 붙이고 A가 연휴에 처리할 공고 3건의 원문과 추출 결과를 교차 검토한다.
- [ ] C는 샘플로 세 가지 상태를 표시한 뒤 실제 chat 함수와 연결한다.
- [ ] 팀원 각자 기능 브랜치로 작업하고 A가 통합한다. 모델 호출·DB 접속은 서버 쪽에서만 수행한다.
