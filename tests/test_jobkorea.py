import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from ingestion.batch import collect
import json
from types import SimpleNamespace
from unittest.mock import Mock
from ingestion.parse_job import analyze, reconcile
from datetime import datetime

from ingestion.jobkorea import identify, prepare, to_posting, KST


class JobKoreaTest(unittest.TestCase):
    def setUp(self):
        self.page = dict(number="123", selected="abc", company="예시", title="공개채용",
                         positions={"abc": {"positionTitle": "개발(서울)",
                                            "overview": {"employmentTypes": ["PERMANENT"]}}},
                         rows=[["개발", "서버", "SQL 필수", "서울"], ["개발", "서버", "Java 필수", "부산"]],
                         period={"from": "2026-12-01T00:00:00+09:00", "to": "2027-01-10T01:00:00+09:00"},
                         status="POSTING")

    def test_url(self):
        self.assertEqual(identify("https://www.jobkorea.co.kr/Recruit/GI_Read/123?sc=1&positionId=abc"),
                         ("123", "abc"))
        with self.assertRaises(ValueError):
            identify("https://example.org/Recruit/GI_Read/123")

    def test_batch(self):
        page = dict(self.page, count=2, titles=["개발(서울)", "개발(부산)"])
        page["positions"]["abc"]["positionId"] = "abc"
        catalog = dict(source_site="jobkorea", source_posting_id="123", company="예시",
                       jobs=[dict(source_position_id="def", position_title="개발(부산)",
                                  source_url="https://www.jobkorea.co.kr/Recruit/GI_Read/123?positionId=def")])
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(collect(page, root)["missing_ids"], 1)
            rows = collect(page, root, catalog)["positions"]
            self.assertEqual([r["status"] for r in rows], ["unchanged", "created"])
            self.assertEqual(rows[1]["source"], "catalog")
            saved = (root / "123_abc.json").read_bytes()
            page["title"] = "새 공고명"
            self.assertEqual(collect(page, root)["positions"][0]["status"], "changed-review")
            self.assertEqual((root / "123_abc.json").read_bytes(), saved)
            with self.assertRaises(ValueError):
                collect(page, root, dict(catalog, company="다른 기업"))

    def test_select(self):
        draft = prepare(self.page, now=datetime(2026, 12, 23, tzinfo=KST))
        self.assertFalse(draft["is_closed"])
        self.assertNotIn("Java", draft["raw_text"])
        self.assertTrue(prepare(self.page, now=datetime(2027, 1, 11, tzinfo=KST))["is_closed"])
        parsed = to_posting(draft, lambda text: {"jobs": [{"requirements": [{"evidence": "SQL 필수"}]}]})
        self.assertEqual(parsed["jobs"][0]["source_position_id"], "abc")
        with self.assertRaises(ValueError):
            to_posting(draft, lambda text: {"jobs": [{"requirements": [{"evidence": "Java 필수"}]}]})

    def test_ambiguous(self):
        self.page["rows"].append(self.page["rows"][0])
        with self.assertRaises(ValueError):
            prepare(self.page)
        self.assertEqual(prepare(self.page, 1)["position"]["location"], "서울")

    def test_parser_handoff(self):
        draft = prepare(self.page)
        client = Mock()
        answers = [{"company": "예시", "role_names": ["개발"]},
                   {"role": "개발", "career": None, "location": None,
                    "employment_type": None, "experienced_min_years": None,
                    "experienced_max_years": None, "requirements": [
                        {"kind": "required", "name": "SQL", "evidence": "SQL 필수",
                         "applies_to": "공통", "keywords": ["SQL"]}]}]
        client.responses.create.side_effect = [
            SimpleNamespace(status="completed", output_text=json.dumps(a)) for a in answers]
        job, = analyze(draft, client)["jobs"]
        self.assertEqual(job["employment_type"], "정규직")
        self.assertEqual(job["location"], "서울")
        self.assertEqual(job["requirements"][0]["keywords"], ["SQL"])

    def test_experience_and_alternatives(self):
        req = dict(name="SQLD", evidence="SQLD 등 관련 자격")
        job = dict(career="경력", experienced_min_years=2, experienced_max_years=10,
                   requirements=[req])
        data = dict(jobs=[job], raw_text="경력 : 2년 이상 ~ 10년 이하 [우대사항] SQLD 등 관련 자격")
        reconcile(reconcile(data))
        self.assertEqual(req["name"], req["evidence"])
        self.assertEqual(len(job["requirements"]), 2)
        self.assertEqual(job["requirements"][1]["applies_to"], "경력")
