# CareerChat · OCI 배포 점검

교육처에서 지정한 Linux 서버의 프로젝트 루트에서 실행한다. SSH 사용자, 서버 주소, 프록시는 교육처 설정을 따른다. 로컬 SQLite 미리보기와 수집 원문은 서버에 복사할 필요가 없다.

## 1. 배포할 코드와 설정 확인

팀이 합의한 커밋을 서버에 준비한다. 로컬에만 있는 커밋은 서버에서 자동으로 내려받을 수 없다.

```sh
git rev-parse --short HEAD
git status --short
docker compose version
test -f .env || (umask 077 && cp .env.example .env)
chmod 600 .env
```

서버의 `.env` 또는 교육처가 제공하는 환경변수에 `DATABASE_URL`과 `OPENAI_API_KEY`를 설정한다. DB는 공고·벡터·자격증 점수표·직무 참고 자료를 읽을 수 있는 계정을 사용한다. 기존 벡터의 모델은 `text-embedding-3-small`이다. 호스트 포트는 기본 8501이며 변경하려면 `CAREERCHAT_PORT`를 설정한다. 키와 연결 문자열은 Git, 로그, 화면 캡처에 남기지 않는다.

### 원격 브랜치에 올리기 전 배포본 준비

로컬 저장소에서 아래 명령으로 실행에 필요한 파일만 묶을 수 있다. Git에 등록한 커밋을 사용하므로 미커밋 변경분은 포함되지 않는다. 서버에서는 새 빈 폴더에 압축을 풀고 설정을 준비한다. 압축본에는 Git 이력이 없으므로 커밋은 파일명으로 확인한다. 기존 서비스 교체 시 같은 Compose 프로젝트명과 포트를 사용한다.

```sh
git archive --format=zip --output=careerchat-$(git rev-parse --short HEAD).zip HEAD -- Dockerfile compose.yaml .dockerignore .env.example .streamlit/config.toml requirements-a.txt requirements-c.txt agent database/connection.py database/schema_v3.sql frontend rag schemas docs/OCI.md
```

## 2. 직전 이미지 보관 및 배포

같은 프로젝트 디렉터리와 Compose 프로젝트명을 유지한다. 설정 검사나 빌드가 실패하면 다음 명령으로 넘어가지 않는다.

```sh
docker compose config --quiet
old=$(docker compose ps -q chatbot)
if [ -n "$old" ]; then
  docker image tag "$(docker inspect --format '{{.Image}}' "$old")" careerchat:previous
fi
docker compose build chatbot
docker compose up -d --no-build --wait --wait-timeout 120 chatbot
docker compose ps
addr=$(docker compose port chatbot 8501)
echo "$addr"
curl -fsS "http://$addr/_stcore/health"
```

`ok`는 Streamlit 응답이다. 아래 읽기 전용 검사로 DB 연결과 조회 권한을 확인한다. 숫자는 전체 테이블 기준이며 접수 중 공고 수와 다르다.

```sh
docker compose exec -T chatbot python - <<'PY'
from database.connection import connect
from rag.vectors import model_name

with connect() as db:
    db.execute("SET TRANSACTION READ ONLY")
    db.execute("SET LOCAL search_path = public, extensions")
    for name in ("posting_jobs", "requirements", "certification_scores", "career_reference.skills"):
        print(name, db.execute(f"SELECT count(*) AS n FROM {name}").fetchone()["n"])
    checks = {
        "active certificates": "SELECT count(*) AS n FROM certification_scores WHERE status='active'",
        "job vectors": "SELECT count(*) AS n FROM chunks WHERE embedding_model=%s AND vector_dims(embedding)=1536",
        "reference vectors": "SELECT count(*) AS n FROM career_reference.skills WHERE current_batch AND model=%s AND vector_dims(embedding)=1536",
    }
    for label, query in checks.items():
        params = (model_name(),) if "%s" in query else ()
        count = db.execute(query, params).fetchone()["n"]
        print(label, count)
        if not count:
            raise SystemExit("확인 필요 · " + label)

PY
```

## 3. 발표 PC에서 확인

기본 바인딩은 `127.0.0.1`이다. 교육처의 HTTPS 프록시 주소가 있다면 해당 주소에서 채팅 연결까지 확인한다. SSH 터널을 사용할 경우 아래 예시에서 사용자와 호스트를 바꾸고 마지막 `8501`을 위에서 확인한 호스트 포트에 맞춘다.

```sh
ssh -N -L 127.0.0.1:18081:127.0.0.1:8501 USER@HOST
```

터널을 유지한 채 발표 PC의 [로컬 접속 주소](http://127.0.0.1:18081/)에서 가상 프로필을 입력한다. 저장 기록은 접속 주소와 포트에 따라 분리된다.

- 맞춤 추천 → 지원 조건 분석 → 준비 로드맵을 한 공고로 이어서 실행한다. 추천과 상세 점수 일치, 이미 수행한 작업의 재질문 여부를 확인한다.
- 자격증 일정과 출처를 확인한다. 일정 미확인과 공식 공고 보완 자료는 MCP 실시간 조회 성공과 구분한다.

## 4. 롤백

이번 배포 직전 이미지를 보관한 경우에만 실행한다. 설정도 바꿨다면 기존 설정을 먼저 복원한다. 아래 명령은 앱 컨테이너만 교체한다. 이후 재배포 전에는 소스도 정상 동작했던 커밋으로 맞춘다.

```sh
docker compose -f compose.yaml -f - up -d --no-build --pull never --wait chatbot <<'YAML'
services:
  chatbot:
    image: careerchat:previous
YAML
curl -fsS "http://$(docker compose port chatbot 8501)/_stcore/health"
```
