# CareerChat · OCI 배포 점검

교육처의 배포 교안 40~52쪽을 따라갈 때는 아래 **Docker Hub 배포**를 사용한다. 기존 실습용 `~/app`과 로컬 개발용 `compose.yaml`은 그대로 둔다. CareerChat은 Streamlit 컨테이너 한 개와 기존 Supabase를 사용한다.

## Docker Hub 배포

### 1. Windows PowerShell에서 배정된 VM 확인

CareerChat의 Dockerfile이 있는 폴더에서 시작한다. 개인 키는 PC에만 둔다. 처음 접속할 때 서버 지문을 교육처에서 확인한 값과 대조한다. 다른 서버의 지문이 보이거나 기존 지문이 바뀌면 진행을 멈춘다.

```powershell
$key = Join-Path $HOME 'Documents\2026\Winter\education_llm\ssh-key-2026-12-29.key'
$ip = (Read-Host 'OCI 공인 IP').Trim()
$vm = "opc@$ip"
ssh -o IdentitiesOnly=yes -o ConnectTimeout=10 -i $key $vm 'whoami; uname -m; head -n 2 /etc/os-release; docker --version; docker compose version; docker ps --format {{.Ports}}'
```

`aarch64`는 ARM64다. Docker나 Compose가 없으면 OS를 확인하고 교안 49쪽의 교육처 설치 절차를 먼저 진행한다. 예제가 이미 80번 포트를 쓰고 있어도 기본 설정으로 함께 실행할 수 있다.

### 2. Windows PowerShell에서 멀티 아키텍처 이미지 준비

Docker Hub에서 본인 계정 아래에 `careerchat` 비공개 저장소를 먼저 준비한다. Docker Desktop을 실행하고 프로젝트 폴더에서 아래 명령을 한 줄씩 실행한다. 실패하면 그 단계에서 멈춘다. 팀에서 배포할 코드와 현재 작업 폴더가 같은지 확인한다. 빌드 대상은 현재 폴더이며 태그는 Git 커밋을 구분하는 용도다.

```powershell
git status --short
$hub = (Read-Host 'Docker Hub ID').Trim()
$tag = git rev-parse --short HEAD
$image = "${hub}/careerchat:${tag}"
docker login -u $hub
docker buildx ls
```

`multiarch`가 없으면 최초 한 번 `docker buildx create --name multiarch --driver docker-container --bootstrap`을 실행한다.

```powershell
docker buildx build --builder multiarch --platform linux/amd64,linux/arm64 -t $image --push .
docker buildx imagetools inspect $image
```

이미지에 `linux/arm64`가 포함됐는지 확인한다. 코드와 이미지에 비밀번호, API 키, DB 접속 문자열을 넣지 않는다.

### 3. PowerShell에서 배포 파일 전송

아래 명령은 실습 예제와 분리된 전용 폴더에 Compose 파일만 전송한다. 로컬 개발용 `.env`와 실습용 `.env`는 복사하지 않는다.

```powershell
ssh -i $key $vm 'umask 077 && mkdir -p ~/careerchat && chmod 700 ~/careerchat'
scp -i $key .\docker-compose.prod.yml "${vm}:~/careerchat/"
```

### 4. 배포 전용 계정과 최초 실행

처음 배포할 때만 Windows에서 프로젝트의 `.env`와 `OPENAI_API_KEY` 환경변수를 준비한다. 아래 `--create` 명령은 Supabase에 `career_oci` 로그인과 11개 테이블의 조회용 RLS 정책을 만든다. 등록된 계정의 비밀번호는 바꾸지 않는다. 생성한 로컬 `.env.oci`에는 새 접속 주소, OpenAI 키, Docker Hub ID와 태그가 들어간다. Git과 Docker 빌드에서 제외되며 내용은 공유하지 않는다.

```powershell
.\.venv\Scripts\python.exe -m database.prepare_oci --create $image
```

`OCI PASS`가 나온 뒤에만 다음을 실행한다. 검증 도중 연결이 끊기면 같은 명령으로 다시 점검한다. 기존 서버 설정이 있으면 파일 전송을 중지한다.

```powershell
ssh -i $key $vm 'cd ~/careerchat && chmod 700 . && test -f docker-compose.prod.yml && test ! -e .env'
if ($LASTEXITCODE -eq 0) {
    scp -i $key .\.env.oci "${vm}:~/careerchat/.env"
} else {
    Write-Warning '서버 연결, 기존 .env 또는 Compose 파일을 확인하세요. 전송하지 않았습니다.'
}
```

SSH로 접속한 OCI 셸에서 계속한다. 기존에 받은 이미지와 같은 태그이면 다시 받을 필요가 없다. 이미지가 없으면 비공개 저장소에 로그인한 후 `docker compose -f docker-compose.prod.yml pull`로 내려받는다.

```sh
cd ~/careerchat
chmod 600 .env
docker compose -f docker-compose.prod.yml config --quiet
docker compose -f docker-compose.prod.yml up -d --no-build --pull never --wait --wait-timeout 120
docker compose -f docker-compose.prod.yml ps
curl -fsS --max-time 5 http://127.0.0.1:8501/_stcore/health
```

`ok`는 Streamlit이 응답했다는 뜻이다. 아래 DB 점검과 실제 추천 질문으로 DB와 모델 호출도 확인한다. 새 버전 배포나 롤백은 서버 `.env`의 `CAREERCHAT_TAG`만 해당 태그로 바꾸고 `pull`과 `up`을 실행한다. 계정을 다시 생성할 필요가 없다.

### 5. 발표 PC에서 접속

OCI 셸에서 `exit`로 돌아온 뒤 같은 PowerShell 창에서 터널을 연다. 창을 유지하고 [발표 PC에서 접속](http://127.0.0.1:18081/)해 본다. 이 주소는 기존 개발용 18080과 구분된다.

```powershell
ssh -i $key -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18081:127.0.0.1:8501 $vm
```

기본값은 VM 내부 `127.0.0.1:8501`이다. 이 방식에서는 웹 포트를 인터넷에 열 필요가 없다.

### 6. 선택 사항 · 팀원과 가상 이력서로 HTTP 시연

기존 SSH 터널과 챗봇은 그대로 둔다. HTTP는 전송 내용을 암호화하지 않으며 한 공인 IP를 공유하는 사람은 함께 접근할 수 있다. 가상 이력서와 시연용 질문만 사용한다. 이력서 원본, 개인정보, API 키를 입력하지 않는다.

발표자 PC의 새 PowerShell에서 프로젝트 폴더로 이동한다. 아래 `$ip`에는 앞서 접속한 OCI 공인 IPv4 주소를 지정한다. SSH 키 경로가 기본값과 다르면 `$ip` 앞에 `--key $key`를 추가한다.

```powershell
$ip = (Read-Host 'OCI 공인 IP').Trim()
.\.venv\Scripts\python.exe .\deploy\team_http.py $ip start
```

임시 Nginx 컨테이너가 발표자의 SSH 접속 IP를 허용하고 다른 주소의 차단을 검사한다. 호스트의 80번을 먼저 시도하고 사용 중이거나 외부에서 닿지 않으면 8000번을 시도한다. 교육처 OCI 인바운드 규칙은 변경하지 않는다. 둘 다 실패하면 교육처에 해당 포트 허용 여부를 확인한다.

출력된 주소를 팀원에게 전달한다. 접속 대기 화면의 IP를 팀원에게 받은 뒤 발표자가 한 명씩 허용한다. 네트워크를 바꿨다면 새 IP가 필요할 수 있다. 기존 허용 목록을 비우려면 종료한 뒤 다시 시작한다.

```powershell
$peer = (Read-Host '팀원 화면에 표시된 IPv4').Trim()
.\.venv\Scripts\python.exe .\deploy\team_http.py $ip allow $peer
```

### 7. 선택 사항 · IP 등록 없이 전체 공개

인터넷에서 주소에 접근 가능한 누구나 유료 모델을 호출할 수 있다. 가상 이력서로만 시연하고 종료 후에는 외부 접속을 닫는다. 다음 중 원하는 명령 하나를 사용한다.

```powershell
# 기존 프록시와 종료 시각을 유지하고 모든 IP를 허용한다.
.\.venv\Scripts\python.exe .\deploy\team_http.py $ip public

# 자동 종료 없이 공개한다. 기존 프록시가 있다면 같은 포트에서 프록시만 다시 시작한다.
.\.venv\Scripts\python.exe .\deploy\team_http.py $ip public --no-expiry
```

`start`로 설정한 기본 종료 시각은 실행 다음 날 한국 시간 18시경이다. `--no-expiry`는 종료 타이머 없이 실행되며, VM을 재부팅하면 프록시가 자동으로 시작되지는 않는다. 기존 OCI 인바운드 설정은 변경하지 않는다. IP 제한 모드로 복귀하려면 `stop` 후 `start`를 실행한다.

### 8. 시연 종료

아래 명령은 외부 프록시를 종료하고 도구가 추가한 런타임 방화벽 규칙을 정리한다. 앱과 SSH 터널은 유지된다. 프록시가 비정상 종료되면 임시 방화벽 규칙은 만료 또는 방화벽 재시작 시까지 남을 수 있다.

```powershell
.\.venv\Scripts\python.exe .\deploy\team_http.py $ip stop
```

## 대안 · 서버에서 직접 빌드

위 Docker Hub 방식으로 배포했다면 이 절은 건너뛴다. 교육처에서 지정한 Linux 서버의 프로젝트 루트에서 실행한다. 로컬 SQLite 미리보기와 수집 원문은 서버에 복사할 필요가 없다.

### 1. 배포할 코드와 설정 확인

팀이 합의한 커밋을 서버에 준비한다. 로컬에만 있는 커밋은 서버에서 자동으로 내려받을 수 없다.

```sh
git rev-parse --short HEAD
git status --short
docker compose version
test -f .env || (umask 077 && cp .env.example .env)
chmod 600 .env
```

서버의 `.env` 또는 교육처가 제공하는 환경변수에 `DATABASE_URL`과 `OPENAI_API_KEY`를 설정한다. DB는 공고·벡터·자격증 점수표·직무 참고 자료를 읽을 수 있는 계정을 사용한다. 기존 벡터의 모델은 `text-embedding-3-small`이다. 호스트 포트는 기본 8501이며 변경하려면 `CAREERCHAT_PORT`를 설정한다. 키와 연결 문자열은 Git, 로그, 화면 캡처에 남기지 않는다.

#### 원격 브랜치에 올리기 전 배포본 준비

로컬 저장소에서 아래 명령으로 실행에 필요한 파일만 묶을 수 있다. Git에 등록한 커밋을 사용하므로 미커밋 변경분은 포함되지 않는다. 서버에서는 새 빈 폴더에 압축을 풀고 설정을 준비한다. 압축본에는 Git 이력이 없으므로 커밋은 파일명으로 확인한다. 기존 서비스 교체 시 같은 Compose 프로젝트명과 포트를 사용한다.

```sh
git archive --format=zip --output=careerchat-$(git rev-parse --short HEAD).zip HEAD -- Dockerfile compose.yaml .dockerignore .env.example .streamlit/config.toml requirements-a.txt requirements-c.txt agent database/connection.py database/schema_v3.sql frontend rag schemas docs/OCI.md
```

### 2. 직전 이미지 보관 및 배포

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

## 두 방식 공통 · DB 점검

OCI 셸의 해당 배포 폴더에서 실행한다. Docker Hub 방식은 먼저 `export COMPOSE_FILE=docker-compose.prod.yml`을 실행한다. 아래 읽기 전용 검사로 DB 연결과 조회 권한을 확인한다. 숫자는 전체 테이블 기준이며 접수 중 공고 수와 다르다.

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

## 발표 PC에서 확인

기본 바인딩은 `127.0.0.1`이다. 교육처의 HTTPS 프록시 주소가 있다면 해당 주소에서 채팅 연결까지 확인한다. 5단계에서 터널을 열었다면 그대로 사용한다. 다른 SSH 설정을 사용하는 경우 아래 예시에서 사용자와 호스트를 바꾸고 마지막 `8501`을 위에서 확인한 호스트 포트에 맞춘다.

```sh
ssh -N -L 127.0.0.1:18081:127.0.0.1:8501 USER@HOST
```

터널을 유지한 채 발표 PC의 [로컬 접속 주소](http://127.0.0.1:18081/)에서 가상 프로필을 입력한다. 저장 기록은 접속 주소와 포트에 따라 분리된다.

- 맞춤 추천 → 지원 조건 분석 → 준비 로드맵을 한 공고로 이어서 실행한다. 추천과 상세 점수 일치, 이미 수행한 작업의 재질문 여부를 확인한다.
- 자격증 일정과 출처를 확인한다. 일정 미확인과 공식 공고 보완 자료는 MCP 실시간 조회 성공과 구분한다.

## 서버 직접 빌드 방식의 롤백

이번 배포 직전 이미지를 보관한 경우에만 실행한다. 설정도 바꿨다면 기존 설정을 먼저 복원한다. 아래 명령은 앱 컨테이너만 교체한다. 이후 재배포 전에는 소스도 정상 동작했던 커밋으로 맞춘다.

```sh
docker compose -f compose.yaml -f - up -d --no-build --pull never --wait chatbot <<'YAML'
services:
  chatbot:
    image: careerchat:previous
YAML
curl -fsS "http://$(docker compose port chatbot 8501)/_stcore/health"
```
