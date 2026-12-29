import sqlite3
import unittest

from agent.fit import assess_fit
from database.connection import init_demo
from database.load import save_posting
from ingestion.competencies import links, stored, backfill, structure_preview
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

    def test_active_certificates_use_max_score_per_skill(self):
        from contextlib import nullcontext
        from unittest.mock import patch
        from rag.jobs import certificate_scores

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE certification_scores(cert_id,cert_name,skill_id,score,status)")
        db.executemany("INSERT INTO certification_scores VALUES (?,?,?,?,?)", [
            ("sqld", "SQLD (SQL 개발자)", "sql", 50, "active"),
            ("sqlp", "SQLP (SQL 전문가)", "sql", 100, "active"),
            ("sqld", "SQLD (SQL 개발자)", "db", 100, "review"),
            ("sqld", "SQLD (SQL 개발자)", "cs", 100, "excluded")])
        with patch("rag.jobs.connect", return_value=nullcontext(db)):
            self.assertEqual(certificate_scores(["sqld"]), {"sql": (50, "SQLD (SQL 개발자)")})
            self.assertEqual(certificate_scores(["SQLD", "SQLP"])["sql"][0], 100)
            self.assertEqual(certificate_scores(["SQL"]), {})

    def test_separator_lines_are_not_job_requirements(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        init_demo(db)
        lines = ["학력 무관", "______", "C++ 개발 경험"]
        reqs = [dict(kind="required", applies_to="공통", name=t, evidence=t, keywords=[]) for t in lines]
        job = dict(source_position_id="a", role="개발자", requirements=reqs)
        save_posting(dict(source_site="example", source_posting_id="1", company="예시", title="채용",
                          source_url="https://example.org", is_closed=False, raw_text="\n".join(lines), jobs=[job]),
                     connection=db)
        self.assertEqual([r["evidence"] for r in _rows(db)[0]["requirements"]], [lines[0], lines[2]])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM requirements").fetchone()[0], 3)

    def test_storage_no_duplicates_and_no_keyword_leakage(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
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
            structure_preview(db)
            self.assertEqual(db.execute("SELECT role_category FROM posting_jobs").fetchone()[0], "database_admin")
            actual = db.execute("""SELECT condition_group,code,required_level FROM position_competencies
                                 ORDER BY condition_group""")
            self.assertEqual([tuple(r) for r in actual], [(1,"postgresql","practice"), (2,"db","practice")])
            row = _rows(db, active=True)[0]["requirements"][0]
            self.assertEqual(row["keywords"], ["PostgreSQL"])
            self.assertEqual(row["competency_codes"], codes(text))
        req["evidence"] = "변경된 원문"
        with self.assertRaises(ValueError):
            links(db, {("example", "1", "a"): data})

    def test_job_categories_and_ambiguous_groups(self):
        from rag.occupations import role_category
        from rag.skill_match import requirement
        self.assertEqual(role_category("DB 엔지니어"), "database_admin")
        self.assertEqual(role_category("데이터 엔지니어"), "data_engineering")
        self.assertNotEqual(role_category("DB손해보험 영업"), "database_admin")
        self.assertTrue(requirement("Java 및 Python 또는 Kotlin 경험").review)
        self.assertFalse(requirement("MySQL 또는 PostgreSQL 운영 경험").review)
        self.assertEqual(requirement("MySQL/PostgreSQL 운영 경험").operator, "OR")
        self.assertEqual(requirement("Java 및 Python 개발/운영").operator, "AND")
