"""교육용 OCI에서 가상 이력서 시연용 HTTP를 잠시 연다. 발표자 PC에서 실행."""
import argparse
from datetime import datetime, timedelta, timezone
from ipaddress import IPv4Address
from pathlib import Path
import shlex
import subprocess
import time
import urllib.error
import urllib.request


NAME = "careerchat-team-http"
IMAGE = "nginx:stable-alpine"
KST = timezone(timedelta(hours=9))
CONFIG = r"""
map $http_upgrade $cc_connection {
    default upgrade;
    '' close;
}
server {
    listen PORT default_server;
    server_name _;
    access_log off;
    server_tokens off;
    client_max_body_size 20m;
    charset utf-8;
    add_header Cache-Control "no-store" always;
    add_header X-Frame-Options "SAMEORIGIN" always;
    error_page 403 = @blocked;
    location @blocked {
        default_type text/plain;
        return 403 "CareerChat - access pending\nSend this IP to the team admin: $remote_addr\n";
    }
    location / {
        allow 127.0.0.1;
        include /tmp/team.rules;
        deny all;
        proxy_pass http://127.0.0.1:8501;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $cc_connection;
        proxy_read_timeout 3600s;
        proxy_buffering off;
    }
}
"""


def remote(args, script):
    result = subprocess.run([
        "ssh", "-T", "-i", str(args.key), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
        "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10", f"opc@{args.host}", "bash -se",
    ], input=("set -o pipefail\n" + script + "\n").encode(), stdout=subprocess.PIPE)
    if result.returncode:
        raise SystemExit(f"OCI 명령 실패 ({result.returncode}). 위 오류를 확인하세요.")
    return result.stdout.decode().strip()


def ip_rule(value):
    ip = IPv4Address(value)
    if not ip.is_global or ip.is_multicast:
        raise ValueError("팀원 화면에 표시된 공인 IPv4 주소를 사용하세요.")
    return f"allow {ip};"


def stop(args):
    # 이 도구로 생성한 컨테이너와 임시 방화벽 규칙만 정리한다.
    remote(args, f"""
if docker inspect {NAME} >/dev/null 2>&1; then
    test "$(docker inspect -f '{{{{index .Config.Labels "careerchat.team"}}}}' {NAME})" = yes
    port=$(docker inspect -f '{{{{index .Config.Labels "careerchat.port"}}}}' {NAME})
    zone=$(docker inspect -f '{{{{index .Config.Labels "careerchat.zone"}}}}' {NAME})
    docker stop -t 3 {NAME} >/dev/null
    if [ "$zone" != none ] && sudo -n firewall-cmd --zone="$zone" --query-port="$port/tcp" >/dev/null; then
        sudo -n firewall-cmd --zone="$zone" --remove-port="$port/tcp"
    fi
fi""")


def start_port(args, port, rule, ttl):
    # 설정 및 허용 목록은 임시 컨테이너 안에만 둔다. .env는 마운트하지 않는다.
    public = rule == "allow all;"
    timer = f"busybox timeout {ttl} " if ttl is not None else ""
    firewall_timeout = f" --timeout={ttl - 30}" if ttl is not None else ""
    init = f"""set -e
cat >/etc/nginx/conf.d/default.conf <<'CONFIG'
{CONFIG.replace("PORT", str(port))}
CONFIG
echo '{rule}' >/tmp/team.rules
nginx -t
exec {timer}nginx -g 'daemon off;'"""
    remote(args, f"""
zone=none
if systemctl is-active --quiet firewalld; then
    iface=$(ip -4 route show default | awk 'NR==1 {{print $5}}')
    active=$(sudo -n firewall-cmd --get-zone-of-interface="$iface" 2>/dev/null || true)
    if [ -z "$active" ] || [ "$active" = 'no zone' ]; then
        active=$(sudo -n firewall-cmd --get-default-zone)
    fi
    if ! sudo -n firewall-cmd --zone="$active" --query-port={port}/tcp >/dev/null; then
        zone=$active
    fi
fi
docker run -d --rm --name {NAME} --network host --label careerchat.team=yes \
  --label careerchat.port={port} --label "careerchat.zone=$zone" \
  --entrypoint sh {IMAGE} -c {shlex.quote(init)} >/dev/null
""")
    try:
        remote(args, f"""
sleep 1
test "$(docker inspect -f '{{{{.State.Running}}}}' {NAME})" = true
test "$(curl --noproxy '*' -fsS --max-time 5 http://127.0.0.1:{port}/_stcore/health)" = ok
# 별도 루프백 주소로 공개/차단 상태를 확인한다.
status=$(curl --noproxy '*' -sS --interface 127.0.0.2 --max-time 5 -H 'X-Forwarded-For: 127.0.0.1' \
    -w '%{{http_code}}' -o /dev/null http://127.0.0.1:{port}/_stcore/health)
if [ "$status" != {200 if public else 403} ]; then
    echo '접속 정책 검사 실패. 외부 접속을 중단합니다.' >&2
    exit 1
fi
zone=$(docker inspect -f '{{{{index .Config.Labels "careerchat.zone"}}}}' {NAME})
if [ "$zone" != none ]; then
    sudo -n firewall-cmd --zone="$zone" --add-port={port}/tcp{firewall_timeout}
fi""")
        url = f"http://{args.host}:{port}"
        # PC에서 이 서버의 앱만 확인한다. 인증 정보나 프로필은 전송하지 않는다.
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for attempt in range(2):
            try:
                with client.open(url + "/_stcore/health", timeout=5) as response:
                    if response.read(32).strip() == b"ok":
                        return url
            except urllib.error.HTTPError as exc:
                if not public and exc.code == 403 and b"CareerChat - access pending" in exc.read(128):
                    print("SSH와 웹의 접속 IP가 다릅니다. 화면에 나온 IP를 allow로 추가하세요.")
                    return url
            except OSError:
                pass
            if attempt == 0:
                time.sleep(1)
    except BaseException:
        stop(args)
        raise
    stop(args)
    return None


def start(args, *, public=False, ports=(80, 8000)):
    current = remote(args, f"""
if docker inspect {NAME} >/dev/null 2>&1; then
    echo '팀 접속이 이미 실행 중입니다. public, allow 또는 stop을 사용하세요.' >&2
    exit 1
fi
test "$(curl --noproxy '*' -fsS --max-time 5 http://127.0.0.1:8501/_stcore/health)" = ok
echo "${{SSH_CONNECTION%% *}}" """)
    rule = "allow all;" if public else ip_rule(current)
    end = (datetime.now(KST) + timedelta(days=1)).replace(hour=18, minute=0, second=0, microsecond=0)
    for port in ports:
        if remote(args, f"ss -H -lnt 'sport = :{port}'"):
            print(f"{port}번 포트는 다른 서비스가 사용 중입니다.")
            continue
        print(f"OCI {port}번 포트 연결 확인 중...", flush=True)
        ttl = None if public else int((end - datetime.now(KST)).total_seconds())
        url = start_port(args, port, rule, ttl)
        if url:
            if public:
                print(f"전체 공개  {url}/  | 자동 종료 없음. 사용 후 stop으로 종료하세요.")
            else:
                print(f"팀 접속 주소  {url}/\n자동 종료  {end:%Y-%m-%d %H:%M} KST")
            return
    raise SystemExit("외부 연결 실패. 교육처에 OCI TCP 80 또는 8000 인바운드 규칙을 확인하세요.")


def open_public(args):
    print("인터넷에서 누구나 접속해 모델 사용료가 발생할 수 있습니다. 가상 이력서만 사용하세요.")
    port = remote(args, f"""
if docker inspect {NAME} >/dev/null 2>&1; then
    test "$(docker inspect -f '{{{{index .Config.Labels "careerchat.team"}}}}' {NAME})" = yes
    docker inspect -f '{{{{index .Config.Labels "careerchat.port"}}}}' {NAME}
fi""")
    if port and port not in ("80", "8000"):
        raise SystemExit("기존 접속 포트를 확인하세요.")
    if args.no_expiry:
        # 기존 컨테이너의 timeout과 이 도구가 추가한 방화벽 만료를 함께 제거한다.
        if port:
            stop(args)
        start(args, public=True, ports=(int(port),) if port else (80, 8000))
        return
    if not port:
        raise SystemExit("실행 중인 프록시가 없습니다. start 후 public을 실행하세요.")
    remote(args, f"""
docker exec {NAME} sh -ec '
    grep -qxF "allow all;" /tmp/team.rules || echo "allow all;" >>/tmp/team.rules
    nginx -t && nginx -s reload'
for n in 1 2 3 4 5; do
    if [ "$(curl --noproxy '*' -fs --interface 127.0.0.2 --max-time 3 http://127.0.0.1:{port}/_stcore/health)" = ok ]; then
        exit 0
    fi
    sleep 1
done
echo '공개 상태 확인 실패. 접속을 닫으려면 stop을 실행하세요.' >&2
exit 1""")
    print(f"전체 공개  http://{args.host}:{port}/  | 기존 자동 종료 시각 유지")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=IPv4Address)
    parser.add_argument("--key", type=Path, default=Path.home() / "Documents/2026/Winter/education_llm/ssh-key-2026-12-29.key")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("start")
    public = actions.add_parser("public", help="기존 종료 시각을 유지하며 모든 IP에 공개")
    public.add_argument("--no-expiry", action="store_true", help="자동 종료 없이 공개 (프록시만 재시작)")
    actions.add_parser("allow").add_argument("addresses", nargs="+", type=ip_rule)
    actions.add_parser("stop")
    args = parser.parse_args()
    if args.action == "start":
        start(args)
    elif args.action == "public":
        open_public(args)
    elif args.action == "allow":
        rules = "\n".join(dict.fromkeys(args.addresses))
        remote(args, f"""
test "$(docker inspect -f '{{{{index .Config.Labels "careerchat.team"}}}}' {NAME})" = yes
docker exec -i {NAME} sh -ec '
    if grep -qxF "allow all;" /tmp/team.rules; then
        echo "이미 전체 공개 중입니다. IP 제한으로 돌아가려면 stop 후 start를 실행하세요." >&2
        exit 1
    fi
    cat >>/tmp/team.rules && nginx -t && nginx -s reload' <<'RULES'
{rules}
RULES""")
        print("IP 허용 완료. 팀원에게 같은 주소를 새로고침하라고 알려 주세요.")
    else:
        stop(args)
        print("팀 접속을 종료했습니다. 기존 챗봇과 SSH 터널은 유지됩니다.")


if __name__ == "__main__":
    main()
