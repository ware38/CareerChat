from contextlib import chdir
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from ingestion.crawl import checkpoint, search_queue, exclude_previous
from ingestion.pipeline import audit, batch_rules, pipeline
from ingestion.structured import structured
from ingestion.sections import career_issue, merge_duplicates, restore_preferred, sections
from ingestion.publish_backend import active_issue, batches


def sample():
    position = dict(source_position_id="abc", role="웹 개발", location="서울", employment_type="인턴")
    draft = dict(company="테스트", source_site="jobkorea", source_posting_id="12345",
                 selected_source_position_id="abc", is_closed=False,
                 raw_text="[지원 자격]\n- Git 활용\n[우대 사항]\n- SQL 경험\n- Java 경험\n전형절차\n면접",
                 position=position)
    reqs = [dict(name=text, evidence=text, applies_to="공통", keywords=[text.split()[0]],
                 kind="required" if i == 0 else "preferred")
            for i, text in enumerate(["Git 활용", "SQL 경험", "Java 경험"])]
    result = draft.copy()
    result.pop("position")
    result["jobs"] = [dict(**position, requirements=reqs, career="신입",
                           experienced_min_years=None, experienced_max_years=None)]
    return draft, result


class PipelineTest(unittest.TestCase):
    def test_separate_markers_and_split_label(self):
        for body in ("▶\n경력 3년 이상\n▶\nJava 경험", "·\n경력 3년 이상\n·\nJava 경험",
                     "경력 :\n3년 이상\nJava 경험"):
            draft, _ = sample()
            draft["raw_text"] = "자격요건\n" + body + "\n근무지\n서울"
            data = structured(draft)
            self.assertEqual(audit(draft, data), [])
            job, = data["jobs"]
            self.assertEqual(job["experienced_min_years"], 3)
            self.assertEqual([r["evidence"] for r in job["requirements"]], [body[:body.index("이상")+2].lstrip("▶·\n"), "Java 경험"])

    def test_upper_bound_only_applies_to_experienced(self):
        draft, _ = sample()
        draft["raw_text"] = "자격요건\n신입 또는 경력 5년 이하\nJava 경험"
        data = structured(draft)
        self.assertEqual(audit(draft, data), [])
        job, = data["jobs"]
        self.assertEqual((job["career"], job["experienced_max_years"]), ("신입·경력", 5))
        self.assertEqual(job["requirements"][0]["applies_to"], "경력")

    def test_clear_career_only(self):
        draft, _ = sample()
        for text, expected in (("학력 및 경력 무관", "무관"), ("비서 업무 경력자", "경력")):
            draft["raw_text"] = "지원자격\n" + text
            data = structured(draft)
            self.assertEqual(audit(draft, data), [])
            self.assertEqual(data["jobs"][0]["career"], expected)
        for text in ("신입 또는 비서 업무 경력자", "영업 경력 2년 이상 또는 준하는 경험", "운전 경력자"):
            draft["raw_text"] = "지원자격\n" + text
            with self.assertRaises(ValueError):
                structured(draft)

    def test_wrapped_bullets_preserve_verbatim_evidence(self):
        draft, _ = sample()
        draft["raw_text"] = ("자격요건\nㆍ개발 경력\n3\n년 이상\nㆍ회계 및 인사\n·\n노무 경험\n"
                             "우대사항\nㆍSQL 활용\n복지사항\n점심 제공")
        data = structured(draft)
        self.assertEqual(audit(draft, data), [])
        job, = data["jobs"]
        self.assertEqual(job["experienced_min_years"], 3)
        self.assertEqual([r["evidence"] for r in job["requirements"]],
                         ["개발 경력\n3\n년 이상", "회계 및 인사\n·\n노무 경험", "SQL 활용"])
        draft["raw_text"] = "자격요건\nㆍ경력\n3\n년 이상\nㆍPython\n우\n대"
        with self.assertRaises(ValueError):
            structured(draft)

    def test_preferred_duration_and_education_are_not_required_experience(self):
        draft, _ = sample()
        for value in ["경력무관", "경력 2년이상 5년이하", "경력 : 경력2년↑~5년↓"]:
            draft["raw_text"] = f"자격요건\nㆍ학력 : 4년제 학사 졸업 이상\nㆍ{value}\n우대사항\nㆍ유관업무 경력자 (1년)"
            data = structured(draft)
            self.assertEqual(audit(draft, data), [])
            job, = data["jobs"]
            self.assertEqual((job["experienced_min_years"], job["experienced_max_years"]),
                             (None, None) if value == "경력무관" else (2, 5))
            self.assertEqual(job["requirements"][-1]["kind"], "preferred")
        draft["raw_text"] = "자격요건\n경력무관\n대졸 3년 이상 실무 경험\n우대사항\nSQL 경험"
        self.assertTrue(audit(draft, structured(draft)))

    @patch("ingestion.pipeline.client")
    @patch("ingestion.pipeline.embed")
    def test_batched_rules_reuse(self, embed, client):
        import json
        def vectors(texts, model, api):
            return [[float(i+1)] + [0.] * 1535 for i in range(len(texts))]
        embed.side_effect = vectors
        with TemporaryDirectory() as tmp, chdir(tmp):
            folder = Path.cwd()
            queue = []
            for number in ["12345", "12346"]:
                draft, _ = sample()
                draft.update(source_posting_id=number, raw_text="자격요건\n신입·경력\nGit 활용")
                name = f"{number}_abc.json"
                checkpoint(folder / name, draft)
                queue.append(dict(number=number, status="done", files=[name]))
            checkpoint(folder / "queue.json", queue)
            for _ in range(2):
                result = batch_rules(folder, "demo_rules", 2)
                self.assertEqual([row["status"] for row in result], ["ready", "ready"])
            embed.assert_called_once()
            self.assertEqual(len(embed.call_args.args[0]), 3)
            obj = json.loads(Path("data/private/demo_rules/12346_abc.reviewed.json").read_text())
            self.assertEqual(obj["vectors"]["Git 활용"][0], 2.)
            self.assertEqual(obj["query_vector"][0], 3.)

    def test_structured_tracks(self):
        draft, _ = sample()
        for value, career, years in [
            ("경력 : 경력무관", "무관", None), ("신입", "신입", None),
            ("경력 : 경력3년↑", "경력", 3), ("영업 경력 5년 이상", "경력", 5),
        ]:
            draft["raw_text"] = f"자격요건\nㆍ{value}\nㆍ엑셀 활용\n우대사항\nㆍSQLD 보유자"
            data = structured(draft)
            self.assertEqual(audit(draft, data), [])
            job, = data["jobs"]
            self.assertEqual((job["career"], job["experienced_min_years"]), (career, years))
            self.assertEqual(job["requirements"][1]["keywords"], ["엑셀"])
            self.assertEqual(job["requirements"][2]["keywords"], ["SQLD"])

    def test_structured_rejects_ambiguous(self):
        draft, _ = sample()
        for text in ["신입·경력2년↑", "경력 3~5년 이상", "경력 1.5년 이상", "신입\n경력",
                     "경력 5~2년", "경력 3년 미만", "신입/경력 3년↑\nSQL 5년 이상",
                     "신입/경력\n경력자만 지원", "경력무관\n신입/경력",
                     "신입\n엑셀 우대", "신입\n우대사항\n근무 조건 및 환경",
                     "신입\n우대사항\nSQL 필수", "신입\n자격요건\n경력", "신입\n○명"]:
            draft["raw_text"] = "자격요건\n" + text
            with self.subTest(text=text), self.assertRaises(ValueError):
                structured(draft)

    def test_explicit_bounds_and_mixed_scope(self):
        draft, _ = sample()
        for text, career, lo, hi, scope in [
            ("신입·경력", "신입·경력", None, None, "공통"),
            ("경력 : 신입/경력 2년↑", "신입·경력", 2, None, "경력"),
            ("신입 또는 경력(3~5년)", "신입·경력", 3, 5, "경력"),
            ("개발 경력 3년 이상 ~ 7년 이하", "경력", 3, 7, "공통"),
            ("경력 : 1~3년", "경력", 1, 3, "공통"),
            ("경력 3년 이하", "경력", None, 3, "공통"),
        ]:
            with self.subTest(text=text):
                draft["raw_text"] = f"자격요건\nㆍ{text}\nㆍSQL 활용\n우대사항\nㆍGit 사용"
                data = structured(draft)
                job, = data["jobs"]
                self.assertEqual(audit(draft, data), [])
                self.assertEqual((job["career"], job["experienced_min_years"],
                                  job["experienced_max_years"]), (career, lo, hi))
                req = job["requirements"][0]
                self.assertEqual((req["applies_to"], req["evidence"]), (scope, text))
                job["experienced_max_years"] = 99
                self.assertTrue(audit(draft, data))

    @patch("ingestion.pipeline.bundle")
    @patch("ingestion.pipeline.analyze")
    def test_rules_preview_and_limit(self, analyze, bundle):
        with TemporaryDirectory() as tmp, chdir(tmp):
            folder = Path.cwd()
            queue = []
            for number in ["12345", "12346", "12347"]:
                draft, _ = sample()
                draft.update(source_posting_id=number, raw_text="자격요건\n경력무관\nGit 활용")
                name = f"{number}_abc.json"
                queue.append(dict(number=number, status="done", files=[name]))
                checkpoint(folder / name, draft)
            checkpoint(folder / "queue.json", queue)
            (folder / "data/processed").mkdir(parents=True)
            checkpoint(folder / "data/processed/12347_abc.reviewed.json", draft)
            def run(save):
                return [r["status"] for r in pipeline(folder, "test_rules", 1, save, structured_only=True)]
            self.assertEqual(run(False), ["eligible", "eligible", "duplicate"])
            bundle.assert_not_called()
            bundle.return_value = ({}, [])
            self.assertEqual(run(True), ["ready", "waiting", "duplicate"])
            bundle.assert_called_once()
            analyze.assert_not_called()

    def test_exclude_across_queues(self):
        with TemporaryDirectory() as tmp:
            folders = [Path(tmp) / name for name in ("one", "two")]
            for folder, items in zip(folders, [[("1", "done"), ("2", "pending")],
                                                [("3", "review"), ("4", "failed")]]):
                folder.mkdir()
                checkpoint(folder / "queue.json", [dict(number=n, status=s) for n, s in items])
            rows = [dict(number=n) for n in "12345"]
            self.assertEqual([r["number"] for r in exclude_previous(rows, folders)], list("245"))

    @patch("ingestion.publish_backend.batch")
    def test_active_batches(self, batch):
        valid = (dict(is_closed=False), {}, [])
        excluded = [dict(is_closed=True), {}, dict(is_closed=False, deadline="2000-01-01"),
                    dict(is_closed=False, application_start="2099-01-01")]
        batch.return_value = {("site", str(i)): (d, {}, []) for i, d in enumerate(excluded)}
        with self.assertRaisesRegex(ValueError, "접수 중"):
            batches("m", ["one"], active_only=True)
        batch.return_value[("site", "ok")] = valid
        self.assertEqual(batches("m", ["one"], active_only=True), {("site", "ok"): valid})
        self.assertEqual(len(batches("m", ["one"])), 5)

    @patch("ingestion.publish_backend.batch")
    def test_batch_overlap(self, batch):
        batch.side_effect = [{"a": 1}, {"b": 2}, {"a": 1}, {"a": 3}]
        self.assertEqual(batches("m", ["one", "one", "two"]), {"a": 1, "b": 2})
        with self.assertRaisesRegex(ValueError, "포지션 중복"):
            batches("m", ["one", "two"])

    def test_bilingual_and_informal(self):
        for required, preferred in [("이런 분과 함께하고 싶어요", "이런 분이라면 더욱 환영해요"),
                                    ("REQUIREMENTS · 지원 자격", "PREFERRED · 우대 사항"),
                                    ("필수 역량", "우대 역량")]:
            result = list(sections(f"{required}\nGit\n{preferred}\nJava\n전형 절차\n면접"))
            self.assertEqual([(k, s.strip()) for k, _, s in result],
                             [("required", "Git"), ("preferred", "Java")])
        self.assertFalse(list(sections("자격요건 및 우대사항\n여러 직무")))

    def test_inline(self):
        for text in ["자격요건 ㆍ Git 우대사항 ㆍ SQL", "[자격요건] Git [우대사항] SQL"]:
            self.assertEqual([k for k, _, _ in sections(text)], ["required", "preferred"])

    def test_restoration_retains_explicit_evidence(self):
        draft, data = sample()
        data["jobs"][0]["requirements"].pop()
        fixed = restore_preferred(data)
        self.assertFalse(audit(draft, fixed))
        self.assertEqual(fixed["jobs"][0]["requirements"][-1]["keywords"], ["Java"])
        for obj in (draft, data):
            obj["raw_text"] = obj["raw_text"].replace("Java 경험", "경력직 Java 경험")
        self.assertTrue(audit(draft, restore_preferred(data)))

    def test_merge_preserves_categories(self):
        _, data = sample()
        reqs = data["jobs"][0]["requirements"]
        reqs.extend([dict(reqs[0], keywords=["활용"]), dict(reqs[0], kind="preferred")])
        merged = merge_duplicates(data)["jobs"][0]["requirements"]
        self.assertEqual(len(merged), 4)
        self.assertEqual(merged[0]["keywords"], ["Git", "활용"])

    def test_precise_years_only(self):
        _, data = sample()
        job = data["jobs"][0]
        job.update(career="경력", experienced_min_years=3)
        job["requirements"][0]["evidence"] = "DB 운영 경력 3년 이상"
        self.assertFalse(career_issue("2026년 DB 운영 경력 3년 이상", job))
        self.assertTrue(career_issue("총 5년 이상 DB 운영 경력 3년 이상", job))
        job["experienced_min_years"] = 2
        self.assertTrue(career_issue("DB 운영 경력 3년 이상", job))

    def test_interleave(self):
        api = Mock()
        api.search.side_effect = ["".join(f'<a href="/Recruit/GI_Read/{n}">job</a>' for n in seq)
                                  for seq in [(11, 12), (21, 11)]]
        result = search_queue(api, ["DBA", "인턴", "DBA"])
        self.assertEqual([r["number"] for r in result], ["11", "21", "12"])

    def test_dates(self):
        self.assertEqual(active_issue(dict(is_closed=False, deadline="2000-01-01")), "closed")
        self.assertEqual(active_issue(dict(is_closed=False, application_start="2099-01-01")), "future")
        self.assertEqual(active_issue({}), "unknown")

    def test_partial_omission(self):
        draft, data = sample()
        self.assertEqual(audit(draft, data), [])
        data["jobs"][0]["requirements"].pop()
        self.assertIn("Java", str(audit(draft, data)))

    def test_mixed_track_requires_entry_evidence(self):
        draft, data = sample()
        data["jobs"][0]["career"] = "신입·경력"
        for obj in (draft, data):
            obj["raw_text"] += "\n경력에 따라 연봉 협의"
        self.assertIn("신입 지원 가능 여부 확인", audit(draft, data))
        for obj in (draft, data):
            obj["raw_text"] += "\n신입 가능"
        self.assertNotIn("신입 지원 가능 여부 확인", audit(draft, data))

    def test_wrong_section_and_bad_evidence(self):
        draft, data = sample()
        req = data["jobs"][0]["requirements"][1]
        req["kind"] = "required"
        self.assertTrue(audit(draft, data))
        req["evidence"] = "원문에 없는 조건"
        self.assertTrue(audit(draft, data, approved=True))

    @patch("ingestion.pipeline.bundle")
    @patch("ingestion.pipeline.analyze")
    @patch("ingestion.pipeline.client")
    def test_resume(self, client, analyze, bundle):
        draft, parsed = sample()
        analyze.return_value = parsed
        def cache(data, query, model, path):
            path.touch()
            return {r["evidence"]: [] for r in data["jobs"][0]["requirements"]}, []
        bundle.side_effect = cache
        with TemporaryDirectory() as tmp:
            with chdir(tmp):
                folder = Path.cwd()
                item = dict(number="12345", status="done", files=["12345_abc.json"])
                checkpoint(folder / "queue.json", [item, item])
                checkpoint(folder / "12345_abc.json", draft)
                self.assertEqual(pipeline(folder, "test1", 1, False)[0]["status"], "waiting")
                client.assert_not_called()
                for _ in range(2):
                    rows = pipeline(folder, "test1", 1, True)
                    self.assertEqual([r["status"] for r in rows], ["ready", "duplicate"])
                analyze.assert_called_once()
