"""수집 큐 중복 제거, 요청 재시도 및 동시 실행 방지."""
import json
import os
import time
from collections import Counter
from contextlib import contextmanager
from http.client import IncompleteRead, RemoteDisconnected
from itertools import zip_longest

from ingestion.crawl import checkpoint
from ingestion.jobkorea import JobKorea


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def counts(items):
    return Counter(i["status"] for i in items)


def blocked(items):
    return any(i.get("reason") in ("HTTP 401", "HTTP 403", "HTTP 429")
               or "robots.txt" in i.get("reason", "") for i in items)


class Busy(Exception):
    pass


@contextmanager
def exclusive(folder, wait=False):
    with (folder / "scale.lock").open("a+b") as lock:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (PermissionError, BlockingIOError) as exc:
                if not wait:
                    raise Busy from exc
                items = read(folder / "queue.json") if (folder / "queue.json").exists() else []
                print("다른 수집 작업 실행 중 · 종료 시 이어받기", dict(counts(items)), flush=True)
                time.sleep(60)
        yield


class ScaleClient(JobKorea):
    def _get(self, url):
        try:
            return super()._get(url)
        except (IncompleteRead, RemoteDisconnected, TimeoutError, ConnectionResetError):
            # 절단된 응답은 버리고 기존 요청 간격을 지킨 뒤 한 번만 다시 읽는다.
            time.sleep(5)
            return super()._get(url)


@contextmanager
def awake():
    if os.name != "nt":
        yield
        return
    from ctypes import windll
    set_state = windll.kernel32.SetThreadExecutionState
    if not set_state(0x80000001):
        raise OSError("자동 절전 방지 설정 실패")
    try:
        yield
    finally:
        set_state(0x80000000)


def prepare(folder, groups=()):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "queue.json"
    previous = [r for p in sorted(folder.parent.glob("*/queue.json"))
                if p != path for r in read(p)]
    seen = {r["number"] for r in previous if r["status"] in ("done", "review")}
    items = [r for r in (read(path) if path.exists() else [])
             if r["status"] != "pending" or r["number"] not in seen]
    seen.update(r["number"] for r in items)
    backlog = [r for r in previous if r["status"] == "pending"]
    for row in zip_longest(*groups, backlog):
        for r in row:
            if not r or r["number"] in seen:
                continue
            number = r["number"]
            if not number.isascii() or not number.isdigit():
                raise ValueError("공고 번호 오류")
            items.append(dict(number=number, requested=r["requested"], status="pending"))
            seen.add(number)
    checkpoint(path, items)
    return items
