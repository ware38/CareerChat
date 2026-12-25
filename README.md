# 취업 설계 AI 챗봇

CareerChat은 사용자에게 맞는 채용공고를 추천하고, 지원 조건을 공고 원문과 대조한 뒤, 부족한 역량을 보완할 취업 준비 계획을 제안합니다.

## 여러 검색어로 공고 수집 및 검수

저장소 루트에서 실행한다. 새 작업에는 사용하지 않은 폴더명과 배치명을 정한다. 아래 예시는 각 검색어의 첫 페이지를 교차로 합치고 공고 번호가 겹치면 한 번만 수집한다.

```sh
python -m ingestion.crawl --keyword DBA --keyword "개발 인턴" --out data/raw/it02 --limit 10
python -m ingestion.pipeline data/raw/it02 --collection it02
python -m ingestion.pipeline data/raw/it02 --collection it02 --run --limit 5
python -m ingestion.publish_backend --collection it02
```

- 두 번째 명령은 API 비용 없이 대기열을 점검한다. 세 번째는 새 포지션 최대 5개를 LLM으로 분석하고 검수 통과분을 임베딩한다. 이미 분석한 결과와 임베딩은 재사용한다. 네 번째는 임시 DB에서만 검증한다.
- 새 검색에서 이전 목록의 수집 완료·검토 대상 공고를 건너뛰려면 crawl 명령에 `--exclude data/raw/it01 --exclude data/raw/it02`처럼 이전 폴더를 지정한다. 미처리·통신 실패 건은 다시 수집할 수 있다. 기존 목록을 이어받을 때는 `--resume`만 사용한다.
- 여러 검수 목록을 합쳐 검증하려면 `python -m ingestion.publish_backend --collection it02 --collection it03`을 실행한다. 서로 다른 목록에 동일한 포지션이 있으면 저장 전에 중단한다. 검증 후 같은 명령에 `--save`를 추가하면 한 트랜잭션으로 저장하고 재조회한다. 이미 DB에 있는 포지션은 다시 삽입하지 않는다.
- 분석할 직무를 좁히려면 pipeline 명령에 `--role DBA --role 개발`을 붙인다. 직무명에 둘 중 하나가 포함된 포지션만 처리한다. 실행할 때마다 적재 목록을 다시 만들므로 재개할 때도 같은 필터를 사용한다.
- Windows에서 crawl 명령에 `--ocr`을 붙이면 이미지 공고의 인식 결과와 출처를 `.ocr.json`에 기록한다. 원본 이미지와 대조하기 전까지 검수 상태로 둔다.
- 같은 전형과 필수·우대 구분 안에서 중복 근거를 합친다. 우대사항 중 누락된 독립 문장은 원문에서 보완한다. `suggested/`의 수정 후보는 원문과 대조한 뒤 승인한다.
- `data/private/it02/report.json`에서 미처리 공고(pending), 분석 대기(waiting), 확인 필요(review), 적재 준비(ready)를 확인한다. 수집 실패는 공고 단위, 파싱 이후는 포지션 단위로 집계한다. 마감과 접수 상태 미확인은 제외한다.
- 분석 결과는 `data/private/it02/`에 있다. 담당자가 원문을 대조한 수정본만 같은 이름으로 하위 `approved/` 폴더에 저장한다. 직접 승인하면 구역 검사와 경력 문구 검토를 생략하므로 특히 누락과 전형 구분을 확인한다. 원문과 포지션 식별자, 근거, 키워드는 다시 검사한다. 파서 오류는 해당 파일의 `.error` 기록을 확인하고 재시도가 필요할 때만 기록을 삭제한다.
- 이어서 수집할 때는 `python -m ingestion.crawl --resume --out data/raw/it02 --limit 10`을 실행한다. 이후 같은 배치로 분석과 검증을 다시 실행한다. 기존 검수본은 덮어쓰지 않는다.
- 임시 검증 뒤 실제 Supabase 저장은 `python -m ingestion.publish_backend --collection it02 --save`로 진행한다. 기존 포지션은 검증만 하며 불일치하면 트랜잭션을 취소한다. 수집 자료와 캐시는 Git 및 Docker 이미지에 포함되지 않으므로 수집한 PC에서 실행한다.

## 첫 실행

### Docker로 챗봇 실행하기

Windows에서는 Docker Desktop을 Linux 컨테이너 모드로 시작한다. OCI 서버에서는 Docker Engine과 Compose 플러그인이 필요하다. 저장소 루트에서 기존 `.env`를 사용한다. 처음 설치할 때만 `.env.example`을 `.env`로 복사해 Supabase 연결 문자열 `DATABASE_URL`을 설정한다. `OPENAI_API_KEY`는 실행 셸의 환경변수나 `.env`에서 읽는다. 키를 생략하면 기본 검색만 가능하다.

```sh
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
```

Windows에서는 위 절차를 `run_docker.cmd`로 실행할 수 있다. 브라우저에서 [CareerChat](http://127.0.0.1:8501)을 연다. 포트가 사용 중이면 기존 시연을 종료하거나 `.env`에 `CAREERCHAT_PORT=8502`를 추가하고 접속 포트도 바꾼다. 코드를 변경하면 빌드 명령을 다시 실행한다. 로그 확인은 `docker compose logs --tail 50 chatbot`, 종료는 `docker compose down`을 사용한다.

이미지에는 로컬 시연 DB, 수집 자료, 인증 정보를 넣지 않는다. 시작할 때 공고 수집이나 임베딩을 실행하지 않는다. Windows OCR은 기존 Windows 환경에서 실행한다. 상태 검사는 Streamlit 응답만 확인한다.

OCI에서는 서버에 별도로 환경변수를 설정한다. 조회용 DB 계정을 권장한다. 기본 포트는 서버 내부에서만 접근할 수 있다. 개인 시연은 PC에서 `ssh -N -L 8502:127.0.0.1:8501 USER@HOST`로 연결한 뒤 http://127.0.0.1:8502 에서 확인한다. USER와 HOST는 교육처가 제공한 값으로 바꾼다. 외부 공개 전에는 교육처의 인증 및 HTTPS 구성을 확인한다. 키가 포함되는 `docker compose config` 출력은 공유하지 않는다.

### A 취업 상담 챗봇 시연

Python 3.12 가상환경에서 `python -m pip install -r requirements-a.txt`를 실행한 뒤 `python -m streamlit run frontend/recommendation.py`로 시작한다. Windows에서 저장소 루트에 .venv가 있다면 run_demo.cmd로도 시작할 수 있다.

- 로컬 시연은 수집 당시 검수한 7개 포지션을 사용한다. DB와 원문, 미리 생성한 벡터는 Git에 포함하지 않는다. A PC에서 로컬 DB를 다시 만들 때는 `python -m ingestion.prototype`을 사용한다.
- Supabase는 현재 접수 중인 데이터만 사용한다. A가 검수한 로컬 자료를 추가하려면 `python -m ingestion.prototype --publish`를 사용한다. 동일 외부 ID는 건너뛰고 실패 시 일괄 롤백한다. 팀원은 별도 데이터를 받아 적재할 필요가 없다.
- 대화 예시로 “네트워크를 공부한 신입이야. 공고 추천해 줘” → “그중 서울만 보여줘” → “두 번째 공고 우대사항은?” → “그럼 자격증은 필수야?”를 차례로 입력한다. 직전 목록의 번호를 사용한다. 새 대화나 설정 변경 시 기록과 조건을 초기화한다.
- `OPENAI_API_KEY`가 있으면 AI 답변이 기본으로 켜진다. 예시 질문 버튼도 실제 대화로 처리한다. 최근 대화와 검색 조건, 조회된 공고 요건을 OpenAI에 전송하며 API 비용이 발생한다. 개인정보를 입력하지 않는다. 설정에서 AI를 끄면 규칙 기반 검색과 공고 원문 확인만 가능하다.
- 통합 화면에서는 `frontend.recommendation.render()`를 호출한다. 세션의 `dialog`에 대화별 조건과 선택 내역이 있고 `turns`에 화면에 표시할 대화가 있다. Supabase에서 한 포지션을 선택하면 B가 사용할 수 있도록 `posting_job_id`를 세션에 둔다. 로컬 ID는 전달하지 않는다.

현재 [v3 함수 명세](examples/career_api_v3/CareerChat_API_v3.md)와 A 담당 공고 적재·검색은 저장소 루트에서 다음과 같이 확인한다.

```sh
python -m pip install -r requirements-a.txt
python -m ingestion.demo
python -m unittest discover -s tests -v
```

데모는 임시 SQLite에 가상 공고를 두 번 넣고 포지션 ID와 조회 결과를 확인한다. 실제 서버에 연결하지 않는다. 입력 JSON을 따로 확인하려면 `python -m ingestion.demo 경로.json`을 쓴다.

### A 담당 개발 DB

1. 빈 PostgreSQL DB에 pgvector를 설치하고 [v3 SQL](database/schema_v3.sql)을 한 번 실행한다. 이미 초기화한 DB는 이 단계를 건너뛴다. 저장소 루트에서 `python -m database.check`로 확인한다. DATABASE_URL 환경변수를 우선하고 없으면 루트의 .env에서 읽는다. 둘 다 없으면 Supabase Session pooler URI와 비밀번호를 로컬에서 입력한다. 비밀번호와 .env를 공유하지 않는다.
2. 단일 포지션 HTML의 경우 `ingestion.page.from_html(html, url, parse_posting)`에 B의 파서를 전달한다. 공개 페이지의 JSON-LD에 JobPosting과 identifier가 있어야 한다. 원격 다운로드와 사이트별 수집기는 별도다. 여러 직무가 나오면 포지션 ID를 직접 대응시켜야 한다.
3. 수집 JSON에 source_site, source_posting_id, source_url, title, company, raw_text와 jobs를 넣는다. 각 job은 source_position_id와 요건별 원문 evidence가 필요하다. 확인한 접수 상태만 is_closed에 기록한다. 예시의 내부 정수 ID는 사용하지 않는다.
4. `python -m ingestion.load 경로.json` 또는 `ingestion.load.save_posting(data)`로 적재한다. 한 공고 단위로 커밋하며 기존 공고의 같은 문서를 다시 적재하면 문단과 요건을 재생성한다. 기존 문단의 임베딩도 재생성이 필요하다. 부분 발췌는 selected_source_position_id를 표시하고 전체 공고와 섞지 않는다.
5. `rag.jobs`에서 search_jobs, get_job_detail, get_skill_stats를 가져온다. 현재는 문자열 검색과 선호 순위 정렬을 제공한다. 검색은 접수 상태가 확인된 공고만, 상세와 통계는 과거·미확인 자료도 포함한다. 통계는 현재 적재된 표본 기준이며 검수된 자료만 사용한다.

### 잡코리아 포지션 한 건 분석

1. `python -m ingestion.jobkorea "포지션을 선택한 잡코리아 URL"`로 수집한다. 현재는 직무·지역이 일치하는 상세표가 있는 공고를 지원한다. 선택한 ID가 보이지 않거나 매칭이 불확실하면 결과를 확인한다.
2. OPENAI_API_KEY는 환경변수를 우선하며 로컬 .env도 지원한다. 기존 DATABASE_URL은 유지한다. LLM 호출, 임베딩 생성, 의미 검색에 API 비용이 발생한다.
3. `python -m ingestion.parse_job data/raw/파일명.json`으로 분석한다. 결과는 data/processed에 저장된다. 원문과 비교해 필수·우대, 전형, 마감 상태를 검수한다.
4. `python -m database.smoke data/processed/파일명.json`으로 임시 검증한다. 검수 후 `python -m ingestion.index_job data/processed/파일명.json`으로 문단과 테스트 질문을 임베딩한다. 벡터는 data/processed에 캐시된다. 같은 명령에 `--save`를 붙이면 새 포지션만 저장하고 검색을 검증한다. 기존의 ingestion.load는 임베딩 없이 적재하며 재적재 시 기존 문단과 벡터를 교체한다.
5. `search_jobs("IT 관련 자격", semantic=True)`는 동일 모델의 벡터가 있는 접수 중 포지션을 대상으로 선호 점수와 코사인 유사도를 적용하고 가장 관련된 근거를 excerpt로 반환한다. semantic 기본값은 False다. 유사도는 합격 확률이 아니다.

### 잡코리아 검색어로 수집

저장소 루트에서 실행한다. 검색 첫 페이지의 공고 번호를 중복 없이 모아 한 번에 최대 `--limit`건씩 처리한다. 기본값은 5건이다.

```powershell
.\.venv\Scripts\python.exe -m ingestion.crawl --keyword "백엔드" --limit 5 --out data/raw/backend
.\.venv\Scripts\python.exe -m ingestion.crawl --resume --limit 5 --out data/raw/backend
.\.venv\Scripts\python.exe -m ingestion.crawl --retry --out data/raw/backend
```

- 새 검색에는 새 출력 폴더를 쓴다. 검색어 대신 `--urls 파일.txt`로 한 줄에 하나씩 공고 링크를 입력하거나 `--html 목록.html`로 저장한 검색 결과에서 링크를 읽을 수 있다. 두 경우 모두 개별 상세 페이지는 네트워크에서 읽는다. positionId가 포함돼도 해당 공고의 전체 포지션을 조사한다.
- `queue.json`에서 done은 추출 완료, review는 검토 필요, failed는 요청 실패, pending은 미처리다. --resume은 pending만, --retry는 failed와 review만 처리한다. 접근 제한 응답을 받으면 수집을 중단한다.
- 최신 상태와 검토 사유는 queue.json에서 확인한다. 직무 매칭 단계까지 진행한 경우 공고별 manifest에 ID와 결과가 기록된다. 별도 상세 본문을 쓰는 단일 직무에 positionId가 없으면 jobHubId를 식별자로 사용한다.
- 회사 홈페이지로 안내하는 카카오스타일 공고는 공식 목록과 상세 제목이 모두 일치해야 본문을 가져온다. 포지션 URL에 공식 상세 링크를 보관한다.
- 근무지 주소에서 시도와 시군구를 추출한다. 복수 지역이 확인되면 한 곳을 임의로 지정하지 않는다. 2070년 1월 1일은 마감일 미정으로 처리한다. 마감일이 없어도 게시 중이며 접수가 시작된 상시·채용 시 마감 공고는 수집 시점에 접수 중으로 기록한다. 게시가 종료되면 재수집하여 상태를 갱신해야 한다.
- 단일 jobHubId 아래에 여러 직무가 별도 표 행으로 명시된 경우 모집 직무명과 대조한다. 각 직무의 식별자는 jobHubId에 직무명 기반 해시를 붙여 만든다. 원본 공고 URL은 공유하며 직무별로 경력과 요건을 분리한다.
- Windows에서 한국어 OCR이 설치되어 있으면 `--ocr`를 추가할 수 있다. 허용된 잡코리아 이미지 경로만 처리하며, 결과는 공고번호.ocr.txt로 저장하고 review 상태를 유지한다. 잘못 읽거나 누락한 문자가 있을 수 있어 원문 대조가 필요하다. 기존 OCR 파일은 덮어쓰지 않는다.
- 결과는 검수용 초안이다. 검색어와 무관한 직무나 마감 공고도 포함될 수 있다. files 목록에서 필요한 파일만 골라 `python -m ingestion.parse_job 파일경로`로 분석한다. 크롤러 자체는 OpenAI와 DB를 호출하지 않는다.

### 여러 포지션 수집

`python -m ingestion.batch "공고 URL 1" "공고 URL 2"`는 같은 공고 번호를 한 번만 읽는다. 단일 공고는 저장한 HTML을 `--html 파일경로`로 지정할 수 있다. 확인한 외부 ID 목록이 있으면 `--catalog 파일경로`를 추가한다. URL, 기업, 공고 번호, 직무명을 검사하며 보조 목록의 ID는 별도 검수 대상이다.

data/raw 아래 공고별 manifest.json에서 html과 catalog 출처, 미확인 ID 수를 확인한다. 기존 입력은 덮어쓰지 않는다. changed-review 또는 review는 수동 확인한다. 분석에는 공고번호_포지션ID.json만 사용한다. 이 단계는 DB나 OpenAI를 호출하지 않는다.

### 이전 v1 연동 예제

Python 3.10 이상에서 저장소 루트의 다음 명령으로 연동 예제를 확인합니다.

```sh
python examples/career_api_v1/contracts.py
```

이 예제는 가상 공고 한 건에 포함된 모집 직무 두 개를 구분합니다. DB나 API 키 없이 실행할 수 있습니다. [함수 명세와 샘플 실행 방법](examples/career_api_v1/README.md)을 참고하세요.

## 협업

| 담당 | 작업 브랜치 | 담당 기능 |
|---|---|---|
| A | `feature/job-recommendation` | 공고 수집과 전처리, 임베딩, 맞춤 검색과 추천 근거 |
| B | `feature/skill-analysis` | 직무기술서 분석, 지원 자격 확인, 부족 역량 진단과 통계 |
| C | `feature/career-roadmap` | MCP와 NCS 자료 조회, 자격증 추천과 개인별 학습 계획 |

A가 추천한 모집 직무의 ID와 사용자 프로필을 B가 받아 분석합니다. C는 분석 결과와 부족한 역량을 바탕으로 준비 순서를 제시합니다. 각 기능은 예시 입력만으로도 따로 테스트할 수 있게 만듭니다.

공통 모듈은 A가 DB와 벡터 검색, B가 LLM 호출, C가 Streamlit 기본 화면을 관리합니다. 각자 담당 기능의 화면을 구현하고 통합 테스트는 함께 진행합니다.

DB 설계와 모듈 간 입출력 형식은 함께 정합니다. 변경할 때는 영향을 받는 함수와 예시 응답을 PR에 적습니다.

1. `git fetch origin --prune`으로 원격 목록을 갱신한 뒤 `git switch feature/job-recommendation`처럼 본인 브랜치로 전환해 변경 내용을 커밋합니다. 이전 브랜치에 로컬 작업이 있다면 먼저 보존하고 새 브랜치로 옮깁니다.
2. `develop`을 대상으로 PR을 열고 테스트 방법과 결과를 남깁니다.
3. A가 변경 내용을 검토하고 통합합니다. 함께 실행을 확인한 버전만 `main`에 반영합니다.

실제 키와 DB 접속 정보는 로컬 환경변수 또는 `.env`에 둡니다. 원본 채용 자료, 사용자 개인정보, DB 백업은 저장소에 올리지 않습니다.
