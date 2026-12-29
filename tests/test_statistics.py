"""통계 숫자, 비교표, 순위가 같은 포지션과 요건을 집계하는지 확인한다."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agent.chat import _statistics, _summary, chat
from agent.search_context import statistics_followup
from rag import jobs, occupations, statistics


def req(text, *tags, kind="required"):
    return dict(kind=kind, evidence=text, keywords=list(tags))


def position(jid, title, size, *requirements):
    return dict(posting_job_id=jid, role=title, company_size=size, requirements=list(requirements))


def tool(name, **args):
    call = SimpleNamespace(type="function_call", name=name, arguments=json.dumps(args))
    return SimpleNamespace(status="completed", output=[call], output_text="")


class StatisticsTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            position(1, "DBA", "중소기업",
                     req("정보처리\n기사, SQL 추출", "SQL"),
                     req("SQL Server, 정보처리기사", "정보처리기사", kind="preferred")),
            position(2, "DB 엔지니어", "중소기업",
                     req("관련 자격 보유", "정보처리기사"), req("MySQL, SQLD, PostgreSQL")),
            position(3, "백엔드 개발자", None,
                     req("정보처리 기사, sql", kind="preferred"), req("보안 관련 경험")),
            position(4, "정보보안 담당자", "대기업", req("리눅스"), req("엑셀 활용")),
        ]
        mock = patch.object(jobs, "candidates", return_value=self.rows)
        self.candidates = mock.start()
        self.addCleanup(mock.stop)

    def check_total(self, skill, matched, total=4, **kwargs):
        args = dict(skill=skill, **kwargs)
        single = _statistics(args)
        table = _summary(dict(args, group_by="all"))
        self.assertEqual(single["stats"], dict(skill=skill, matched=matched, total=total, rate=matched/total))
        self.assertIn(f"| 전체 | {total} | {skill} {matched}개({matched/total:.1%}) |", table["answer"])

    def test_certificate_in_tag_or_evidence_including_whitespace(self):
        for name in ("정보처리기사", "정보처리 기사"):
            self.check_total(name, 3)
            self.check_total(name, 2, requirement_type="required")
            self.check_total(name, 2, requirement_type="preferred")

    def test_sql_deduplicates_across_kinds_and_skips_other_names(self):
        self.check_total("SQL", 2)
        self.check_total("SQL", 1, requirement_type="required")
        self.check_total("SQL", 2, requirement_type="preferred")
        self.check_total("SQLD", 1)

    def test_rankings_count_untagged_mentions(self):
        ranking = _summary(dict(group_by="all"))["answer"]
        self.assertIn("SQL 2개(50.0%)", ranking)
        self.assertIn("정보처리기사 3개(75.0%)", ranking)
        self.rows[:] = [position(5, "개발자", None, req("정보처리 기사 및 SQL"))]
        certs = _summary(dict(group_by="all", certificates_only=True))["answer"]
        self.assertIn("정보처리기사 1개(100.0%)", certs)
        self.assertNotIn("SQL", certs)

    def test_skill_is_not_reinterpreted_as_role(self):
        self.check_total("보안", 1)
        self.check_total("리눅스", 1)
        self.check_total("Excel", 1)

    def test_role_table_and_filtered_population(self):
        for name in ("DBA", "DB 엔지니어", "데이터베이스 관리자"):
            self.check_total("SQL", 1, total=2, filters={"role": name})
        answer = _summary(dict(group_by="role", skill="SQL"))["answer"]
        self.assertIn("| DBA | 2 | SQL 1개(50.0%) |", answer)
        self.assertIn("| 백엔드 | 1 | SQL 1개(100.0%) |", answer)
        self.assertIn("| 정보보안 | 1 | SQL 0개(0.0%) |", answer)

    def test_role_labels_round_trip_through_table_and_filter(self):
        labels = occupations.ROLE_LABELS
        self.assertTrue(occupations.ROLE_PATTERNS.keys() <= labels.keys())
        rows = [{"role": label} for label in labels.values()]
        for row in rows:
            with self.subTest(label=row["role"]):
                self.assertEqual(statistics.group(row["role"]), row["role"])
                self.assertEqual(statistics.for_role(rows, row["role"]), [row])

    def test_named_role_groups_in_statistics_match_search_cards(self):
        from rag.recommend import title_matches

        rows = [{"role": title} for title in ("서버 개발자", "백엔드 개발자", "데이터 분석가", "ML Engineer")]
        for role, expected in [("백엔드 개발자", rows[:2]), ("Data Analyst", rows[2:3]), ("AI·ML", rows[3:])]:
            self.assertEqual(statistics.for_role(rows, role), expected)
            self.assertEqual([r for r in rows if title_matches(role, r["role"])], expected)

    def test_security_roles_and_ambiguous_titles(self):
        self.rows.extend([
            position(5, "경비 보안", None, req("SQL")),
            position(6, "건물보안원", None, req("출입 관리")),
            position(7, "정보보안 솔루션 영업", None, req("SQL")),
            position(8, "보안 담당자", None, req("문서 작성")),
            position(9, "네트워크 보안 엔지니어", None, req("SQL")),
        ])
        for role in ("보안", "정보보안", "정보 보안"):
            self.check_total("SQL", 1, total=2, filters={"role": role})
        self.check_total("SQL", 1, total=2, filters={"role": "시설보안"})
        self.check_total("SQL", 1, total=1, filters={"role": "영업"})
        self.check_total("SQL", 0, total=1, filters={"role": "기타"})
        # 구체적인 직무명은 제목 안에서 찾는다. 정보보안 담당자와 보안 담당자가 모두 해당한다.
        self.check_total("SQL", 0, total=2, filters={"role": "보안 담당자"})
        table = _summary(dict(group_by="role", skill="SQL"))["answer"]
        for role in ("정보보안", "시설보안"):
            self.assertIn(f"| {role} | 2 | SQL 1개(50.0%) |", table)

    def test_backend_includes_server_development_without_broadening_specific_titles(self):
        self.rows.extend([
            position(5, "서버개발자", None, req("SQL")),
            position(6, "서버 개발자 경력", None, req("Python")),
            position(7, "서버 인프라 운영", None, req("SQL")),
        ])
        self.check_total("SQL", 2, total=3, filters={"role": "백엔드"})
        self.check_total("SQL", 0, total=1, filters={"role": "서버 개발자 경력"})
        self.check_total("SQL", 3, total=5, filters={"role": "백엔드 / DB 엔지니어 / DBA"})
        table = _summary(dict(group_by="role", skill="SQL"))["answer"]
        self.assertIn("| 백엔드 | 3 | SQL 2개(66.7%) |", table)

    def test_legacy_kind_and_table_share_scope_without_changing_the_callers_filters(self):
        filters = {"role": "백엔드", "kind": "preferred"}
        single = jobs.get_skill_stats("SQL", filters)
        table = _summary(dict(filters={"role": "백엔드"}, group_by="all",
                              skill="SQL", requirement_type="preferred"))
        self.assertEqual(filters, {"role": "백엔드", "kind": "preferred"})
        self.assertEqual((single["matched"], single["total"]), (1, 1))
        self.assertIn("| 전체 | 1 | SQL 1개(100.0%) |", table["answer"])
        self.assertEqual(self.candidates.call_args_list[0], self.candidates.call_args_list[1])

    def test_company_size_excludes_only_unknown_sizes(self):
        answer = _summary(dict(group_by="company_size", skill="정보처리기사"))["answer"]
        self.assertTrue(self.candidates.call_args.kwargs["sizes"])
        self.assertIn("미확인 1개 제외", answer)
        self.assertIn("| 중소기업 | 2 | 정보처리기사 2개(100.0%) |", answer)
        self.assertIn("| 대기업 | 1 | 정보처리기사 0개(0.0%) |", answer)

    def test_zero_matches_is_not_empty_population(self):
        self.check_total("Python", 0)
        self.rows.clear()
        self.assertEqual(_statistics(dict(skill="SQL"))["status"], "no_data")
        self.assertEqual(_summary(dict(group_by="all", skill="SQL"))["status"], "no_data")

    @patch("agent.chat.get_client")
    def test_missing_track_and_wrong_table_arguments_are_corrected(self, factory):
        factory.return_value.__enter__.return_value.responses.create.side_effect = [
            tool("get_skill_stats", skill="SQL", requirement_type="required"),
            tool("summarize_jobs", group_by="role", skill="Java", requirement_type="preferred"),
            tool("get_skill_stats", skill="Java"),
        ]
        profile = {}
        first = chat("신입 공고 중 SQL을 필수로 요구하는 비율은 얼마야?", profile)
        self.assertEqual(self.candidates.call_args.args[0]["track"], "신입")
        self.assertEqual(first["stats"]["matched"], 1)
        table = chat("표로도 보여줘", profile)
        self.assertEqual(self.candidates.call_args.args[0]["track"], "신입")
        self.assertIn("| 전체 | 4 | SQL 1개(25.0%) |", table["answer"])
        self.assertEqual(chat("표로 보여줘", profile)["answer"], table["answer"])

    @patch("agent.chat.get_client")
    def test_preferred_count_after_table_keeps_population_despite_wrong_role(self, factory):
        skill = "정보처리기사"
        factory.return_value.__enter__.return_value.responses.create.side_effect = [
            tool("get_skill_stats", skill=skill),
            tool("summarize_jobs", group_by="role", skill="Java"),
            tool("get_skill_stats", skill=skill, filters={"role": skill}),
            tool("search_jobs", mode="within_results", certificates=[skill]),
        ]
        profile = {}
        first = chat("전체 공고 중에서 정보처리기사를 언급한 포지션은 몇 개고 비율은 얼마야?", profile)
        self.assertEqual(first["stats"]["matched"], 3)
        self.assertIn("| 전체 | 4 | 정보처리기사 3개(75.0%) |", chat("방금 통계를 표로 보여줘.", profile)["answer"])
        followup = chat("그중에 정보처리기사를 우대하는 공고만 몇 개야?", profile)
        self.assertEqual(followup["stats"], dict(skill=skill, total=4, matched=2, rate=0.5))
        self.assertEqual(profile["_last_stats"], dict(skill=skill, requirement_type="preferred"))
        table = chat("그걸 표로 보여줘.", profile)
        self.assertIn("| 전체 | 4 | 정보처리기사 2개(50.0%) |", table["answer"])

    @patch("agent.chat.get_client")
    def test_count_overrides_list_tool_and_changes_only_requirement_kind(self, factory):
        scope = dict(skill="SQL", requirement_type="preferred", filters={"location": "서울"})
        factory.return_value.__enter__.return_value.responses.create.return_value = tool(
            "search_jobs", mode="within_results", skills=["SQL"])
        profile = {"_last_stats": scope}
        reply = chat("그중 필수는 몇 건이야?", profile)
        self.assertEqual(reply["stats"]["matched"], 1)
        self.assertEqual(profile["_last_stats"], dict(scope, requirement_type="required"))
        self.assertEqual(self.candidates.call_args.args[0]["region"], "서울")

    @patch("agent.chat.get_client")
    def test_restored_bad_certificate_role_does_not_remove_the_location(self, factory):
        factory.return_value.__enter__.return_value.responses.create.return_value = tool(
            "get_skill_stats", skill="Java")
        old = dict(skill="SQLD", filters={"location": "서울", "role": "sqld"})
        profile = {"_last_stats": old}
        reply = chat("그중에서는 필수만 몇 건이에요?", profile)
        self.assertEqual(reply["stats"]["matched"], 1)
        self.assertEqual(profile["_last_stats"]["filters"], {"location": "서울"})
        self.assertEqual(old["filters"], {"location": "서울", "role": "sqld"})

    @patch("agent.chat.get_client")
    def test_certificate_as_role_does_not_block_new_statistics(self, factory):
        factory.return_value.__enter__.return_value.responses.create.return_value = tool(
            "get_skill_stats", skill="정보처리기사", filters={"role": "정보처리 기사", "location": "서울"})
        profile = {}
        reply = chat("서울에서 정보처리기사 언급은 몇 개야?", profile)
        self.assertEqual(reply["stats"]["matched"], 3)
        self.assertEqual(profile["_last_stats"]["filters"], {"location": "서울"})

    def test_only_unambiguous_statistics_followups_reuse_validated_scope(self):
        scope = dict(skill="C++", group_by="company_size", filters={"role": "백엔드"})
        new = statistics_followup("그중 C++을 우대하는 공고만 몇 개야?", scope)
        self.assertEqual(new["group_by"], "company_size")
        self.assertEqual(new["filters"], scope["filters"])
        self.assertEqual(new["requirement_type"], "preferred")
        self.assertNotIn("requirement_type", scope)
        for message in ("그중 우대만 찾아줘", "그중 우대가 아닌 공고는 몇 개야?", "그중 SQL 우대는 몇 건이야?",
                        "그중 서울 공고만 몇 개야?", "신입 통계를 표로 보여줘"):
            self.assertIsNone(statistics_followup(message, scope), message)
        for invalid in (None, {}, {"skill": 1}, {"skill": "SQL", "filters": {"invalid": True}}):
            self.assertIsNone(statistics_followup("그중 필수는 몇 건이야?", invalid))

    @patch("agent.chat.get_client")
    def test_empty_public_it_population_stays_empty_in_table(self, factory):
        self.rows[:] = [position(1, "사무행정", "국내 공공기관·공기업", req("엑셀"))]
        factory.return_value.__enter__.return_value.responses.create.side_effect = [
            tool("get_skill_stats", skill="Java", filters={"company_size": "공공기관"}),
            tool("summarize_jobs", group_by="all"),
        ]
        profile = {}
        for message in ("공공기관 전산직에서 Java를 요구하는 비율은 얼마나 돼?", "표로 보여줘"):
            reply = chat(message, profile)
            self.assertEqual(reply["status"], "no_data")
            self.assertEqual(profile["_last_stats"]["filters"],
                             {"company_size": "국내 공공기관·공기업", "role": "전산직"})
            self.assertEqual(profile["_last_stats"]["skill"], "Java")

    @patch("agent.chat.get_client")
    def test_followup_passes_the_previous_tool_arguments_to_the_model(self, factory):
        create = factory.return_value.__enter__.return_value.responses.create
        scope = dict(skill="정보처리기사", requirement_type="preferred", filters={"location": "서울"})
        create.side_effect = [
            tool("get_skill_stats", **scope),
            tool("summarize_jobs", group_by="all", **scope),
            tool("get_skill_stats", skill="SQL"),
        ]
        profile = {}
        first = chat("서울에서 정보처리기사 우대가 몇 개야?", profile)
        self.assertEqual(first["stats"]["matched"], 2)
        table = chat("표로 보여줘", profile)
        content = create.call_args.kwargs["input"][-2]["content"]
        self.assertEqual(json.loads(content.removeprefix("직전 통계 조건 ")), scope)
        self.assertIn("정보처리기사 2개(50.0%)", table["answer"])
        self.assertEqual(self.candidates.call_args.args[0]["region"], "서울")
        chat("전체 SQL 언급 건수는?", profile)
        self.assertNotIn("region", self.candidates.call_args.args[0])
        self.assertEqual(profile["_last_stats"], {"skill": "SQL"})

    def test_search_keeps_only_relevant_evidence_for_all_requested_terms(self):
        rows = list(jobs._matching(self.rows, None, ["정보처리기사", "SQL"]))
        self.assertEqual([row["posting_job_id"] for row in rows], [1, 3])
        self.assertEqual(len(rows[1]["requirements"]), 1)
        rows = list(jobs._matching(self.rows, "required", ["SQL", "정보처리기사"]))
        self.assertEqual([row["posting_job_id"] for row in rows], [1])
        self.assertEqual(len(rows[0]["requirements"]), 1)
        self.assertEqual(list(jobs._matching(self.rows, None, ["SQL 추출 SQL"])), [])
