"""임시 수집 큐로 검수·재개·적재 목록을 검증한다. 외부 API는 호출하지 않는다."""
import unittest
from contextlib import chdir, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ingestion import pipeline as p
from ingestion.core.common import checkpoint, read


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.enterContext(redirect_stdout(StringIO()))
        self.folder = Path("input")
        self.folder.mkdir()
        self.queue = []
        self.enterContext(patch.object(p, "client"))
        self.enterContext(patch.object(p, "model_name", return_value="test"))
        self.parse = self.enterContext(patch.object(p, "analyze", side_effect=lambda raw, api: p.structured(raw)))
        self.cache = self.enterContext(patch.object(p, "cache_positions"))
        self.bundle = self.enterContext(patch.object(p, "bundle", side_effect=self.mock_bundle))

    @staticmethod
    def mock_bundle(data, query, model, path):
        checkpoint(path, {})
        return {r["evidence"]: [] for r in data["jobs"][0]["requirements"]}, []

    def add(self, number, role="데이터 엔지니어", closed=False):
        draft = dict(company="가상기업", source_posting_id=number, selected_source_position_id="a",
                     is_closed=closed, raw_text="자격요건\nㆍ경력 무관\nㆍSQL 사용 가능\n우대사항\nㆍPython 개발 경험",
                     position=dict(source_position_id="a", role=role, location="서울", employment_type="정규직"))
        name = f"{number}_a.json"
        checkpoint(self.folder / name, draft)
        self.queue.append(dict(number=number, status="done", files=[name]))
        checkpoint(self.folder / "queue.json", self.queue)
        return draft

    def test_preview_skips_duplicates_and_filters_without_api_calls(self):
        self.add("1")
        self.queue.append(self.queue[0])
        self.add("2", role="기획자")
        self.add("3", closed=True)
        rows = p.pipeline(self.folder, "demo_rules", 1, False, ["데이터"], structured_only=True)
        self.assertEqual([r["status"] for r in rows], ["eligible", "duplicate", "off_topic", "closed"])
        self.assertEqual(read(Path("data/private/demo_rules/preview.json")), rows)
        self.parse.assert_not_called()
        self.bundle.assert_not_called()

    def test_rules_resume_counts_only_new_positions(self):
        self.add("1")
        self.add("2")
        for expected in (["ready", "waiting"], ["ready", "ready"]):
            rows = p.batch_rules(self.folder, "demo_rules", 1)
            self.assertEqual([r["status"] for r in rows], expected)
            self.assertEqual(len(self.cache.call_args.args[0]), 1)
        manifest = read(Path("data/private/demo_rules_review.json"))
        self.assertEqual([r["file"] for r in manifest["positions"]], ["1_a.reviewed.json", "2_a.reviewed.json"])
        self.assertEqual(manifest["vectors"], 6)

    def test_parse_failure_is_cached_and_manual_approval_takes_priority(self):
        draft = self.add("1")
        self.add("2")
        self.assertEqual(p.pipeline(self.folder, "demo", 1, False)[0]["status"], "waiting")
        self.parse.side_effect = ValueError("분석 실패")
        failed = p.pipeline(self.folder, "demo", 1, True)
        self.assertEqual(failed[0]["reason"], "분석 실패")
        self.assertEqual(failed[1]["status"], "waiting")
        approved = Path("data/private/demo/approved")
        approved.mkdir()
        checkpoint(approved / "1_a.json", p.structured(draft))
        self.parse.side_effect = lambda raw, api: p.structured(raw)
        rows = p.pipeline(self.folder, "demo", 1, True)
        self.assertEqual([r["status"] for r in rows], ["ready", "ready"])
        self.assertTrue(rows[0]["manual"])
        self.assertEqual(self.parse.call_count, 2)

    def test_api_stop_checkpoints_report_and_clears_old_manifest(self):
        self.add("1")
        p.pipeline(self.folder, "demo", 1, True)
        self.add("2")
        error = p.APIError("사용량 초과", request=None, body=None)
        error.status_code = 429
        self.parse.side_effect = error
        with self.assertRaises(SystemExit):
            p.pipeline(self.folder, "demo", 1, True)
        self.assertEqual(read(Path("data/private/demo_review.json"))["count"], 0)
        self.assertEqual(read(Path("data/private/demo/report.json"))[1]["reason"], "APIError")
