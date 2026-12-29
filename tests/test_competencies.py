import sqlite3
import unittest

from agent.fit import assess_fit
from database.connection import init_demo
from database.load import save_posting
from ingestion.competencies import links, stored, backfill
from rag.competencies import codes, split_evidence
from rag.jobs import _rows


class CompetencyTest(unittest.TestCase):
    def test_skill_codes_and_alternatives(self):
        self.assertEqual(codes("SQLD 자격증, JavaScript, MySQL"), ["javascript", "mysql"])
        self.assertEqual(codes("리눅스와 Linux, K8s 및 Kubernetes"), ["k8s", "linux"])
        for text in ("Python 또는 Java 경험", "SQL 및 Python 활용 경험", "Java 경험 및 Python 또는 Kotlin 경험"):
            self.assertEqual(split_evidence(text), [text])

    def test_compound_experience_and_no_eligible_skills(self):
        text = "PostgreSQL 활용 경험 및 데이터베이스 설계 및 구축 경험"
        self.assertEqual(codes(text), ["db", "db_build", "db_design", "postgresql"])
        check = dict(kind="required", name=text, evidence=text, result="unknown")
        fit = assess_fit([check], {"projects": ["PostgreSQL 활용 경험"]})
        self.assertEqual([item.score for item in fit.items], [100, 0])
        self.assertEqual(fit.rate, 0.5)
        self.assertIsNone(assess_fit([dict(check, evidence="학력 대졸 이상")], {}).rate)

    def test_storage_no_duplicates_and_no_keyword_leakage(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        init_demo(db)
        text = "PostgreSQL 활용 경험 및 DB 설계 및 구축 경험"
        req = dict(kind="required", applies_to="공통", name="실무", evidence=text, keywords=["PostgreSQL"])
        job = dict(source_position_id="a", role="DBA", requirements=[req])
        data = dict(source_site="example", source_posting_id="1", company="예시", title="채용",
                    source_url="https://example.org", is_closed=False, raw_text=text, jobs=[job])
        for _ in range(2):
            save_posting(data, connection=db)
            pairs = links(db, {("example", "1", "a"): data})
            self.assertEqual(stored(db), pairs)
            backfill(db, pairs)
            self.assertEqual(len(pairs), 4)
            row = _rows(db, active=True)[0]["requirements"][0]
            self.assertEqual(row["keywords"], ["PostgreSQL"])
            self.assertEqual(row["competency_codes"], codes(text))
        req["evidence"] = "변경된 원문"
        with self.assertRaises(ValueError):
            links(db, {("example", "1", "a"): data})
