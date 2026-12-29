"""공유 DB에 접속하지 않고 팀 계정별 벡터 연결 검증을 재현한다."""
import sqlite3
from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import patch

from database import audit_team, check, team_check
from rag.skill_evidence import ACTIVE_REFERENCES


def key(position):
    return "jobkorea", "100", str(position)


def requirement(text):
    return "required", "공통", text, text


def row(position, text, chunk, valid=True, skills=()):
    return (*key(position), position, *requirement(text), chunk, int(valid), skills)


def evaluate(local, *rows):
    with patch.object(audit_team, "run", return_value=rows):
        data = audit_team.snapshot(None, "2026-12-29", "test-model")
    output = StringIO()
    with redirect_stdout(output):
        passed = audit_team.check("A", data, local)
    return passed, output.getvalue()


class TeamAuditTests(TestCase):
    def test_position_with_duplicate_does_not_cover_other_position(self):
        local = {key(1): {requirement("SQL")}, key(2): {requirement("Python")}}
        passed, _ = evaluate(local, row(1, "SQL", 1), row(1, "SQL", 2),
                             row(2, "Python", 3, False))
        self.assertFalse(passed)

    def test_duplicate_does_not_cover_other_requirement_in_same_position(self):
        local = {key(1): {requirement("SQL"), requirement("Python")}}
        passed, _ = evaluate(local, row(1, "SQL", 1), row(1, "SQL", 2),
                             row(1, "Python", 3, False))
        self.assertFalse(passed)

    def test_valid_and_invalid_duplicates_fail(self):
        local = {key(1): {requirement("SQL")}}
        passed, _ = evaluate(local, row(1, "SQL", 1), row(1, "SQL", 2, False))
        self.assertFalse(passed)

    def test_chunk_can_be_shared_by_positions(self):
        local = {key(1): {requirement("SQL")}, key(2): {requirement("SQL")}}
        passed, _ = evaluate(local, row(1, "SQL", 1), row(2, "SQL", 1))
        self.assertTrue(passed)

    def test_db_only_positions_are_reported_separately(self):
        local = {key(1): {requirement("SQL")}}
        passed, output = evaluate(local, row(1, "SQL", 1), row(2, "Python", 2))
        self.assertTrue(passed)
        self.assertIn("검수본 외 1개", output)

    def test_missing_or_changed_requirement_still_fails(self):
        local = {key(1): {requirement("SQL")}}
        self.assertFalse(evaluate(local)[0])
        self.assertFalse(evaluate(local, row(1, "Python", 1))[0])

    def test_renamed_requirement_is_detected_even_with_same_evidence(self):
        local = {key(1): {("required", "공통", "SQL 사용", "SQL")}}
        self.assertFalse(evaluate(local, row(1, "SQL", 1))[0])

    def test_outdated_tags_warn_without_rejecting_matching_evidence(self):
        local = {key(1): {requirement("Python")}}
        passed, notice = evaluate(local, row(1, "Python", 1))
        self.assertTrue(passed)
        self.assertIn("다른 요건 1개", notice)
        _, notice = evaluate(local, row(1, "Python", 1, skills=["python"]))
        self.assertNotIn("주의", notice)

    def test_shared_base_tables(self):
        self.assertIs(check.TABLES, team_check.TABLES)
        self.assertEqual(len(set(team_check.TABLES)), 9)


class SupportingDataTests(TestCase):
    score = ("sqld", "SQLD", "sql", 50, "active")
    reference = ("jobkorea", "90", "1", True)

    def inspect(self, scores, references):
        with patch.object(audit_team, "run", side_effect=[scores, references]), redirect_stdout(StringIO()):
            return audit_team.supporting_data(None, "2026-12-30", "test-model", "A")

    def test_empty_or_invalid_sources_do_not_pass(self):
        for scores, references in [
            ([], [self.reference]),
            ([(*self.score[:3], None, "review")], [self.reference]),
            ([(*self.score[:3], 75, "active")], [self.reference]),
            ([self.score], []),
            ([self.score], [self.reference, ("jobkorea", "91", "1", False)]),
        ]:
            with self.subTest(scores=scores, references=references), self.assertRaises(ValueError):
                self.inspect(scores, references)

    def test_same_counts_do_not_hide_different_scores_or_positions(self):
        result = self.inspect([self.score], [self.reference])
        self.assertNotEqual(result, self.inspect([(*self.score[:3], 100, "active")], [self.reference]))
        self.assertNotEqual(result, self.inspect([self.score], [("jobkorea", "91", "1", True)]))

    def test_reference_scope_includes_today_and_excludes_promoted_positions(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
            ATTACH ':memory:' AS public;
            ATTACH ':memory:' AS career_reference;
            CREATE TABLE public.postings(posting_id, source_site, source_posting_id);
            CREATE TABLE public.posting_jobs(posting_id, source_position_id);
            CREATE TABLE career_reference.skills(site, posting, position_key, deadline, current_batch);
            INSERT INTO public.postings VALUES (1, 'site', 'p');
            INSERT INTO public.posting_jobs VALUES (1, 'a');
            INSERT INTO career_reference.skills VALUES
                ('site','p','a',NULL,1), ('site','p','b','2026-12-30',1),
                ('site','p','c','2026-12-29',1), ('site','p','d',NULL,0), ('site','p','e',NULL,1);
        """)
        rows = audit_team.run(db, "SELECT s.position_key " + ACTIVE_REFERENCES, ("2026-12-30",))
        self.assertEqual(set(rows), {("b",), ("e",)})
