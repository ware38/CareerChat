import os
import json
import tempfile
import unittest
from unittest.mock import patch

from database.connection import connect, init_demo
from ingestion.demo import sample
from ingestion.load import save_posting
from ingestion.page import from_html
from rag.jobs import get_job_detail, get_skill_stats, search_jobs


class JobTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {"DATABASE_URL": "sqlite:///" + temp.name + "/jobs.db"})
        env.start()
        self.addCleanup(env.stop)
        with connect() as db:
            init_demo(db)
        self.data = sample()
        self.ids = save_posting(self.data)

    def test_preference_and_filter(self):
        pref = {"preferences": {"employment_type": ["채용연계형 인턴"]}}
        self.assertEqual([r["posting_job_id"] for r in search_jobs("", profile=pref)], self.ids[::-1])
        self.assertEqual(len(search_jobs("", {"employment_type": "정규직"})), 1)
        self.assertEqual(search_jobs("", {"career": "경력"}), [])
        self.assertEqual(search_jobs("sql")[0]["role"], "데이터 분석")
        self.assertIsNone(get_job_detail(999))

    def test_semantic_search(self):
        sql = [1., 0.] + [0.]*1534
        other = [0., 1.] + [0.]*1534
        vectors = {q["evidence"]: sql if "SQL" in q["keywords"] else other
                   for j in self.data["jobs"] for q in j["requirements"]}
        save_posting(self.data, vectors=vectors, model="demo")
        with patch("rag.vectors.query_vector", return_value=("demo", sql)):
            hits = search_jobs("관계형 데이터베이스", semantic=True)
            self.assertEqual(hits[0]["posting_job_id"], self.ids[0])
            self.assertEqual(hits[0]["similarity"], 1.)
            self.assertIn("SQL", hits[0]["excerpt"])
            self.assertEqual(search_jobs("DB", {"career": "경력"}, semantic=True), [])
        with patch("rag.vectors.query_vector", return_value=("different", sql)):
            self.assertEqual(search_jobs("DB", semantic=True), [])

    def test_reimport(self):
        self.assertEqual(self.ids, save_posting(self.data))
        self.assertEqual(len(get_job_detail(self.ids[0])["requirements"]), 2)
        self.assertEqual(get_skill_stats("sql")["rate"], 0.5)
        self.assertIsNone(get_skill_stats("SQL", {"location": "부산"})["rate"])
        self.data["jobs"][0]["requirements"].pop(0)
        save_posting(self.data)
        self.assertEqual(get_skill_stats("SQL")["matched"], 0)

    def test_rollback(self):
        self.data["jobs"][1]["requirements"][0]["evidence"] = "없는 문장"
        with self.assertRaises(ValueError):
            save_posting(self.data)
        self.assertEqual(len(search_jobs("")), 2)
        self.assertEqual(get_skill_stats("SQL")["matched"], 1)

    def test_deadline(self):
        for status, deadline in [(True, None), (None, None), (False, "2000-01-01")]:
            save_posting(dict(self.data, is_closed=status, deadline=deadline))
            self.assertEqual(search_jobs(""), [])
            self.assertIsNotNone(get_job_detail(self.ids[0]))

    def test_duplicate_positions(self):
        self.data["jobs"][1]["source_position_id"] = "demo-1"
        with self.assertRaises(ValueError):
            save_posting(self.data)

    def test_html_to_detail(self):
        item = {"@type": "JobPosting", "identifier": {"value": "001"},
                "hiringOrganization": {"name": "예시기업"}, "title": "데이터 분석",
                "description": "<p>SQL 활용이 필수</p> Python 프로젝트 경험을 우대"}
        html = '<script type="application/ld+json">' + json.dumps({"@graph": [item]}) + '</script>'
        url = "https://example.org/001"
        data = from_html(html, url, lambda raw: {"jobs": self.data["jobs"][:1]})
        self.assertEqual(data["source_posting_id"], "001")
        jid, = save_posting(data)
        self.assertEqual(get_job_detail(jid)["source_url"], url)
        self.assertEqual(len(search_jobs("")), 2)
        with self.assertRaises(ValueError):
            from_html(html, url, lambda raw: self.data)
