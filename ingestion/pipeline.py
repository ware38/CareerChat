"""검수 가능한 큐만 처리한다. 기본은 무료 사전 점검, --run은 API 호출."""
import argparse
import json
import re
from collections import Counter
from pathlib import Path

from openai import APIError

from agent.parser import PostingParseError
from ingestion.crawl import checkpoint
from ingestion.index_job import bundle
from ingestion.parse_job import analyze
from ingestion.publish_backend import active_issue, read
from rag.vectors import client, model_name
from schemas.posting_extraction import Job

HEADER = re.compile(
    r"(?m)^[ \t]*[■▶◆●※#\[\s]*(?P<name>(?:공통\s*)?(?:지원\s*자격|(?:자격|필수|필요|지원)\s*(?:요건|조건)|필수\s*사항)"
    r"|우대\s*(?:요건|조건|사항|자격)|(?:담당|주요)\s*업무|복리\s*후생|근무\s*(?:조건|환경)|"
    r"전형\s*(?:절차|과정|방법)|지원\s*(?:및\s*채용\s*절차|방법)|제출\s*서류|유의\s*사항|기타\s*사항)"
    r"[ \t\]:：]*$"
)


def compact(text):
    return re.sub(r"[\sㆍ•●▪▶·\-*]", "", text)


def audit(draft, data, *, approved=False):
    raw = draft["raw_text"]
    job, = data["jobs"]
    Job.model_validate({k: job[k] for k in Job.model_fields})
    if any(data.get(k) != v for k, v in draft.items() if k != "position"):
        return ["수집 원문 또는 공고 정보 변경"]
    if any(job.get(k) != v for k, v in draft["position"].items() if v is not None):
        return ["포지션 정보 변경"]
    issues = []
    if not all((data["company"], job["role"], job["location"], job["career"], draft["position"]["employment_type"])):
        issues.append("기본 정보 누락")
    reqs = job["requirements"]
    evidence = [r["evidence"] for r in reqs]
    if len(set(evidence)) != len(reqs):
        issues.append("같은 근거 반복")
    if any(not e.strip() or e not in raw for e in evidence):
        issues.append("원문 근거 불일치")
    if not any(r["kind"] == "required" for r in reqs):
        issues.append("필수 조건 없음")
    if any(not r["name"].strip() or any(not k.strip() or k.casefold() not in r["evidence"].casefold()
                                       for k in r["keywords"]) for r in reqs):
        issues.append("조건명 또는 키워드 불일치")
    lo, hi = job["experienced_min_years"], job["experienced_max_years"]
    if any(v is not None and v < 0 for v in (lo, hi)) or (lo is not None and hi is not None and lo > hi):
        issues.append("경력 범위 오류")
    if approved:
        return issues
    if re.search("우대|선호", raw) and not any(r["kind"] == "preferred" for r in reqs):
        issues.append("우대 조건 누락 의심")
    headers = list(HEADER.finditer(raw))
    covered = set()
    sections = set()
    for i, h in enumerate(headers):
        name = compact(h["name"])
        if name.startswith("우대"):
            kind = "preferred"
        elif name.endswith(("요건", "조건", "자격", "필수사항")) and not name.startswith("근무"):
            kind = "required"
        else:
            continue
        sections.add(kind)
        end = headers[i+1].start() if i+1 < len(headers) else len(raw)
        body = compact(raw[h.end():end])
        remaining = body
        for r in reqs:
            if r["kind"] == kind:
                part = compact(r["evidence"])
                if part and part in remaining:
                    covered.add(r["evidence"])
                    remaining = remaining.replace(part, "", 1)
        if not body or remaining:
            issues.append(f"{name} 미확인 문구 {remaining[:75]}")
    if set(evidence) - covered:
        issues.append("구역 밖의 근거 또는 잘못된 분류")
    if "required" not in sections or ("우대" in raw and "preferred" not in sections):
        issues.append("조건 구역 경계 불명확")
    if re.search(r"\d+\s*년|신입\s*[/·]\s*경력", raw):
        issues.append("경력 범위 또는 전형별 조건 확인")
    return issues


def pipeline(folder, collection, limit, run):
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", collection) or collection in {"backend","entry","demo","p03"}:
        raise ValueError("새 영문 소문자 배치명을 지정하세요.")
    cache = Path("data/private") / collection
    processed = Path("data/processed")
    manifest = cache.parent / f"{collection}_review.json"
    queue = read(folder / "queue.json")
    cache.mkdir(parents=True, exist_ok=True)
    processed.mkdir(parents=True, exist_ok=True)
    origin = cache / "origin.json"
    source = str(folder.resolve())
    if origin.exists() and read(origin) != source:
        raise ValueError("다른 수집 폴더에 사용한 배치명입니다.")
    if run:
        checkpoint(origin, source)
        # 중단 시 이전 실행의 검수 목록으로 잘못 적재하지 않도록 한다.
        checkpoint(manifest, dict(positions=[], count=0, vectors=0))
    query = "직무 자격요건 및 우대사항"
    report, accepted, seen = [], [], set()
    attempts = 0
    for item in queue:
        if item["status"] != "done" or not item.get("files"):
            reason = item.get("reason")
            detail = folder / (item["number"] + ".manifest.json")
            if not reason and item["status"] == "review" and detail.exists():
                reason = " / ".join(dict.fromkeys(p["reason"] for p in read(detail)["positions"] if p.get("reason")))
            report.append(dict(number=item["number"], status=item["status"], reason=reason or ""))
            continue
        for name in item["files"]:
            row = dict(file=name, status="review")
            report.append(row)
            try:
                if not re.fullmatch(re.escape(item["number"]) + r"_[A-Za-z0-9_-]+\.json", name):
                    raise ValueError("파일명 오류")
                raw = read(folder / name)
                key = raw["source_posting_id"], raw["selected_source_position_id"]
                if name != "_".join(key)+".json" or raw["position"]["source_position_id"] != key[1]:
                    raise ValueError("포지션 ID 불일치")
                dest = processed / (Path(name).stem + ".reviewed.json")
                vector_file = cache / dest.name
                if key in seen or (dest.exists() and not vector_file.exists()):
                    row["status"] = "duplicate"
                    continue
                seen.add(key)
                issue = active_issue(raw)
                if issue:
                    row["status"] = issue
                    continue
                if not raw["position"].get("employment_type"):
                    row["reason"] = "고용형태 확인 필요"
                    continue
                approved = cache / "approved" / name
                parsed = approved if approved.is_file() else cache / name
                failure = cache / (name + ".error")
                if failure.exists() and not parsed.exists():
                    row["reason"] = read(failure)
                    continue
                if not parsed.exists():
                    if not run or attempts >= limit:
                        row["status"] = "waiting"
                        continue
                    attempts += 1
                    try:
                        with client() as api:
                            result = analyze(raw, api)
                    except (PostingParseError, ValueError) as exc:
                        checkpoint(failure, str(exc)[:140])
                        raise
                    checkpoint(parsed, result)
                data = read(parsed)
                row["manual"] = parsed == approved
                issues = audit(raw, data, approved=row["manual"])
                if issues:
                    row["issues"] = issues
                    continue
                if not run:
                    row["status"] = "eligible"
                    continue
                if dest.exists() and data != read(dest):
                    raise ValueError("기존 검수본과 다름")
                vectors, _ = bundle(data, query, model_name(), vector_file)
                if not dest.exists():
                    checkpoint(dest, data)
                accepted.append(dict(file=dest.name, vectors=len(vectors)))
                row["status"] = "ready"
            except APIError as exc:
                row["reason"] = type(exc).__name__
                if getattr(exc, "status_code", None) in (401, 403, 429):
                    raise SystemExit("API 인증 또는 사용량 확인 후 재개하세요.") from None
            except (PostingParseError, ValueError, KeyError, TypeError, OSError) as exc:
                row["reason"] = str(exc)[:140]
            finally:
                if run:
                    checkpoint(cache / "report.json", report)
    checkpoint(cache / ("report.json" if run else "preview.json"), report)
    if run:
        checkpoint(manifest, dict(positions=accepted, count=len(accepted), query=query,
                                  vectors=sum(x["vectors"] for x in accepted)))
    print(cache, dict(Counter(r["status"] for r in report)), "신규 분석 시도", attempts)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--collection", required=True)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit은 1 이상")
    pipeline(args.folder, args.collection, args.limit, args.run)
