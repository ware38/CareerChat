from contextlib import chdir
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from ingestion.crawl import checkpoint, search_queue
from ingestion.pipeline import audit, pipeline
from ingestion.publish_backend import active_issue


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
