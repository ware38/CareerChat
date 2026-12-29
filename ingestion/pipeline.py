"""검수 가능한 큐만 처리한다. 기본은 무료 사전 점검, --run은 API 호출."""
import argparse
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from openai import APIError

from agent.parser import PostingParseError, parse_posting
from ingestion.core.common import active_issue, checkpoint, read
from ingestion.jobkorea import to_posting
from ingestion.core.structured import structured, verified_track
from ingestion.core.sections import career_issue, sections, merge_duplicates, restore_preferred
from rag.vectors import bundle, cache_positions, client, model_name
from schemas.posting_extraction import Job


def reconcile(data):
    """요건 이름을 줄이면서 빠지기 쉬운 범위와 대안 조건을 원문대로 남긴다."""
    job, = data["jobs"]
    reqs = job["requirements"]
    raw = data["raw_text"]
    bounds = job.get("experienced_min_years"), job.get("experienced_max_years")
    ranges = list(re.finditer(r"경력\s*[:：]?\s*(\d+)년\s*이상\s*[~～-]\s*(\d+)년\s*이하", raw))
    if len(ranges) == 1 and job.get("career") in ("경력", "신입·경력"):
        match = ranges[0]
        years = tuple(map(int, match.groups()))
        if (bounds == years and "[우대사항]" not in raw[:match.start()]
                and not any(re.search(r"\d+\s*년", r["evidence"]) for r in reqs)):
            reqs.append(dict(kind="required", applies_to="경력", name=f"경력 {years[0]}~{years[1]}년",
                             evidence=match[0], keywords=[]))
    for req in reqs:
        evidence = req["evidence"]
        if any(word in evidence for word in (" 등 ", " 또는 ", " 및 ")):
            req["name"] = evidence
    return data


def analyze(draft, client):
    def parse(raw):
        return parse_posting(raw, client=client)

    data = to_posting(draft, parse)
    job = data["jobs"][0]
    if job["source_position_id"] != data["selected_source_position_id"]:
        raise ValueError("선택한 포지션 ID가 일치하지 않습니다.")
    return reconcile(data)


def compact(text):
    return re.sub(r"[\sㆍ•●▪▶·\-*]", "", text)


def audit(draft, data, *, approved=False):
    raw = draft["raw_text"]
    job, = data["jobs"]
    Job.model_validate({k: job[k] for k in Job.model_fields})
    if any(data.get(k) != v for k, v in draft.items() if k != "position"):
        return ["수집 원문 또는 공고 정보 변경"]
    expected = draft["position"].copy()
    if (approved and expected["employment_type"] == "인턴" and
            re.search(r"채용\s*연계형\s*인턴", raw) and job["employment_type"] == "채용연계형 인턴"):
        expected["employment_type"] = "채용연계형 인턴"
    if any(job.get(k) != v for k, v in expected.items() if v is not None):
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
    if job["career"] == "신입·경력" and not re.search(r"신입|경력\s*[:：]?\s*무관|경력\s*제한\s*없", raw):
        issues.append("신입 지원 가능 여부 확인")
    if "상세내용을 입력하세요" in raw:
        issues.append("미작성 공고 양식")
    if any("우대" in line and re.search(r"법령|법률|보훈|장애인", line)
           and not any(r["kind"] == "preferred" and r["evidence"] in line for r in reqs)
           for line in raw.splitlines()):
        issues.append("별도 우대 문구 확인")
    if re.search(r"신입\s*(?:·|/|및)\s*경력|경력\s*(?:·|/|및)\s*신입", raw) and job["career"] != "신입·경력":
        issues.append("신입·경력 구분 불일치")
    if re.search(r"채용\s*연계형\s*인턴", raw) and job["employment_type"] != "채용연계형 인턴":
        issues.append("인턴 전환 조건 확인")
    if re.search("우대|선호", raw) and not any(r["kind"] == "preferred" for r in reqs):
        issues.append("우대 조건 누락 의심")
    issues.extend(_section_issues(raw, reqs))
    if (career_issue(raw, job) or re.search(r"신입\s*[/·]\s*경력", raw)) and not verified_track(raw, job):
        issues.append("경력 범위 또는 전형별 조건 확인")
    return issues


def _section_issues(raw, reqs):
    """필수·우대 구역에 남은 문구와 구역을 벗어난 근거를 찾는다."""
    issues = []
    covered = set()
    kinds = set()
    for kind, name, text in sections(raw):
        kinds.add(kind)
        body = compact(re.sub(r"\n\d{2}\s*$", "", text))
        remaining = body
        for r in reqs:
            if r["kind"] == kind and r["evidence"] in text and r["evidence"] not in covered:
                part = compact(r["evidence"])
                if part and part in remaining:
                    covered.add(r["evidence"])
                    remaining = remaining.replace(part, "", 1)
        if not body or remaining:
            issues.append(f"{name} 미확인 문구 {remaining[:75]}")
    if any(r["evidence"] not in covered for r in reqs):
        issues.append("구역 밖의 근거 또는 잘못된 분류")
    if "required" not in kinds or ("우대" in raw and "preferred" not in kinds):
        issues.append("조건 구역 경계 불명확")
    return issues


QUERY = "직무 자격요건 및 우대사항"
PROCESSED = Path("data/processed")


def batch_rules(folder, collection, limit):
    """무료 검증을 먼저 수행하고 통과한 신규 포지션만 묶어서 캐시한다."""
    preview = pipeline(folder, collection, limit, False, structured_only=True)
    cache = Path("data/private") / collection
    pending = []
    model = model_name()
    for row in preview:
        if row["status"] != "eligible":
            continue
        target = cache / (Path(row["file"]).stem + ".reviewed.json")
        if (PROCESSED / target.name).exists():
            continue
        raw = read(folder / row["file"])
        data = structured(raw)
        if active_issue(raw) or audit(raw, data):
            raise ValueError("사전 검사 후 원본이 변경됐습니다.")
        pending.append((target, data))
        if len(pending) >= limit:
            break
    cache_positions(pending, QUERY, model)
    return pipeline(folder, collection, limit, True, structured_only=True)


def _prepare_batch(folder, collection, structured_only):
    if structured_only != collection.endswith("_rules"):
        raise ValueError("--structured-only 전용 배치명은 _rules 로 끝나야 합니다.")
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", collection):
        raise ValueError("새 영문 소문자 배치명을 지정하세요.")
    cache = Path("data/private") / collection
    manifest = cache.parent / f"{collection}_review.json"
    queue = read(folder / "queue.json")
    cache.mkdir(parents=True, exist_ok=True)
    PROCESSED.mkdir(parents=True, exist_ok=True)
    origin = cache / "origin.json"
    source = str(folder.resolve())
    if not origin.exists() and (manifest.exists() or any(p.name != "preview.json" for p in cache.iterdir())):
        raise ValueError("기존 데이터가 있는 폴더입니다. 새 배치명을 지정하세요.")
    if origin.exists() and read(origin) != source:
        raise ValueError("다른 수집 폴더에 사용한 배치명입니다.")
    if not origin.exists():
        checkpoint(origin, source)
    return queue, cache, manifest


def _queue_status(folder, item):
    reason = item.get("reason")
    detail = folder / (item["number"] + ".manifest.json")
    if not reason and item["status"] == "review" and detail.exists():
        reason = " / ".join(dict.fromkeys(p["reason"] for p in read(detail)["positions"] if p.get("reason")))
    return dict(number=item["number"], status=item["status"], reason=reason or "")


@dataclass
class _Batch:
    """한 배치에서만 공유하는 수집 경로, 중복 기록과 신규 처리 한도."""
    folder: Path
    cache: Path
    limit: int
    run: bool
    roles: tuple | list
    structured_only: bool
    attempts: int = 0
    seen: set = field(default_factory=set)

    def _reserve(self, row):
        if not self.run or self.attempts >= self.limit:
            row["status"] = "waiting"
            return False
        self.attempts += 1
        return True

    def _extract(self, raw, row, dest):
        """규칙 전용은 원문에서 추출하고, LLM 경로는 승인본·캐시·신규 분석 순으로 확인한다."""
        if self.structured_only:
            data = structured(raw)
            row.update(manual=False, requirements=len(data["jobs"][0]["requirements"]))
            return data
        name = row["file"]
        approved = self.cache / "approved" / name
        parsed = approved if approved.is_file() else self.cache / name
        if not parsed.exists():
            failure = self.cache / (name + ".error")
            if failure.exists():
                row["reason"] = read(failure)
                return None
            if not self._reserve(row):
                return None
            try:
                with client() as api:
                    result = analyze(raw, api)
            except (PostingParseError, ValueError) as exc:
                checkpoint(failure, str(exc)[:140])
                raise
            checkpoint(parsed, result)
        data = read(parsed)
        row["manual"] = parsed == approved
        if row["manual"]:
            return data
        if dest.exists():
            return read(dest)
        original = len(data["jobs"][0]["requirements"])
        data = merge_duplicates(data)
        merged = len(data["jobs"][0]["requirements"])
        data = restore_preferred(data)
        row["merged"] = original - merged
        row["restored"] = len(data["jobs"][0]["requirements"]) - merged
        return data

    def _candidate(self, number, row, dest):
        name = row["file"]
        if not re.fullmatch(re.escape(number) + r"_[A-Za-z0-9_-]+\.json", name):
            raise ValueError("파일명 오류")
        raw = read(self.folder / name)
        key = raw["source_posting_id"], raw["selected_source_position_id"]
        if name != "_".join(key) + ".json" or raw["position"]["source_position_id"] != key[1]:
            raise ValueError("포지션 ID 불일치")
        if key in self.seen or (dest.exists() and not (self.cache / dest.name).exists()):
            row["status"] = "duplicate"
            return None
        self.seen.add(key)
        if (self.roles and not (self.structured_only and dest.exists())
                and not any(word.casefold() in raw["position"]["role"].casefold() for word in self.roles)):
            row["status"] = "off_topic"
        elif issue := active_issue(raw):
            row["status"] = issue
        elif not raw["position"].get("employment_type"):
            row["reason"] = "고용형태 확인 필요"
        else:
            return raw

    def process(self, number, row):
        """한 포지션을 선별·추출·검수하고 저장이 끝난 건만 적재 목록에 돌려준다."""
        name = row["file"]
        dest = PROCESSED / (Path(name).stem + ".reviewed.json")
        raw = self._candidate(number, row, dest)
        if raw is None:
            return
        data = self._extract(raw, row, dest)
        if data is None:
            return
        issues = audit(raw, data, approved=row["manual"])
        if issues:
            row["issues"] = issues
            if self.run and not row["manual"]:
                (self.cache / "suggested").mkdir(exist_ok=True)
                checkpoint(self.cache / "suggested" / name, data)
            return
        if not self.run:
            row["status"] = "eligible"
            return
        if self.structured_only and not dest.exists() and not self._reserve(row):
            return
        if dest.exists() and data != read(dest):
            raise ValueError("기존 검수본과 다름")
        vectors, _ = bundle(data, QUERY, model_name(), self.cache / dest.name)
        if not dest.exists():
            checkpoint(dest, data)
        row["status"] = "ready"
        return dict(file=dest.name, vectors=len(vectors))


def pipeline(folder, collection, limit, run, roles=(), *, structured_only=False):
    queue, cache, manifest = _prepare_batch(folder, collection, structured_only)
    batch = _Batch(folder, cache, limit, run, roles, structured_only)
    if run and not structured_only:
        # 중단 시 이전 실행의 검수 목록으로 잘못 적재하지 않도록 한다.
        checkpoint(manifest, dict(positions=[], count=0, vectors=0))
    report, accepted = [], []
    for item in queue:
        if item["status"] != "done" or not item.get("files"):
            report.append(_queue_status(folder, item))
            continue
        for name in item["files"]:
            row = dict(file=name, status="review")
            report.append(row)
            try:
                result = batch.process(item["number"], row)
                if result:
                    accepted.append(result)
            except APIError as exc:
                row["reason"] = type(exc).__name__
                if getattr(exc, "status_code", None) in (401, 403, 429):
                    raise SystemExit("API 인증 또는 사용량 확인 후 재개하세요.") from None
            except (PostingParseError, ValueError, KeyError, TypeError, OSError) as exc:
                row["reason"] = str(exc)[:140]
            finally:
                if run and (not structured_only or len(report) % 100 == 0):
                    checkpoint(cache / "report.json", report)
    checkpoint(cache / ("report.json" if run else "preview.json"), report)
    if run:
        checkpoint(manifest, dict(positions=accepted, count=len(accepted), query=QUERY,
                                  vectors=sum(x["vectors"] for x in accepted)))
    print(cache, dict(Counter(r["status"] for r in report)), "신규 분석 시도", batch.attempts)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--collection", required=True)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--structured-only", action="store_true",
                        help="전용 _rules 배치에서 원문 규칙만 사용. --run은 통과분만 임베딩")
    parser.add_argument("--role", action="append", default=[], help="직무명에 포함할 단어. 여러 번 지정하면 하나 이상 일치")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit은 1 이상")
    if args.run and args.structured_only and not args.role:
        batch_rules(args.folder, args.collection, args.limit)
    else:
        pipeline(args.folder, args.collection, args.limit, args.run, args.role,
                 structured_only=args.structured_only)
