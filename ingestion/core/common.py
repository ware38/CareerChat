"""수집과 검수, 적재 단계에서 공통으로 사용하는 파일 처리와 접수 기간 판정."""
import json
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def checkpoint(path, items):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(items,ensure_ascii=False,indent=2),encoding="utf8")
    temp.replace(path)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def active_issue(data):
    today = datetime.now(KST).date()
    if data.get("is_closed") is True or (data.get("deadline") and date.fromisoformat(data["deadline"]) < today):
        return "closed"
    if data.get("application_start") and date.fromisoformat(data["application_start"]) > today:
        return "future"
    if data.get("is_closed") is not False:
        return "unknown"
