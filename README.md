# CareerChat · 채용공고 추천 챗봇

희망 직무와 보유 역량을 입력하면 접수 중인 공고를 추천하고, 필수·우대 요건과 원문 링크를 보여 준다. 선택한 공고의 요건과 프로필을 비교하고 준비 순서와 자격증 일정을 안내한다.

## 실행

Docker Desktop과 프로젝트 루트의 `.env`가 필요하다. `.env.example`을 참고해 `DATABASE_URL`과 `OPENAI_API_KEY`를 설정한다. 팀 공용 DB를 사용하면 크롤링과 임베딩을 다시 실행할 필요가 없다.

```powershell
docker compose up -d --build --wait
docker compose port chatbot 8501
```

두 번째 명령이 출력한 주소 앞에 `http://`를 붙여 접속한다. 기본 포트는 8501이며, Windows에서 포트를 사용할 수 없으면 `.env`에 `CAREERCHAT_PORT=18080`을 넣고 다시 실행한다. Windows에서는 `run_docker.cmd`로도 실행할 수 있다.

로컬에서는 Python 3.12 가상환경에서 다음 명령으로 실행한다. Windows의 `run_demo.cmd`도 같은 통합 화면을 연다.

```powershell
python -m pip install -r requirements-a.txt -r requirements-c.txt
python -m streamlit run frontend/app.py
```

배포 전에는 [OCI 실행·검증·롤백 절차](docs/OCI.md)와 [팀 연동 규격](docs/CareerChat_Team_Guide_v3.md)을 확인한다.

## 발표에서 보여 줄 흐름

“Python과 SQL을 사용하는 서울 신입 백엔드 공고를 추천해줘”라고 입력한 뒤 “첫 번째 공고의 우대사항은?”이라고 묻는다. 추천 카드와 원문을 대조한다.

| 순서 | 코드 | 역할 |
|---|---|---|
| 1 | [대화 관리](agent/dialog.py) | 선택한 공고 번호, 직전 검색, 상담 단계를 대화별로 관리한다. |
| 2 | [질문 처리](agent/chat.py) | [모델 호출 코드](agent/llm.py)가 모델이 선택한 도구와 인자를 [스키마](agent/tools.py)로 검증한다. 채팅 코드가 해당 기능을 실행한다. |
| 3 | [검색](rag/jobs.py) | 정형 조건과 요건 근거를 필터링하고 의미 검색 시 포지션별 최고 코사인 유사도로 정렬한다. |
| 4 | [역량 분석](agent/analysis.py) | 맞춤 추천은 요청마다 프로필을 한 번 해석해 후보별 필수 역량을 평가한다. 상세 분석에서는 우대 요건도 비교한다. |
| 5 | [로드맵](agent/roadmap.py) | 분석 결과로 학습 자료와 자격증 일정을 찾는다. |

“서울 신입 백엔드 공고 찾아줘” → “경기도까지 포함해줘” → “그중 정보처리기사 우대만 보여줘” 순서로 시험할 수 있다. 조건을 변경하면 전체 후보를 다시 조회하고, 직전 목록을 한정한 경우 해당 포지션 ID만 비교한다. 새 대화는 이전 검색을 이어받지 않는다.

[채팅 화면](frontend/app.py)은 프로필과 대화 기록을 브라우저에 저장한다. 접속 주소와 포트가 달라지면 기록도 분리된다. 검색 결과의 유사도는 지원 자격이나 합격 확률을 의미하지 않는다.

## 데이터 사용 범위

| 등급 | 사용처 |
|---|---|
| A | 기업 추천과 공고 상세 조회. 필수·우대 요건을 원문에 대조하고 요건별로 임베딩한다. |
| B | “회계 직무에 필요한 자격증은?” 같은 질문의 참고 자료. 별도 테이블에서 발췌문과 출처를 검색한다. 지원 자격 판정에서는 제외한다. |
| C | 추가 검토가 필요한 원문. 챗봇에 노출하지 않는다. |

[팀 연동 및 함수 명세](docs/CareerChat_Team_Guide_v3.md) · [데이터 갱신 방법](ingestion/README.md) · [DB 스키마](database/schema_v3.sql)
