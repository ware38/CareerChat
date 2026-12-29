"""공유 DB에 접속하지 않고 팀 계정별 벡터 연결 검증을 재현한다."""
from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import patch

from database import audit_team, check, team_check


def key(position):
    return "jobkorea", "100", str(position)


def requirement(text):
    return "required", "공통", text


def row(position, text, chunk, valid=True):
    return (*key(position), position, *requirement(text), chunk, int(valid))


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

    def test_shared_base_tables(self):
        self.assertIs(check.TABLES, team_check.TABLES)
        self.assertEqual(len(set(team_check.TABLES)), 9)
