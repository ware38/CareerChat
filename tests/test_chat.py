"""v3 경계에서 가짜 조회 함수와 가짜 모델 응답을 사용한다. 외부 접속 없음."""
import json
import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from agent.chat import chat
from rag import jobs as real_jobs


SOURCE = {
    "posting_id": 2, "posting_job_id": 42, "company": "예시기업", "role": "데이터 분석",
    "sector": "민간", "company_size": "중견기업", "source_url": None,
    "location": "서울", "career": "신입", "employment_type": "정규직",
    "experienced_min_years": None, "experienced_max_years": None, "excerpt": "SQL 활용 필수",
}


class ChatTest(unittest.TestCase):
    def setUp(self):
        # 팀원 모듈이 아직 없어도 공개 함수의 입력과 출력만 맞춰서 개발한다.
        jobs = ModuleType("rag.jobs")
        jobs.search_jobs = Mock(return_value=[SOURCE])
        jobs.certificate_scores = Mock(return_value={})
        jobs.get_skill_stats = Mock()
        jobs.get_job_detail = Mock(return_value={
            **{k: v for k, v in SOURCE.items() if k != "excerpt"},
            "requirements": [{"kind": "required", "name": "SQL", "evidence": "SQL 활용 필수",
                              "applies_to": "공통", "keywords": ["SQL"]}],
        })
        jobs.get_job_details = Mock(side_effect=lambda ids: {i: jobs.get_job_detail(i) for i in ids})
        roadmap = ModuleType("agent.roadmap")
        roadmap.build_roadmap = Mock(return_value={
            "status": "ok", "answer": "SQL 경험을 확인하세요.", "steps": [], "certificates": [],
        })
        modules = patch.dict(sys.modules, {"rag.jobs": jobs, "agent.roadmap": roadmap})
        modules.start()
        self.addCleanup(modules.stop)
        self.jobs, self.roadmap = jobs, roadmap

        self.requests = []
        self.outputs = []
        factory = patch("agent.chat.get_client")
        self.factory = factory.start()
        self.addCleanup(factory.stop)
        client = self.factory.return_value.__enter__.return_value
        client.responses.create.side_effect = self.respond

    def respond(self, **request):
        self.requests.append(request)
        return self.outputs.pop(0)

    def tool(self, name, **args):
        call = SimpleNamespace(type="function_call", name=name, call_id="call_demo",
                               arguments=json.dumps(args))
        self.outputs.append(SimpleNamespace(status="completed", output=[call], output_text=""))

    def answer(self, text):
        self.outputs.append(SimpleNamespace(status="completed", output=[], output_text=text))

    @patch("rag.skill_evidence.search_skill_evidence")
    def test_reference_question_filters_evidence_without_recommending_jobs(self, search):
        search.return_value = [{
            "grade": "B", "role": "백엔드 개발자", "source_url": "https://example.org",
            "excerpts": [
                {"kind": "required", "header": "필수", "evidence": "정보처리기사 필수"},
                {"kind": "preferred", "header": "우대", "evidence": "정보처리기사 보유 우대"},
            ],
        }]
        self.tool("find_references", role="백엔드")
        profile = {}
        reply = chat("백엔드에서 우대하는 정보처리기사 자격증 예시를 보여줘", profile)
        self.assertEqual(reply["status"], "ok")
        self.assertEqual([r["evidence"] for r in reply["references"]], ["정보처리기사 보유 우대"])
        self.assertEqual(profile["_reference_role"], "백엔드")
        self.assertEqual(reply["sources"], [])
        self.assertEqual(len(self.requests), 1)
        self.jobs.search_jobs.assert_not_called()

    @patch("rag.skill_evidence.search_skill_evidence", return_value=[])
    def test_missing_references_do_not_change_the_previous_role(self, search):
        self.tool("find_references", role="백엔드")
        profile = {"_reference_role": "데이터 분석"}
        reply = chat("백엔드 직무에 필요한 역량 예시를 보여줘", profile)
        self.assertEqual(reply["status"], "no_data")
        self.assertEqual(profile["_reference_role"], "데이터 분석")
        search.assert_called_once()

    def test_regional_search_uses_tool_without_profile_embedding(self):
        self.tool("search_jobs", filters={"location":"수도권", "career":"신입"})
        self.answer("신입 검색 결과")
        reply = chat("수도권 신입 공고 찾아줘", {"skills": ["Python"]})
        self.assertEqual(reply["status"], "ok")
        self.factory.assert_called_once()
        args = self.jobs.search_jobs.call_args.kwargs
        self.assertEqual(args["filters"], {"location": "수도권", "career": "신입"})
        self.assertEqual(args["query"], "")
        self.assertNotIn("skills", args["profile"])

    def test_region_and_role(self):
        self.tool("search_jobs", query="영남권 Java", filters={"role": "백엔드", "location": "부산"})
        self.answer("백엔드 공고입니다.")
        reply = chat("영남권 Java 백엔드 공고 추천해줘", {})
        self.assertEqual(reply["status"], "ok")
        args = self.jobs.search_jobs.call_args.kwargs
        self.assertEqual(args["filters"], {"location": "영남권", "role": "백엔드"})
        self.assertEqual(args["query"], "Java")

    def test_intern_followup_keeps_only_previous_ids_and_preserves_subtype(self):
        from agent.dialog import Dialog

        d = Dialog(chat, None, None)
        self.jobs.search_jobs.return_value = [dict(SOURCE, posting_job_id=i) for i in (1, 2, 4, 6, 11)]
        self.tool("search_jobs", filters={"location": "수도권", "career": "신입"})
        self.answer("수도권 신입 목록")
        d.ask("수도권 신입 공고 찾아줘")
        for query, kind in [("그중에서 인턴만 보여줘", "인턴"), ("채용 연계형 인턴만", "채용연계형 인턴")]:
            self.tool("search_jobs", mode="within_results", filters={"employment_type": "인턴"})
            self.answer("목록 필터링")
            d.ask(query)
            args = self.jobs.search_jobs.call_args.kwargs
            self.assertEqual(args["within_ids"], [1, 2, 4, 6, 11])
            self.assertEqual(args["filters"], dict(location="수도권", career="신입", employment_type=kind))

    def test_sql_usage_is_a_job_condition_even_when_missing_from_tool(self):
        from agent.dialog import Dialog

        d = Dialog(chat, None, None)
        self.jobs.search_jobs.return_value = [dict(SOURCE, role="백엔드 개발자")]
        self.tool("search_jobs", filters={"role": "데이터 분석", "location": "서울", "career": "신입"})
        reply = d.ask("서울에서 SQL을 쓰는 신입 데이터 분석 공고 3개 찾아줘")["reply"]
        args = self.jobs.search_jobs.call_args.kwargs
        self.assertEqual((args["skills"], args["top_k"]), (["SQL"], 3))
        self.assertNotIn("requirement_type", args)
        self.assertEqual(reply["related_job_ids"], [42])
        self.assertEqual(d.profile["skills"], [])
        self.tool("search_jobs", mode="refine", add_locations=["경기"])
        d.ask("경기도까지 포함해줘")
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["skills"], ["SQL"])
        self.tool("search_jobs", mode="refine", clear=["skills"])
        d.ask("SQL 조건 해제해줘")
        self.assertNotIn("skills", self.jobs.search_jobs.call_args.kwargs)

    def test_explicit_skills_repair_incorrect_profile_without_changing_topic(self):
        from agent.search_context import check_search_request

        args = dict(query="SQL", profile_update={"skills": ["Java", "SQL"]})
        check_search_request(args, "Java를 배웠어. SQL을 사용하는 회사 찾아줘")
        self.assertEqual(args, dict(query="", skills=["SQL"], profile_update={"skills": ["Java"]}))
        args = dict(query="백엔드", skills=["python"])
        check_search_request(args, "Python과 SQL을 필수로 요구하는 백엔드 공고")
        self.assertEqual(args, dict(query="백엔드", skills=["python", "SQL"], requirement_type="required"))
        args = {}
        check_search_request(args, "JavaScript 우대 공고")
        self.assertEqual(args, dict(skills=["JavaScript"], requirement_type="preferred"))
        args = {}
        check_search_request(args, "SQL 사용 공고 찾아줘")
        self.assertEqual(args, dict(skills=["SQL"]))

    def test_interests_experience_and_alternatives_are_not_hard_filters(self):
        from agent.search_context import check_search_request

        for message in ("신입 SQL 공고", "SQL을 쓸 줄 알아. 맞춤 추천해 줘", "Python을 사용한 경험이 있어",
                        "SQL을 공부하고 싶어", "SQL 또는 Python을 쓰는 공고", "SQL 우대는 제외해 줘",
                        "SQL 사용 가능", "SQL은 필수 아님", "SQL을 쓰는 개발자인데 내게 맞는 공고 알려 줘",
                        "인턴만 해봤어. 취업하고 싶어", "인턴 경험이 있어", "인턴이면 좋겠어", "인턴 공고 빼고"):
            with self.subTest(message=message):
                args = {}
                check_search_request(args, message)
                self.assertNotIn("skills", args)
                self.assertNotIn("employment_type", args.get("filters", {}))

    def test_explicit_job_track_survives_a_missing_filter(self):
        self.jobs.search_jobs.return_value = [dict(SOURCE, role="서버 개발자")]
        for message, expected in [
            ("서울경기권 백엔드 신입 공고 찾아줘", "신입"),
            ("서울경기권 백엔드 경력직 채용 공고 보여줘", "경력"),
            ("신입·경력 공고 모두 보여줘", None),
            ("신입 공고만 보는 조건은 해제해줘", None),
            ("신입 공고 제외해줘", None),
        ]:
            with self.subTest(message=message):
                self.tool("search_jobs", filters={"role": "백엔드", "location": "서울경기권"})
                self.answer("검색 결과")
                reply = chat(message, {})
                filters = self.jobs.search_jobs.call_args.kwargs["filters"]
                self.assertEqual(filters.get("career"), expected)
                self.assertEqual(reply.get("search_career"), expected)

    def test_track_introduction_recovers_missing_filters_and_removes_inferred_years(self):
        for message, filters, expected in [
            ("신입인데 서울경기권 백엔드 개발자 공고 3개만 찾아줘.", {}, "신입"),
            ("저는 신입입니다. 서울경기권 백엔드 개발자 공고 3개 찾아줘", {"experience_years": 0}, "신입"),
            ("신입이야. 서울경기권 백엔드 개발자 공고 3개 찾아줘", {"career": "신입", "experience_years": 0}, "신입"),
            ("서울경기권 신입 백엔드 개발자 공고 3개 찾아줘", {"career": "경력"}, "신입"),
            ("경력직인데 서울경기권 백엔드 개발자 공고 3개만 찾아줘", {}, "경력"),
        ]:
            with self.subTest(message=message):
                self.tool("search_jobs", filters=filters)
                reply = chat(message, {})
                args = self.jobs.search_jobs.call_args.kwargs
                self.assertEqual(args["filters"], dict(location="서울경기권", role="백엔드 개발자", career=expected))
                self.assertEqual(args["top_k"], 3)
                self.assertEqual(reply["search_career"], expected)

    def test_switch_to_entry_clears_previous_years_and_keeps_profile_intact(self):
        from agent.dialog import Dialog

        d = Dialog(chat, None, None)
        d.profile.update(career="경력", experience_years=4)
        self.tool("search_jobs", use_profile=True, top_k=3,
                  filters=dict(location="서울경기권", role="백엔드 개발자", career="경력", experience_years=4))
        d.ask("서울경기권 백엔드 개발자 경력 4년 공고 3개 찾아줘")
        self.tool("search_jobs", mode="refine", filters={"experience_years": 0},
                  profile_update={"preferences": {"career": "신입"}, "experience_years": 0})
        d.ask("경력직 말고 신입으로 지원 가능한 공고만 다시 골라줘.")
        expected = dict(location="서울경기권", role="백엔드 개발자", career="신입")
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["filters"], expected)
        self.assertEqual(d.profile["_search"]["args"]["filters"], expected)
        self.assertEqual(d.profile["_search"]["args"]["top_k"], 3)
        self.assertEqual(d.search_career, "신입")
        self.assertEqual((d.profile["career"], d.profile["experience_years"]), ("경력", 4))

    def test_track_intro_is_not_a_filter_for_negation_mixed_tracks_or_statistics(self):
        from agent.search_context import check_search_request, check_statistics_request

        for message in ("신입인데 경력 무관 공고 찾아줘", "신입인데 신입·경력 모두 찾아줘",
                        "신입이 아닌 사람도 지원할 수 있는 공고", "신입으로 지원하지 않을 거야",
                        "신입 공고 말고 다른 공고", "신입인데 전형 제한 풀어줘", "신입으로 지원할 수 없는 공고"):
            with self.subTest(message=message):
                args = {}
                check_search_request(args, message)
                self.assertNotIn("career", args.get("filters", {}))
        args = {"clear": ["career"]}
        check_search_request(args, "신입인데 서울 공고 보여줘")
        self.assertNotIn("career", args.get("filters", {}))
        stats = {"skill": "SQL"}
        check_statistics_request(stats, "신입인데 전체 공고에서 SQL 언급 통계 알려줘")
        self.assertNotIn("career", stats.get("filters", {}))

    def test_seoul_gyeonggi_search(self):
        from rag.regions import matches, region_text

        for location in ("서울경기권", "서울경기", "서울 경기권", "서울·경기", "서울과 경기", "서울/경기도"):
            self.assertTrue(matches("서울 금천구", location))
            self.assertTrue(matches("경기 성남시 분당구", location))
            self.assertFalse(matches("인천 연수구", location))
            self.assertEqual(region_text(location), "서울경기권")
        self.tool("search_jobs", query="백엔드", filters={"location": "서울경기", "career": "신입"})
        self.answer("공고 목록")
        reply = chat("서울경기권 백엔드 신입 공고 찾아줘", {})
        self.assertEqual(reply["status"], "ok")
        args = self.jobs.search_jobs.call_args.kwargs
        self.assertEqual(args["filters"], {"location": "서울경기권", "career": "신입"})
        self.assertEqual(args["query"], "백엔드")

    def test_missing_role_restored_and_related_cards_keep_their_ids(self):
        from agent.dialog import Dialog

        self.jobs.search_jobs.return_value = [dict(SOURCE, role="서버 개발자"), dict(SOURCE, posting_job_id=51)]
        self.tool("search_jobs")
        d = Dialog(chat, None, None)
        reply = d.ask("서울경기권 백엔드 신입 공고 찾아줘")["reply"]
        self.assertEqual(d.profile["_search"]["args"]["filters"],
                         {"role": "백엔드", "location": "서울경기권", "career": "신입"})
        self.assertEqual(reply["related_job_ids"], [51])
        self.assertIn("직무군은 1건", reply["answer"])
        self.assertIn("관련 직무", reply["answer"])
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(d.profile["_search"]["ids"], [42, 51])
        self.assertEqual(set(reply["sources"][1]), set(SOURCE))

    def test_no_direct_matches_and_no_implicit_role_on_generic_requests(self):
        from agent.search_context import check_search_request

        self.tool("search_jobs", filters={"role": "백엔드"})
        reply = chat("백엔드 공고 찾아줘", {})
        self.assertIn("직무군 공고는 없어요", reply["answer"])
        self.assertEqual(reply["related_job_ids"], [42])
        for message in ["SQL 우대 공고", "백엔드 말고 신입 공고", "백엔드 또는 프론트엔드 공고", "백엔드 공고 제외해줘"]:
            args = {}
            check_search_request(args, message)
            self.assertNotIn("role", args.get("filters", {}))

    def test_region_aliases(self):
        from rag.regions import matches

        for name, location in [("수도권", "인천광역시"), ("영남", "경상남도 창원시"),
                               ("경상", "울산"), ("전라", "광주 북구"), ("호남", "전북 전주시"),
                               ("충청권", "세종특별자치시"), ("충청권", "충남 천안시")]:
            self.assertTrue(matches(location, name))
        self.assertFalse(matches("경기 광주시", "호남"))
        self.assertFalse(matches("경상북도 경주시", "수도권"))

    def test_context_expansion_restore_and_within_results(self):
        from agent.dialog import Dialog
        from frontend.history import empty, snapshot, restore
        d = Dialog(chat, None, None)
        self.jobs.search_jobs.return_value = [dict(SOURCE, role="백엔드 개발자")]
        self.tool("search_jobs", filters={"career":"신입","location":"서울","role":"백엔드"}, top_k=3)
        self.answer("검색 결과")
        d.ask("서울 신입 백엔드 공고 찾아줘")
        self.tool("search_jobs", mode="refine", add_locations=["경기"])
        self.answer("확대 결과")
        d.ask("경기도까지 포함해줘")
        expanded = self.jobs.search_jobs.call_args.kwargs
        self.assertEqual(expanded["filters"], dict(career="신입",location="서울, 경기",role="백엔드"))
        self.assertEqual(expanded["top_k"], 3)
        book = empty()
        snapshot(book, d)
        d.reset()
        restore(d, json.loads(json.dumps(book)))
        self.tool("search_jobs", mode="within_results", certificates=["정보처리기사"],
                  requirement_type="preferred")
        self.answer("우대 결과")
        d.ask("그중 정보처리기사를 우대하는 곳만 보여줘")
        args = self.jobs.search_jobs.call_args.kwargs
        self.assertEqual(args["within_ids"], [42])
        self.assertEqual(args["filters"], expanded["filters"])
        self.assertEqual(args["requirement_type"], "preferred")
        self.assertNotIn("_search", args["profile"])
        self.assertNotIn("posting_job_id", str(self.requests[-2]["input"]))
        self.tool("search_jobs", mode="refine", clear=["location","certificates","requirement_type"])
        self.answer("지역 무관")
        d.ask("지역과 자격증 조건 해제해줘")
        cleared = self.jobs.search_jobs.call_args.kwargs
        self.assertEqual(cleared["filters"], dict(career="신입",role="백엔드"))
        self.assertNotIn("within_ids", cleared)
        self.assertNotIn("certificates", cleared)
        self.tool("search_jobs", filters={"role":"회계"})
        self.answer("회계 공고")
        d.ask("새로 회계 공고 찾아줘")
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["filters"], {"role":"회계"})
        d.reset()
        self.assertNotIn("_search", d.profile)

    def test_resume_recommendation_keeps_conditions_without_limiting_to_first_page(self):
        from agent.dialog import Dialog

        self.jobs.search_jobs.return_value = [dict(SOURCE, role="백엔드 개발자", posting_job_id=i)
                                              for i in range(1, 6)]
        for mode in ("new", "within_results", "refine"):
            with self.subTest(mode=mode):
                d = Dialog(chat, None, None)
                d.profile["skills"] = ["SQL"]
                self.tool("search_jobs")
                first = d.ask("내 이력에 맞는 서울 신입 공고를 추천해 줘.")["reply"]
                self.assertEqual(self.requests[-1]["tool_choice"], {"type": "function", "name": "search_jobs"})
                self.assertIn("직무적합도", first["answer"])
                self.assertEqual(d.profile["_search"]["args"]["filters"], {"location": "서울", "career": "신입"})
                self.tool("search_jobs", mode=mode, use_profile=False)
                second = d.ask("서울 신입 조건은 유지하고 백엔드 개발자 공고 3개만 추천해 줘.")["reply"]
                self.assertEqual(self.requests[-1]["tool_choice"], {"type": "function", "name": "search_jobs"})
                args = self.jobs.search_jobs.call_args.kwargs
                self.assertNotIn("within_ids", args)
                self.assertEqual(args["filters"], {"location": "서울", "career": "신입", "role": "백엔드 개발자"})
                self.assertEqual(len(second["sources"]), 3)
                self.assertIn("직무적합도", second["answer"])
                self.assertTrue(d.profile["_search"]["args"]["use_profile"])

    def test_condition_retention_respects_list_and_general_search(self):
        from agent.search_context import check_search_request

        args = {"mode": "new"}
        check_search_request(args, "부산 경력 조건을 유지하면서 백엔드 개발자 공고 추천해줘")
        self.assertEqual(args["filters"], {"location": "부산", "career": "경력", "role": "백엔드 개발자"})
        self.assertNotIn("use_profile", args)
        previous = {"use_profile": True}
        args = {"mode": "within_results"}
        check_search_request(args, "그중에서 서울 신입 조건은 유지하고 인턴만 추천해줘", previous)
        self.assertEqual(args["mode"], "within_results")
        args = {"mode": "refine", "use_profile": True}
        check_search_request(args, "서울 신입 조건은 유지하고 내 프로필 빼고 일반 추천으로 보여줘", previous)
        self.assertFalse(args["use_profile"])
        args = {"mode": "new", "use_profile": False}
        check_search_request(args, "조건은 유지하고 싶지 않아. 새로 추천해줘", previous)
        self.assertEqual(args["mode"], "new")
        self.assertFalse(args["use_profile"])

    def test_personal_ranking_survives_expansion_and_within_results(self):
        from agent.dialog import Dialog
        d = Dialog(chat, None, None)
        d.profile["skills"] = ["SQL"]
        self.tool("search_jobs", filters={"location": "서울"}, query="분석", top_k=2)
        d.ask("나에게 맞는 서울 분석 공고 추천해줘")
        # 도구 호출에서 생략했어도 서버가 적용한 맞춤 추천을 기억한다.
        self.assertTrue(d.profile["_search"]["args"]["use_profile"])
        self.assertEqual(d.profile["_search"]["args"]["query"], "분석")
        d.profile["skills"] = ["Python"]
        self.tool("search_jobs", mode="refine", add_locations=["경기"])
        expanded = d.ask("경기도까지 포함해줘")["reply"]
        self.assertIn("직무적합도", expanded["answer"])
        args = self.jobs.search_jobs.call_args.kwargs
        self.assertEqual(args["query"], "분석 Python")
        self.assertEqual(args["filters"], {"location": "서울, 경기"})
        self.assertEqual(d.profile["_search"]["args"]["top_k"], 2)
        self.tool("search_jobs", mode="within_results", skills=["SQL"])
        within = d.ask("그중 SQL을 명시한 곳만 보여줘")["reply"]
        self.assertIn("직무적합도", within["answer"])
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["within_ids"], [42])
        self.assertEqual(self.jobs.get_job_details.call_count, 3)

    def test_explicit_opt_out_and_new_search_reset_personal_ranking(self):
        from agent.dialog import Dialog
        for args in (dict(mode="refine", use_profile=False), dict(mode="new", filters={"location": "부산"})):
            with self.subTest(args=args):
                d = Dialog(chat, None, None)
                d.profile["skills"] = ["SQL"]
                self.tool("search_jobs", use_profile=True, filters={"location": "서울"})
                d.ask("서울 맞춤 추천")
                self.jobs.get_job_details.reset_mock()
                self.tool("search_jobs", **args)
                self.answer("일반 조회")
                reply = d.ask("일반 검색으로 보여줘")["reply"]
                self.assertEqual(reply["answer"], "일반 조회")
                self.jobs.get_job_details.assert_not_called()
                self.assertFalse(d.profile["_search"]["args"]["use_profile"])
                self.assertEqual(self.jobs.search_jobs.call_args.kwargs["query"], "")
                self.assertNotIn("skills", self.jobs.search_jobs.call_args.kwargs["profile"])

    def test_clear_query_keeps_other_filters_and_required_search_argument(self):
        from agent.dialog import Dialog
        d = Dialog(chat, None, None)
        self.tool("search_jobs", filters={"location": "서울"}, query="Java")
        self.answer("검색 결과")
        d.ask("서울 Java 공고")
        self.tool("search_jobs", mode="refine", clear=["query"])
        self.answer("서울 전체")
        reply = d.ask("검색어를 지워줘")["reply"]
        self.assertEqual(reply["status"], "ok")
        args = self.jobs.search_jobs.call_args.kwargs
        self.assertEqual(args["query"], "")
        self.assertEqual(args["filters"], {"location": "서울"})

    def test_no_data_followup_and_route(self):
        from agent.dialog import Dialog
        from functools import partial
        d = Dialog(partial(chat, delegate_actions=True), Mock(), Mock())
        self.jobs.search_jobs.return_value = []
        self.tool("search_jobs", filters={"location":"서울","career":"신입"})
        self.assertEqual(d.ask("서울 신입 공고")["reply"]["status"], "no_data")
        self.tool("search_jobs", mode="within_results", skills=["SQL"])
        d.ask("그중 SQL")
        self.assertEqual(self.jobs.search_jobs.call_count, 1)
        self.jobs.search_jobs.return_value = [SOURCE]
        self.tool("search_jobs", mode="refine", filters={"location":"부산"})
        self.answer("부산 결과")
        d.ask("부산으로 변경")
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["filters"], {"location":"부산","career":"신입"})
        self.tool("build_roadmap")
        d.analyze.return_value = dict(status="ok", checks=[{}], sources=[SOURCE])
        d.roadmap.return_value = dict(status="ok", answer="계획")
        self.assertEqual(d.ask("첫 번째 준비는?")["plan"]["answer"], "계획")
        self.assertEqual(d.analyze.call_args.args[0], 42)
        self.assertEqual(d.analyze.call_args.args[1]["career"], "신입")

    def test_search_then_analysis(self):
        profile = {"skills": ["SQL"], "projects": ["비공개 프로젝트"]}
        self.tool("search_jobs", query="SQL", filters={"career": "신입"}, top_k=2)
        self.answer("SQL 활용이 필수인 공고입니다.")
        reply = chat("신입 SQL 공고 2개 찾아줘", profile)
        self.assertEqual(reply["status"], "ok")
        self.jobs.search_jobs.assert_called_once_with(
            query="SQL", filters={"career": "신입"}, top_k=2, profile={})
        self.assertEqual(reply["answer"], "SQL 활용이 필수인 공고입니다.")
        self.assertEqual(len(self.requests), 2)
        self.assertNotIn("비공개 프로젝트", str(self.requests))
        output = self.requests[1]["input"][-1]
        self.assertEqual(output["type"], "function_call_output")
        self.assertEqual(output["call_id"], "call_demo")
        self.assertEqual(json.loads(output["output"]), reply["sources"])

        self.tool("analyze_skills")
        selected = reply["sources"][0]["posting_job_id"]
        analysis = chat("선택한 공고에서 내가 충족한 조건은?", profile, selected)
        self.jobs.get_job_detail.assert_called_once_with(42)
        self.assertEqual(analysis["checks"][0]["result"], "met")
        self.assertIn("필수 요건 충족률 100%", analysis["answer"])
        self.assertIsNone(analysis["stats"])
        self.assertEqual(len(self.requests), 3)

    def test_vague_request_asks_then_uses_the_reply(self):
        profile = {}
        first = chat("나 일하고 싶어", profile)
        self.assertIn("어떤 일", first["answer"])
        self.assertEqual(first["sources"], [])
        self.factory.assert_not_called()
        self.jobs.search_jobs.assert_not_called()

        self.tool("save_profile", skills=["SQL"], preferences={"role": "데이터 분석"})
        self.answer("SQL 활용 공고입니다.")
        result = chat("SQL 할 줄 알고 데이터 분석에 관심 있어", profile)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(profile, {"skills": ["SQL"], "preferences": {"role": ["데이터 분석"]}})
        self.jobs.search_jobs.assert_called_once_with(
            query="SQL", filters={"role": "데이터 분석"}, top_k=20, include_reserve=True, profile={})
        self.assertIn("데이터 분석 SQL", result["answer"])

    def test_interest_answer_keeps_location_and_role_when_the_model_only_saves_skills(self):
        from agent.dialog import Dialog
        from agent.search_context import interest_scope

        d = Dialog(chat, None, None)
        d.ask("취업하고 싶어")
        self.tool("save_profile", skills=["SQL", "Python"], career="신입")
        d.ask("서울에서 데이터 분석을 하고 싶어. SQL과 Python은 수업에서 배웠고, 신입이야.")
        args = d.profile["_search"]["args"]
        self.assertEqual(args["filters"], {"location": "서울", "role": "데이터 분석", "career": "신입"})
        self.assertTrue(args["use_profile"])
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["query"], "SQL Python")
        self.tool("search_jobs", mode="refine", add_locations=["경기"])
        d.ask("경기도까지 포함해줘")
        self.assertEqual(d.profile["_search"]["args"]["filters"], dict(args["filters"], location="서울, 경기"))
        for message in ("서울에서 SQL을 공부하고 싶어", "서울에서 데이터 분석을 하고 싶지 않아",
                        "부산에서 일했고 서울에서 데이터 분석을 하고 싶어"):
            self.assertEqual(interest_scope(message), {})

    def test_answer_with_duplicate_preferences_keeps_location_for_this_search(self):
        profile = {}
        chat("취업하고 싶어", profile)
        scope = {"location": "서울", "role": "데이터 분석"}
        self.tool("search_jobs", filters=scope, profile_update={
            "skills": ["SQL"], "career": "신입", "preferences": scope})
        chat("서울에서 데이터 분석을 하고 싶어. SQL은 배웠고 신입이야.", profile)
        args = self.jobs.search_jobs.call_args.kwargs
        self.assertEqual(args["filters"], dict(scope, career="신입"))
        self.assertEqual(args["query"], "SQL")
        self.assertNotIn("location", profile.get("required_filters", {}))

    def test_separate_profile_and_recommendation(self):
        profile = {"projects": ["비공개 프로젝트"]}
        self.tool("save_profile", career="신입", skills=["SQL", "Python"], certificates=["SQLD"],
                  required_filters={"location": "서울", "employment_type": "정규직"})
        chat("신입이고 SQL과 Python, SQLD가 있어. 서울에서만 일할 수 있고 정규직이면 좋겠어.", profile)
        self.jobs.search_jobs.assert_not_called()
        self.assertEqual(profile["required_filters"], {"location": "서울"})
        self.assertEqual(profile["preferences"], {"employment_type": ["정규직"]})

        self.tool("search_jobs")
        self.answer("추천 공고입니다.")
        reply = chat("나한테 맞는 공고 찾아줘", profile)
        self.jobs.search_jobs.assert_called_once_with(
            query="정규직 SQL Python SQLD", top_k=20, include_reserve=True, filters={"location": "서울", "career": "신입"},
            profile={"career": "신입"})
        self.assertIn("필수 조건", reply["answer"])
        self.assertNotIn("비공개 프로젝트", str(self.requests))
        self.assertNotIn("비공개 프로젝트", reply["answer"])

    def test_wish_uses_existing_profile(self):
        self.tool("search_jobs")
        self.answer("추천 공고입니다.")
        reply = chat("저도 취업하고 싶어요!", {"skills": ["Python"]})
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["query"], "Python")
        self.assertEqual(reply["sources"], [SOURCE])

    def test_intro_and_job_request_select_search_and_keep_role_and_profile(self):
        profile = {}
        self.tool("search_jobs", filters={"role": "DB 엔지니어"}, top_k=3,
                  profile_update={"career": "경력", "experience_years": 2, "skills": ["Java", "SQL"],
                                  "certificates": ["정보처리기사", "빅데이터분석기사", "ADsP", "SQLD"]})
        reply = chat("DB엔지니어 경력 2년, 스택은 java SQL 전반 사용가능, 정보처리기사 빅데이터분석기사 "
                     "ADsP SQLD 보유중 각종 프로젝트 수상 경력 다수\nDB 엔지니어 채용공고 3개 찾아줘", profile)
        self.assertEqual(self.requests[0]["tool_choice"], {"type": "function", "name": "search_jobs"})
        self.jobs.search_jobs.assert_called_once()
        args = self.jobs.search_jobs.call_args.kwargs
        self.assertEqual(args["filters"], {"career": "경력", "role": "DB 엔지니어"})
        self.assertEqual(args["profile"]["experience_years"], 2)
        self.assertEqual(reply["search_context"]["args"]["top_k"], 3)
        self.assertEqual(profile["certificates"], ["정보처리기사", "빅데이터분석기사", "ADsP", "SQLD"])
        self.assertNotIn("certificates", args)

    def test_save_only_cancels_pending_recommendation(self):
        profile = {}
        chat("취업하고 싶어", profile)
        self.tool("save_profile", skills=["SQL"])
        reply = chat("SQL 사용 가능해. 공고 추천하지 말고 프로필에 저장만 해줘.", profile)
        self.assertEqual(self.requests[0]["tool_choice"], "auto")
        self.assertEqual(profile["skills"], ["SQL"])
        self.assertNotIn("_asking_interest", profile)
        self.jobs.search_jobs.assert_not_called()
        self.assertEqual(reply["sources"], [])

    def test_save_only_does_not_search_even_if_the_model_selects_search(self):
        profile = {}
        self.tool("search_jobs", profile_update={"skills": ["SQL"]}, filters={"role": "DBA"})
        reply = chat("SQL 사용 가능해. 공고는 추천하지 말고 프로필에 저장만 해 줘.", profile)
        self.assertEqual(profile["skills"], ["SQL"])
        self.assertFalse(reply["sources"])
        self.jobs.search_jobs.assert_not_called()

    def test_profile_mention_does_not_force_search_for_statistics(self):
        self.tool("get_skill_stats", skill="SQL")
        self.jobs.get_skill_stats.return_value = dict(skill="SQL", matched=4, total=10, rate=0.4)
        chat("저는 SQL 사용 가능해요. SQL을 쓰는 공고 비율이 얼마야?", {})
        self.assertEqual(self.requests[0]["tool_choice"], "auto")
        self.jobs.search_jobs.assert_not_called()

    def test_job_title_is_not_a_statement_about_my_projects(self):
        for role in ("프로젝트 매니저", "풀스택"):
            self.jobs.search_jobs.return_value = [dict(SOURCE, role=role)]
            self.tool("search_jobs", filters={"role": role})
            self.answer("검색 결과")
            reply = chat(f"{role} 공고 찾아줘", {"skills": ["SQL"]})
            self.assertEqual(reply["answer"], "검색 결과")
            self.assertEqual(self.jobs.search_jobs.call_args.kwargs["query"], "")
        self.jobs.get_job_details.assert_not_called()

    def test_search_without_fit_evidence_does_not_rank_even_if_model_requests_it(self):
        from agent.dialog import Dialog
        for profile in ({}, {"career": "신입", "major": "컴퓨터공학", "skills": [" "]},
                        {"certificates": [""], "projects": ["  "]}):
            with self.subTest(profile=profile):
                d = Dialog(chat, None, None)
                d.profile.update(profile)
                self.tool("search_jobs", use_profile=True, top_k=3,
                          filters={"role": "백엔드", "career": "신입", "location": "서울경기권"})
                reply = d.ask("서울경기권 백엔드 신입 공고 3개 찾아줘")["reply"]
                self.assertEqual(reply["status"], "ok")
                self.assertNotIn("0%", reply["answer"])
                self.assertEqual(d.jobs, [SOURCE])
                args = self.jobs.search_jobs.call_args.kwargs
                self.assertEqual(args["top_k"], 3)
                self.assertNotIn("include_reserve", args)
                self.assertEqual(args["filters"]["location"], "서울경기권")
                self.tool("search_jobs", mode="within_results", certificates=["정보처리기사"],
                          requirement_type="preferred")
                followup = d.ask("그중 정보처리기사 우대만")["reply"]
                self.assertEqual(self.jobs.search_jobs.call_args.kwargs["within_ids"], [42])
                self.assertNotIn("0%", followup["answer"])
                self.assertNotIn("정보처리기사", d.profile["certificates"])
        self.jobs.get_job_details.assert_not_called()

    def test_combined_intro_and_search(self):
        profile = {}
        self.tool("search_jobs", query="Java", use_profile=True,
                  filters={"location": "부산", "employment_type": "인턴"},
                  profile_update={"skills": ["java"], "required_filters": {"location": "부산"},
                                  "preferences": {"employment_type": "인턴"}})
        self.answer("부산 채용공고입니다.")
        chat("부산에서만 일할 수 있고 인턴이면 좋겠어. Java 할 줄 알아. 맞춤 추천해 줘", profile)
        self.jobs.search_jobs.assert_called_once_with(
            query="Java 인턴", top_k=20, include_reserve=True, filters={"location": "부산"}, profile={})
        self.assertEqual(profile["skills"], ["java"])

    def test_portfolio_alone_ranks_jobs_and_keeps_selection_and_v3_sources(self):
        profile = {}
        self.tool("search_jobs", profile_update={"skills": ["SQL"], "projects": ["SQL로 매출 분석 수행", "R 강의 수강"]})
        hits = [dict(SOURCE, posting_job_id=i, company=f"기업{i}") for i in (11, 12, 13, 14, 15)]
        self.jobs.search_jobs.return_value = hits

        def detail(job_id):
            source = next(h for h in hits if h["posting_job_id"] == job_id)
            required = {11: [], 12: ["Python"], 13: ["SQL", "R"], 14: ["SQL"], 15: ["SQL"]}[job_id]
            reqs = [dict(kind="required", name=s, evidence=s + " 필수", applies_to="공통") for s in required]
            reqs.append(dict(kind="preferred", name="SQL", evidence="SQL 우대", applies_to="공통"))
            return dict(source, requirements=reqs)

        self.jobs.get_job_detail.side_effect = detail
        reply = chat("제 포트폴리오예요. SQL로 매출 분석을 했고 R 강의를 수강했어요.", profile)
        self.assertEqual(self.requests[0]["tool_choice"]["name"], "search_jobs")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["query"], "SQL")
        self.assertEqual(self.jobs.get_job_detail.call_count, 5)
        self.assertEqual([row["posting_job_id"] for row in reply["sources"]], [14, 15, 13, 12, 11])
        self.assertEqual(reply["sources"][0], hits[3])
        self.assertEqual(set(reply["sources"][0]), set(SOURCE))
        self.assertEqual(reply["checks"], [])
        self.assertIsNone(reply["stats"])
        self.assertIn("1. 기업14", reply["answer"])
        self.assertIn("직무적합도 75%", reply["answer"])
        self.assertIn("확인 필요 1건", reply["answer"])
        self.assertNotIn("매출 분석", reply["answer"])
        self.tool("analyze_skills")
        selected = reply["sources"][0]["posting_job_id"]
        analysis = chat("이 공고 지원 조건이 나랑 맞아?", profile, selected)
        self.assertIn("직무적합도 100%", analysis["answer"])
        self.jobs.get_job_detail.assert_called_with(14)

    def test_skill_only_and_direct_work_share_scores_with_detail(self):
        text = "SQL 데이터 추출·가공 경험"
        self.jobs.search_jobs.return_value = [dict(SOURCE, posting_job_id=1)]
        self.jobs.get_job_detail.return_value = dict(SOURCE, posting_job_id=1, requirements=[
            dict(kind="required", name="SQL", evidence=text, applies_to="공통")])
        for profile, percent in [({"skills": ["SQL"]}, 50),
                                 ({"projects": ["SQL로 데이터를 추출하고 가공했습니다"]}, 100)]:
            self.tool("search_jobs", query="데이터 분석", use_profile=True, top_k=1)
            result = chat("나한테 맞는 데이터 분석 공고 추천해줘", profile)
            self.tool("analyze_skills")
            detail = chat("지원 조건 분석", profile, 1)
            for answer in (result, detail):
                self.assertIn(f"직무적합도 {percent}%", answer["answer"])

    def test_requested_years_missing_from_tool_are_only_a_search_filter(self):
        from agent.search_context import check_search_request

        profile = {"certificates": ["SQLD"]}
        self.tool("search_jobs", filters={"role": "DBA", "career": "경력"}, use_profile=True)
        reply = chat("보유 자격증을 고려해서 나에게 맞는 DBA 경력 2년 공고 5개 추천해줘", profile)
        filters = self.jobs.search_jobs.call_args.kwargs["filters"]
        self.assertEqual(filters, dict(role="DBA", career="경력", experience_years=2))
        self.assertEqual(reply["search_context"]["args"]["filters"], filters)
        self.assertNotIn("experience_years", profile)
        for text in ("경력 2년 이상 공고", "경력 2년 5개월", "경력 2년에서 5년 공고",
                     "경력 2년 공고 말고 신입", "프로젝트 기간 2년 공고"):
            with self.subTest(text=text):
                args = {}
                check_search_request(args, text)
                self.assertNotIn("experience_years", args.get("filters", {}))

    def test_technical_credit_does_not_confirm_years_in_recommendation(self):
        text = "Kotlin 또는 Java 기반의 서비스 개발 경험이 3년 이상이신 분"
        self.jobs.get_job_detail.return_value = dict(SOURCE, requirements=[
            dict(kind="required", name="Java", evidence=text, applies_to="공통")])
        self.tool("search_jobs", use_profile=True, filters={"career": "신입"})
        result = chat("내게 맞는 신입 공고 추천해줘", {"projects": ["Java로 API 개발"]})
        self.assertIn("직무적합도 100%", result["answer"])
        self.assertIn("요구 기간은 확인", result["answer"])
        self.assertIn("3년", result["answer"])
        self.assertNotIn("100점 역량", result["answer"])

    def test_personal_years_survive_partial_tool_updates_and_project_durations(self):
        from rag.recommend import conditions, eligible

        msg = ("DBA 경력 2년이야. MySQL 데이터베이스를 2년간 운영했고 AWS RDS에서 백업과 복구를 직접 수행했어. "
               "SQL과 Python을 쓰고 SQLD 보유했어. 나한테 맞는 DBA 공고 3개 추천해줘.")
        for update in ({"experience_years": 2}, {"career": "경력"}, {}, {"experience_years": 5}):
            with self.subTest(update=update):
                self.tool("search_jobs", use_profile=True, filters={"role": "DBA"}, profile_update=update)
                profile = {}
                reply = chat(msg, profile)
                self.assertEqual(reply["status"], "ok")
                self.assertEqual((profile.get("career"), profile.get("experience_years")), ("경력", 2))
                args = self.jobs.search_jobs.call_args.kwargs
                scope = conditions(args["filters"], args["profile"])
                self.assertEqual(reply["search_career"], "경력")
                self.assertIn("경력 2년", reply["answer"])
                row = dict(SOURCE, career="경력", experienced_min_years=2)
                self.assertTrue(eligible(row, scope))
                self.assertFalse(eligible(dict(row, experienced_min_years=5), scope))

    def test_same_work_has_stable_skill_query_and_score_with_partial_tool_arguments(self):
        work = "MySQL 데이터베이스를 2년간 운영했고 AWS RDS에서 백업과 복구를 직접 수행했어"
        message = (f"DBA 경력 2년이야. {work}. SQL과 Python을 쓰고 SQLD 보유했어. "
                   "나한테 맞는 DBA 공고 3개 추천해줘.")
        job = dict(SOURCE, role="자바 개발자", career="경력")
        self.jobs.search_jobs.return_value = [job]
        self.jobs.get_job_detail.return_value = dict(job, requirements=[
            dict(kind="required", name=text, evidence=text, applies_to="공통") for text in (
                "웹 솔루션 개발(필수) : Spring Boot, Java, MyBatis",
                "데이터베이스(DBMS) : Oracle, MariaDB(MySQL), CUBRID, PostgreSQL 등 사용 경험",
            )])
        for skills in ([], ["SQL", "Python"], ["MySQL", "SQL", "Python"],
                       ["python", "sql", "mysql", "MySQL"], ["SQL", "AWS", "Python"]):
            with self.subTest(skills=skills):
                self.tool("search_jobs", use_profile=True, filters={"role": "DBA"}, profile_update={
                    "skills": skills, "certificates": ["SQLD"], "projects": ["MySQL 데이터베이스를 2년간 운영했어"]})
                profile = {}
                result = chat(message, profile)
                self.assertEqual(profile["skills"], ["MySQL", "SQL", "Python"])
                self.assertEqual(profile["projects"], [work])
                args = self.jobs.search_jobs.call_args.kwargs
                self.assertEqual(args["query"], "MySQL SQL Python SQLD")
                self.assertNotIn("skills", args)
                self.assertIn("직무적합도 25%", result["answer"])
                self.tool("analyze_skills")
                detail = chat("이 공고 지원 조건 분석해줘", profile, 42)
                self.assertIn("직무적합도 25%", detail["answer"])
                self.assertEqual(detail["checks"][1]["result"], "unknown")

    def test_explicit_skill_recovery_is_conservative(self):
        from agent.profile import recover_profile

        for message in ("팀원이 MySQL을 운영했어", "MySQL을 운영하고 싶어", "MySQL을 운영하지 않았어",
                        "MySQL 운영 강의를 수강했어", "MySQL을 운영한 적이 없어", "MySQL을 운영하는 공고 찾아줘",
                        "MySQL이나 PostgreSQL을 사용하는 회사", "SQL Server를 운영했어", "SQLD를 보유했어",
                        "보유 기술은 SQL Server입니다", "보유 기술은 Python 강의로 공부할 예정이야",
                        "Python을 쓰고 싶어", "AWS RDS에서 백업과 복구를 직접 수행했어", "제가 MySQL을 운영했나요?"):
            with self.subTest(message=message):
                changes = {}
                recover_profile(changes, message)
                self.assertFalse(changes.get("skills"))
        changes = {"skills": ["Docker", "postgresql"]}
        recover_profile(changes, "PostgreSQL을 1.5년간 직접 운영했습니다. Redis를 사용했어요.")
        self.assertEqual(changes["skills"], ["PostgreSQL", "Redis", "Docker"])
        changes = {}
        recover_profile(changes, "보유 기술은 MySQL, SQL, Python이고 SQLD가 있어. AWS RDS에서 백업을 수행했어.")
        self.assertEqual(changes["skills"], ["MySQL", "SQL", "Python"])

    def test_cloud_environment_and_explicit_skill_are_distinct(self):
        from agent.profile import recover_profile, remember

        work = "AWS RDS에서 백업과 복구를 직접 수행했어"
        changes = {"skills": ["AWS", "AWS RDS", "Docker"]}
        recover_profile(changes, work)
        self.assertEqual(changes, {"skills": ["Docker"], "projects": [work]})
        profile = {"skills": ["AWS"]}
        remember(profile, changes, work)
        self.assertEqual(profile["skills"], ["AWS", "Docker"])
        changes = {}
        recover_profile(changes, "AWS를 직접 운영했습니다. " + work)
        self.assertEqual(changes["skills"], ["AWS"])

    def test_old_profile_years_apply_unless_the_user_switches_track(self):
        from rag.recommend import conditions

        profile = {"experience_years": 2, "skills": ["SQL"]}
        self.assertEqual(conditions({}, profile), {"track": "경력", "years": 2})
        self.assertEqual(conditions({"career": "신입"}, profile), {"track": "신입", "years": None})
        self.assertEqual(conditions({}, {"experience_years": 0}), {"track": None, "years": None})
        self.tool("search_jobs", use_profile=True, filters={"role": "DBA"})
        reply = chat("나한테 맞는 DBA 공고 추천해줘", profile)
        self.assertEqual(reply["search_career"], "경력")
        self.assertIn("경력 2년", reply["answer"])
        profile["_search"] = reply["search_context"]  # 통합 화면이 다음 질문에 넘기는 검색 상태
        self.tool("search_jobs", mode="refine", filters={"career": "신입"})
        reply = chat("경력직 말고 신입으로 지원 가능한 공고만 다시 골라줘", profile)
        self.assertEqual(reply["search_career"], "신입")
        self.assertNotIn("경력 2년", reply["answer"])
        self.assertEqual(profile["experience_years"], 2)

    def test_save_only_recovers_total_years_but_not_work_or_job_requirements(self):
        for text, expected in (("저는 경력 3.5년이고 MySQL을 2년 운영했어요", 3.5),
                               ("DBA 경력 2년입니다. MySQL을 1년 운영했어요", 2),
                               ("MySQL을 2년간 운영했어요", None),
                               ("친구는 경력 3년이야", None),
                               ("공고 지원 조건이 경력 3년이야", None),
                               ("경력 3년 이상 공고", None),
                               ("경력 2년이 아니라 5년이야", None)):
            with self.subTest(text=text):
                self.tool("save_profile")
                profile = {}
                chat(text + ". 저장만 해줘", profile)
                self.assertEqual(profile.get("experience_years"), expected)
        self.jobs.search_jobs.assert_not_called()

    def test_task_duration_cannot_replace_existing_total_experience(self):
        profile = {"career": "경력", "experience_years": 5}
        self.tool("save_profile", experience_years=2)
        chat("MySQL을 2년간 운영했어. 저장만 해줘", profile)
        self.assertEqual(profile["experience_years"], 5)
        self.assertEqual(profile["projects"], ["MySQL을 2년간 운영했어"])

    def test_profile_request_before_or_after_the_role_uses_personal_search(self):
        for prompt in ("서울과 경기에서 내가 지원할 신입 백엔드 공고 5개 추천해줘.",
                       "신입 프론트엔드 엔지니어 공고 다섯 개를 내 스펙에 맞게 추천해줘.",
                       "데이터 분석 공고를 제 프로필에 맞춰 찾아주세요."):
            with self.subTest(prompt=prompt):
                self.tool("search_jobs", filters={"career": "신입"})
                reply = chat(prompt, {"skills": ["SQL"]})
                self.assertEqual(self.requests[-1]["tool_choice"]["name"], "search_jobs")
                self.assertEqual(self.jobs.search_jobs.call_args.kwargs["query"], "SQL")
                self.assertIn("직무적합도", reply["answer"])
        self.tool("analyze_skills")
        chat("내가 지원할 이 공고의 지원 조건을 분석해줘", {"skills": ["SQL"]}, 42)
        self.assertEqual(self.requests[-1]["tool_choice"], "auto")

    def test_db_engineer_and_certificate_score_consistent_with_detail(self):
        hits = [dict(SOURCE, posting_job_id=1), dict(SOURCE, posting_job_id=2, role="[핀다] DBA")]
        self.jobs.search_jobs.return_value = hits
        self.jobs.certificate_scores.return_value = {"sql": (50, "SQLD")}
        self.jobs.get_job_detail.side_effect = lambda jid: dict(hits[jid-1], requirements=[
            dict(kind="required", name=t, evidence=t, applies_to="공통")
            for t in (["SQL 데이터 추출·가공", "Python 분석"] if jid == 1 else ["DB 운영 경험"])])
        self.tool("search_jobs", query="DB 엔지니어", use_profile=True, top_k=2)
        profile = {"certificates": ["SQLD"]}
        reply = chat("DB 엔지니어 공고 추천해줘", profile)
        self.jobs.certificate_scores.assert_called_once_with(["SQLD"])
        self.assertEqual(reply["search_context"]["ids"], [2, 1])
        self.assertIn("관련 직무 · 직무적합도 25%", reply["answer"])
        self.assertIn("SQLD", reply["answer"])
        self.assertNotIn("_cert_scores", profile)
        self.tool("analyze_skills")
        self.assertIn("직무적합도 25%", chat("지원 조건 분석", profile, 1)["answer"])

    def test_personal_ranking_keeps_only_displayed_ids_and_scores_unknown_as_zero(self):
        hits = [dict(SOURCE, posting_job_id=i) for i in range(1, 21)]
        self.jobs.search_jobs.return_value = hits

        def detail(jid):
            topics = ["Git"] if jid == 19 else ["SQL", "Java", "Linux"]
            reqs = [dict(kind="required", name=t, evidence=t, applies_to="공통") for t in topics]
            return dict(SOURCE, posting_job_id=jid, requirements=reqs)

        self.jobs.get_job_detail.side_effect = detail
        self.tool("search_jobs", use_profile=True, query="SQL", top_k=2)
        reply = chat("내게 맞는 공고 2개 추천해줘", {"projects": ["Git 강의 수강", "SQL 쿼리 작성"]})
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["top_k"], 20)
        self.jobs.get_job_details.assert_called_once_with(list(range(1, 21)))
        self.assertEqual([h["posting_job_id"] for h in reply["sources"]], [19, 1])
        self.assertEqual(reply["search_context"]["ids"], [19, 1])
        self.assertEqual(reply["search_context"]["args"]["top_k"], 2)
        self.assertIn("직무적합도 50%", reply["answer"])
        self.assertIn("직무적합도 33.3%", reply["answer"])

    def test_personal_ranking_expands_only_when_needed_from_one_search(self):
        # 실제 검색 함수를 호출하되 벡터 생성과 DB만 대체한다.
        self.jobs.search_jobs.side_effect = real_jobs.search_jobs
        rows = []
        for i in range(1, 66):
            text = "SQL" if i in (21, 22, 61) else "학력 대졸 이상"
            req = dict(kind="required", name=text, evidence=text, applies_to="공통", similarity=1-i/100)
            rows.append(dict(SOURCE, posting_job_id=i, requirements=[req]))
        self.jobs.get_job_detail.side_effect = lambda jid: rows[jid-1]
        with (
            patch.object(real_jobs.vectors, "query_vector", return_value=("model", [1])) as vector,
            patch.object(real_jobs, "candidates", return_value=rows) as candidates,
        ):
            self.tool("search_jobs", use_profile=True, query="SQL", top_k=2)
            reply = chat("나에게 맞는 공고 2개 추천해줘", {"skills": ["SQL"]})
            vector.assert_called_once()
            candidates.assert_called_once()
            self.assertEqual(reply["search_context"]["ids"], [21, 22])
            self.assertEqual(reply["search_context"]["args"]["top_k"], 2)
            self.assertEqual(self.jobs.get_job_details.call_count, 2)
            self.assertEqual(self.jobs.get_job_details.call_args.args[0], list(range(21, 61)))

            # 첫 20개에서 충분히 찾은 경우에는 추가 상세 조회가 필요 없다.
            self.jobs.get_job_details.reset_mock()
            rows[0]["requirements"][0].update(name="SQL", evidence="SQL")
            self.tool("search_jobs", use_profile=True, query="SQL", top_k=1)
            next_reply = chat("나에게 맞는 공고 1개 추천해줘", {"skills": ["SQL"]})
            self.assertEqual(next_reply["search_context"]["ids"], [1])
            self.jobs.get_job_details.assert_called_once_with(list(range(1, 21)))
            self.assertEqual(len(real_jobs.search_jobs("SQL", top_k=2)), 2)

    def test_scored_role_group_precedes_a_higher_scoring_adjoining_job(self):
        self.jobs.search_jobs.return_value = [SOURCE, dict(SOURCE, posting_job_id=43, role="서버 개발자")]
        self.jobs.get_job_detail.side_effect = lambda jid: dict(SOURCE, posting_job_id=jid, requirements=[
            dict(kind="required", name=t, evidence=t, applies_to="공통")
            for t in (["SQL"] if jid == 42 else ["Java"])])
        self.tool("search_jobs", filters={"role": "백엔드"}, use_profile=True)
        reply = chat("백엔드 공고 추천해줘", {"skills": ["SQL"]})
        self.assertEqual(reply["search_context"]["ids"], [43, 42])
        self.assertEqual(reply["related_job_ids"], [42])
        self.assertIn("서버 개발자 — 직무적합도 0%", reply["answer"])
        self.assertIn("관련 직무 · 직무적합도 50%", reply["answer"])

    def test_related_ids_follow_only_displayed_cards_and_keep_tie_order(self):
        self.jobs.search_jobs.return_value = [
            dict(SOURCE, posting_job_id=jid, role=title)
            for jid, title in [(8, "영업"), (9, "서버 개발자"), (6, "데이터 분석"), (3, "마케팅")]
        ]
        self.tool("search_jobs", filters={"role": "백엔드"}, use_profile=True, top_k=3)
        reply = chat("백엔드 공고 3개 추천해줘", {"skills": ["SQL"]})
        self.assertEqual(reply["search_context"]["ids"], [9, 8, 6])
        self.assertEqual(reply["related_job_ids"], [8, 6])
        self.assertIn("나머지 2건은 관련 직무", reply["answer"])
        self.assertNotIn("마케팅", reply["answer"])
        self.assertEqual(reply["answer"].count("관련 직무 · 직무적합도"), 2)

    def test_direct_dba_including_unrated_precedes_related_roles(self):
        self.jobs.search_jobs.return_value = [
            dict(SOURCE, posting_job_id=i, role=role) for i, role in
            [(1, "DBA"), (2, "데이터 분석"), (3, "데이터 분석"), (4, "DB 엔지니어")]]

        def detail(jid):
            text = {1: "학력 대졸 이상", 2: "SQL", 3: "Java", 4: "Python"}[jid]
            req = dict(kind="required", name=text, evidence=text, applies_to="공통")
            return dict(SOURCE, posting_job_id=jid, requirements=[req])

        self.jobs.get_job_detail.side_effect = detail
        self.tool("search_jobs", query="DB 엔지니어", use_profile=True, top_k=4)
        reply = chat("DB 엔지니어 추천해줘", {"skills": ["SQL"]})
        self.assertEqual(reply["search_context"]["ids"], [4, 1, 2, 3])
        self.assertEqual(reply["related_job_ids"], [2, 3])
        self.assertIn("관련 직무 · 직무적합도 0%", reply["answer"])
        self.assertIn("산정을 보류한 공고 1건", reply["answer"])
        self.assertIn("2. 예시기업 · DBA — 직무적합도 산정 보류", reply["answer"])
        self.assertNotIn("목록 끝", reply["answer"])

    def test_office_roles_with_only_eligibility_are_not_replaced_by_unrelated_scores(self):
        self.jobs.search_jobs.return_value = [
            dict(SOURCE, posting_job_id=i, role=role) for i, role in
            [(1, "일반 사무"), (2, "사무보조"), (3, "기술영업"), (4, "개발자")]]

        def detail(jid):
            text = {1: "학력 대졸 이상", 2: "경력 무관", 3: "Excel", 4: "Java"}[jid]
            return dict(SOURCE, posting_job_id=jid, requirements=[
                dict(kind="required", name=text, evidence=text, applies_to="공통")])

        self.jobs.get_job_detail.side_effect = detail
        self.tool("search_jobs", filters={"role": "사무직"}, use_profile=True, top_k=2)
        reply = chat("사무직 공고 2개 추천해줘", {"skills": ["Excel"]})
        self.assertEqual(reply["search_context"]["ids"], [1, 2])
        self.assertEqual(reply["related_job_ids"], [])
        self.assertIn("모두 직무적합도 산정을 보류", reply["answer"])
        self.assertNotIn("0%", reply["answer"])

    def test_alternatives_keep_similarity_order_when_role_is_unavailable(self):
        self.jobs.search_jobs.return_value = [
            dict(SOURCE, posting_job_id=i, role=role, similarity=score) for i, role, score in
            [(7, "ML Engineer", .55), (8, "마케터", .45), (9, "경영지원", .21)]]
        def detail(jid):
            text = {7: "Python", 8: "대졸 이상", 9: "Excel"}[jid]
            req = dict(kind="required", name=text, evidence=text, applies_to="공통")
            return dict(SOURCE, posting_job_id=jid, requirements=[req])

        self.jobs.get_job_detail.side_effect = detail
        self.tool("search_jobs", filters={"role": "데이터 분석"}, use_profile=True, top_k=2)
        reply = chat("데이터 분석 공고 2개 추천해줘", {"skills": ["Excel"]})
        self.assertEqual(reply["search_context"]["ids"], [7, 8])
        self.assertEqual(reply["related_job_ids"], [7, 8])
        self.assertIn("직무군 공고는 없어요", reply["answer"])
        self.assertIn("유사도 순서", reply["answer"])

    def test_missing_track_is_not_a_zero_score(self):
        self.jobs.get_job_detail.return_value["requirements"][0]["applies_to"] = "신입"
        self.tool("search_jobs", query="SQL", use_profile=True)
        reply = chat("나에게 맞는 공고 추천해줘", {"skills": ["SQL"]})
        self.assertIn("직무적합도 산정 보류", reply["answer"])
        self.assertIn("어느 전형", reply["answer"])
        self.assertNotIn("0%", reply["answer"])

    def test_portfolio_save_only_does_not_search(self):
        self.tool("save_profile", skills=["SQL"])
        profile = {}
        chat("내 포폴에 SQL을 저장만 해 줘", profile)
        self.assertEqual(profile["skills"], ["SQL"])
        self.assertEqual(self.requests[0]["tool_choice"], "auto")
        self.jobs.search_jobs.assert_not_called()

    def test_portfolio_with_unverified_requirements_preserves_search_order(self):
        hits = [dict(SOURCE, posting_job_id=i) for i in (99, 42)]
        self.jobs.search_jobs.return_value = hits
        self.jobs.get_job_detail.side_effect = lambda jid: dict(
            self.jobs.get_job_detail.return_value, posting_job_id=jid)
        self.tool("search_jobs", profile_update={"skills": ["Python"]})
        reply = chat("제 이력서예요. Python을 할 줄 알아요.", {})
        self.assertIn("검색 순서를 유지", reply["answer"])
        self.assertEqual(reply["sources"], hits)
        self.assertEqual(reply["answer"].count("확인 필요 1건"), 2)
        self.assertNotIn("미충족 1건", reply["answer"])

    def test_one_off_override_and_isolation(self):
        profile = {"skills": ["SQL"], "required_filters": {"location": "서울"}}
        self.tool("search_jobs", use_profile=True, filters={"location": "대전"})
        chat("이번에는 대전에서 내 기술에 맞는 공고를 찾아줘", profile)
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["filters"], {"location": "대전"})
        self.assertEqual(profile["required_filters"]["location"], "서울")
        self.tool("search_jobs", use_profile=True)
        chat("나에게 맞는 공고 찾아줘", profile)
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["filters"], {"location": "서울"})
        self.jobs.search_jobs.reset_mock()
        self.tool("search_jobs", use_profile=True)
        self.assertIn("어떤 일", chat("나한테 맞는 공고 찾아줘", {})["answer"])
        self.jobs.search_jobs.assert_not_called()

    def test_preference_change_and_no_match_do_not_relax_constraints(self):
        profile = {"skills": ["SQL"], "required_filters": {"location": "서울"}}
        self.tool("save_profile", skills=["sql", "Python"], preferences={"location": "부산"})
        chat("SQL이랑 Python도 써. 이제 부산을 선호해", profile)
        self.assertEqual(profile["skills"], ["SQL", "Python"])
        self.assertEqual(profile["required_filters"], {})
        self.tool("search_jobs", use_profile=True)
        self.jobs.search_jobs.return_value = []
        reply = chat("나한테 맞는 공고 찾아줘", profile)
        self.assertEqual(reply["status"], "no_data")
        self.jobs.search_jobs.assert_called_once_with(
            query="부산 SQL Python", filters={}, top_k=20, include_reserve=True, profile={})

    def test_statistics_ignore_personal_filters(self):
        profile = {"career": "신입", "required_filters": {"location": "서울"}, "skills": ["SQL"]}
        self.tool("get_skill_stats", skill="Python")
        self.jobs.get_skill_stats.return_value = dict(skill="Python", matched=1, total=2, rate=0.5)
        chat("전체 공고에서 Python 비율은?", profile)
        self.jobs.get_skill_stats.assert_called_once_with(skill="Python")

    def test_beginner_from_work_conditions_to_roadmap(self):
        profile = {}
        self.tool("save_profile", required_filters={"location": "서울"},
                  preferences={"employment_type": "정규직"})
        goal = chat("서울에서만 일할 수 있고 정규직이면 좋겠어요.", profile)
        self.assertIn("공부", goal["answer"])
        self.jobs.search_jobs.assert_not_called()
        self.jobs.search_jobs.return_value = [
            dict(SOURCE, posting_job_id=107, role="영업", excerpt="고객 상담"),
            dict(SOURCE, posting_job_id=108, role="영업", excerpt="고객 관리"),
            SOURCE, dict(SOURCE, posting_job_id=56, role="마케팅"),
            dict(SOURCE, posting_job_id=89, role="웹 개발"),
        ]
        choices = chat("공부", profile)
        self.assertEqual([row["posting_job_id"] for row in choices["sources"]], [107, 42, 56])
        self.assertIn("SQL 활용 필수", choices["answer"])
        self.assertIn("서울", choices["answer"])
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["filters"], {"location": "서울"})
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["query"], "정규직")
        self.assertNotIn("_learning", self.jobs.search_jobs.call_args.kwargs["profile"])
        self.jobs.get_job_detail.assert_not_called()
        self.assertEqual(chat("9번", profile)["sources"], choices["sources"])

        first = chat("2번째 공고에서 내가 충족한 조건은 뭐야?", profile, 42)
        self.jobs.get_job_detail.assert_called_once_with(42)
        self.assertIn("SQL 활용 필수", first["answer"])
        self.assertEqual(first["checks"][0]["result"], "unknown")
        self.assertIn("충족", chat("아직 준비한 게 없어", profile, 42)["answer"])
        missing = chat("SQL은 해 본 적 없어요", profile, 42)
        self.assertEqual(missing["checks"][0]["result"], "unmet")
        self.assertIn("시간", missing["answer"])
        self.roadmap.build_roadmap.assert_not_called()
        self.roadmap.build_roadmap.return_value.update(
            steps=[{"order": 1, "action": "보완", "name": "SQL"}], answer="SQL 기초를 연습하세요.")
        final = chat("주 3시간", profile, 42)
        analysis, public = self.roadmap.build_roadmap.call_args.args
        self.assertEqual(analysis["sources"][0]["posting_job_id"], 42)
        self.assertEqual(analysis["checks"], final["checks"])
        self.assertNotIn("_learning", public)
        self.assertIn("SELECT", final["answer"])
        self.assertIn("주 3시간", final["answer"])
        self.assertEqual(set(final), {"status", "answer", "checks", "sources", "stats"})
        self.assertEqual(len(self.requests), 1)

    def test_study_intent_one_message_and_two_messages(self):
        first = "서울에서만 일할 수 있고 정규직이면 좋겠어요"
        second = "준비한 게 없어서 공부부터 하고 싶어요"
        changes = {"required_filters": {"location": "서울"}, "preferences": {"employment_type": "정규직"}}
        self.tool("search_jobs", profile_update=changes)
        chat(first + ". " + second, {})
        combined = self.jobs.search_jobs.call_args.kwargs

        profile = {}
        self.tool("save_profile", **changes)
        chat(first, profile)
        self.tool("search_jobs", query="공부", filters={"role": "공부"},
                  profile_update={"skills": ["공부"], "preferences": {"role": "공부"}})
        chat(second, profile)
        split = self.jobs.search_jobs.call_args.kwargs
        for key in ("filters", "query", "top_k"):
            self.assertEqual(combined[key], split[key])
        self.assertEqual(split["filters"], {"location": "서울"})
        self.assertEqual(split["query"], "정규직")
        self.assertNotIn("공부", profile.get("skills", []))
        self.assertNotIn("role", profile["preferences"])

    def test_learning_intent_preserves_technical_and_compound_terms(self):
        self.tool("search_jobs", query="SQL 공부")
        chat("SQL 공부부터 하고 싶어", {})
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["query"], "SQL")
        self.tool("search_jobs", query="공부방 운영")
        chat("공부방 운영을 배우고 싶어", {})
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["query"], "공부방 운영")

    def test_learning_request_with_unset_role_and_no_skills(self):
        profile = {}
        self.tool("search_jobs", profile_update={"required_filters": {"location": "부산"}})
        options = chat("부산에서만 일할 수 있어. 스펙은 없고 처음부터 공부하고 싶어.", profile)
        self.assertEqual(options["status"], "ok")
        self.assertIn("직무", options["answer"])
        self.jobs.search_jobs.assert_called_once_with(
            query="", filters={"location": "부산"}, top_k=20, profile={})
        self.assertEqual(profile.get("skills", []), [])

    def test_no_skills_or_direction_and_no_search_results(self):
        profile = {}
        self.assertIn("공부", chat("준비한 게 없어요", profile)["answer"])
        self.assertIn("지역", chat("공부", profile)["answer"])
        self.jobs.search_jobs.assert_not_called()
        self.jobs.search_jobs.return_value = []
        self.tool("search_jobs", profile_update={"required_filters": {"location": "서울"}})
        empty = chat("서울에서만 가능해요", profile)
        self.assertEqual(empty["status"], "no_data")
        self.assertIn("서울", empty["answer"])
        self.assertEqual(self.jobs.search_jobs.call_count, 1)
        self.assertEqual(profile["required_filters"], {"location": "서울"})
        self.assertEqual(chat("아무거나", profile)["status"], "no_data")
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["filters"], {"location": "서울"})

    def test_learning_recalculates_rate_after_confirmation(self):
        profile = {"required_filters": {"location": "서울"}}
        chat("나 일하고 싶어", profile)
        chat("공부", profile)
        first = chat("1번 공고", profile)
        self.assertEqual(first["checks"][0]["result"], "unknown")
        confirmed = chat("네", profile)
        self.assertIn("필수 요건 충족률 100%", confirmed["answer"])
        self.assertEqual(confirmed["checks"][0]["result"], "met")
        self.assertEqual(first["checks"][0]["result"], "unknown")
        self.roadmap.build_roadmap.assert_not_called()

    def test_ask_track_then_required_before_preferred(self):
        profile = {"required_filters": {"location": "서울"}}
        self.jobs.get_job_detail.return_value["requirements"] = [
            {"kind": "preferred", "name": "Excel", "evidence": "Excel 우대", "applies_to": "공통"},
            {"kind": "required", "name": "SQL", "evidence": "SQL 필수", "applies_to": "신입"},
            {"kind": "required", "name": "Java", "evidence": "Java 필수", "applies_to": "경력"},
        ]
        chat("나 일하고 싶어", profile)
        chat("공부", profile)
        self.assertIn("전형", chat("1번", profile)["answer"])
        first = chat("신입", profile)
        self.assertIn("SQL 필수", first["answer"])
        self.assertNotIn("Java", first["answer"])
        second = chat("잘 모르겠어요", profile)
        self.assertIn("Excel", second["answer"])
        result = chat("네", profile)
        self.assertEqual([c["result"] for c in result["checks"]], ["met", "unknown"])
        self.roadmap.build_roadmap.assert_not_called()
        self.assertNotIn("Excel", profile.get("skills", []))

    def test_learning_confirmation_does_not_leak_to_another_job_or_session(self):
        from agent.analysis import analyze_skills

        profile = {"career": "신입"}
        chat("나 일하고 싶어", profile)
        chat("공부", profile)
        chat("데이터 분석", profile)
        chat("아니요", profile)
        self.assertEqual(analyze_skills(42, profile)["checks"][0]["result"], "unmet")
        self.assertEqual(analyze_skills(43, profile)["checks"][0]["result"], "unknown")
        self.assertEqual(analyze_skills(42, {})["checks"][0]["result"], "unknown")
        self.jobs.get_job_detail.return_value["requirements"][0]["evidence"] = "SQL 실무 필수"
        self.assertEqual(analyze_skills(42, profile)["checks"][0]["result"], "unknown")
        chat("상담 종료", profile)
        self.assertNotIn("_learning", profile)
        self.assertEqual(profile["career"], "신입")

    def test_apply_now_keeps_the_regular_search_path(self):
        profile = {"career": "신입"}
        chat("나 일하고 싶어", profile)
        direct = chat("바로 지원", profile)
        self.assertEqual(direct["sources"], [SOURCE])
        self.assertNotIn("_learning", profile)
        self.jobs.get_job_detail.assert_not_called()

    def test_study_first_preserves_preference_and_only_location(self):
        profile = {}
        self.tool("search_jobs", profile_update={
            "career": "신입", "required_filters": {"location": "서울", "employment_type": "정규직"},
        })
        reply = chat("신입이고 서울 근무만 가능해요. 정규직이면 좋겠어요. 공부부터 해보고 싶어요.", profile)
        self.assertEqual(reply["status"], "ok")
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["filters"], {"location": "서울", "career": "신입"})
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["query"], "정규직")
        self.assertNotIn("지원할 공고를 찾을까요", reply["answer"])

    def test_skipping_remainder_does_not_invent_missing_experience(self):
        profile = {"career": "신입"}
        reqs = self.jobs.get_job_detail.return_value["requirements"]
        reqs.append(dict(reqs[0], name="Python", evidence="Python 필수"))
        chat("나 일하고 싶어", profile)
        chat("공부", profile)
        chat("1번 공고", profile)
        chat("아니요", profile)
        question = chat("나머지 건너뛰기", profile)
        self.assertIn("시간", question["answer"])
        self.assertEqual([c["result"] for c in question["checks"]], ["unmet", "unknown"])
        self.assertIn("시간", chat("주 0시간", profile)["answer"])
        self.roadmap.build_roadmap.assert_not_called()
        chat("건너뛰기", profile)
        self.assertEqual(self.roadmap.build_roadmap.call_args.args[0]["checks"], question["checks"])

    def test_known_skill_needs_no_question_or_plan(self):
        profile = {"skills": ["SQL"]}
        self.tool("search_jobs")
        chat("어떤 직무부터 공부하고 싶어요", profile)
        reply = chat("1번 공고", profile)
        self.assertEqual(reply["checks"][0]["result"], "met")
        self.roadmap.build_roadmap.assert_not_called()
        self.jobs.get_job_detail.assert_called_once_with(42)

    def test_exploration_asks_about_work_not_qualifications(self):
        profile = {}
        self.tool("search_jobs")
        first = chat("아직 목표가 없고 공부부터 하고 싶어", profile)
        self.assertIn("근무", first["answer"])
        self.jobs.search_jobs.assert_not_called()
        reply = chat("아무거나", profile)
        self.assertEqual(reply["sources"], [SOURCE])
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["query"], "")
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["filters"], {})
        self.assertNotIn("skills", profile)

    def test_filter_only_search(self):
        self.tool("search_jobs", filters={"career": "신입"})
        self.answer("신입 공고입니다.")
        chat("신입 공고를 보여줘", {})
        self.jobs.search_jobs.assert_called_once_with(
            query="", filters={"career": "신입"}, top_k=5, profile={})

    def test_public_institution_filter(self):
        self.tool("get_skill_stats", skill="Java", filters={"company_size": "공공기관", "role": "전산직"})
        self.jobs.get_skill_stats.return_value = dict(skill="Java", matched=1, total=2, rate=0.5)
        reply = chat("공공기관 전산직 Java 비율은?", {})
        self.jobs.get_skill_stats.assert_called_once_with(
            skill="Java", filters={"company_size": "국내 공공기관·공기업", "role": "전산직"})
        self.assertIn("공공기관·공기업", reply["answer"])

    def test_detail(self):
        self.tool("get_job_detail")
        self.answer("SQL 활용이 필수입니다.")
        reply = chat("필수 조건이 뭐야?", {}, 42)
        self.assertEqual(reply["sources"], [dict(SOURCE, excerpt="[공통 · 필수] SQL 활용 필수")])
        self.assertIn("공통 · 필수", self.requests[1]["input"][-1]["output"])
        self.assertFalse(self.requests[0]["parallel_tool_calls"])

    def test_roadmap_uses_current_analysis(self):
        self.tool("build_roadmap")
        reply = chat("로드맵 알려줘", {}, 42)
        analysis, profile = self.roadmap.build_roadmap.call_args.args
        self.assertEqual(analysis["checks"][0]["result"], "unknown")
        self.assertIn("fit", analysis)
        self.assertEqual(profile, {})
        self.assertEqual(reply["answer"], "SQL 경험을 확인하세요.")
        self.assertEqual(set(reply), {"status", "answer", "sources", "checks", "stats"})

    def test_missing_selection_and_followup(self):
        self.tool("get_job_detail")
        self.assertIn("골라", chat("자세히 보여 줘", {})["answer"])
        self.jobs.get_job_detail.assert_not_called()
        self.answer("어떤 직무를 찾으세요?")
        self.assertEqual(chat("그거", {})["answer"], "어떤 직무를 찾으세요?")

    def test_roadmap_does_not_run_when_job_is_missing(self):
        self.tool("build_roadmap")
        self.jobs.get_job_detail.return_value = None
        self.assertEqual(chat("어떻게 준비해?", {}, 42)["status"], "no_data")
        self.roadmap.build_roadmap.assert_not_called()

    def test_incomplete_model_response_cannot_run_a_tool(self):
        self.tool("search_jobs", query="SQL")
        self.outputs[0].status = "incomplete"
        self.assertEqual(chat("SQL 공고", {})["status"], "error")
        self.jobs.search_jobs.assert_not_called()

    def test_failed_explanation_is_not_an_empty_search(self):
        self.tool("search_jobs", query="SQL")
        self.answer("")
        self.assertEqual(chat("SQL 공고", {})["status"], "error")

    def test_missing_track_preserves_question(self):
        self.tool("build_roadmap")
        self.jobs.get_job_detail.return_value["requirements"][0]["applies_to"] = "경력"
        reply = chat("로드맵을 짜 줘", {}, 42)
        self.assertIn("신입", reply["answer"])
        self.roadmap.build_roadmap.assert_not_called()

    def test_owned_skills_and_preferred_certificate_stay_separate(self):
        self.tool("search_jobs", skills=["Java", "Spring", "SQL"], query="정보처리기사",
                  filters={"career": "신입", "location": "서울"}, requirement_type="preferred",
                  profile_update={"skills": ["Java", "Spring", "SQL"], "certificates": ["정보처리기사"]})
        profile = {}
        reply = chat("Java, Spring, SQL 사용할 줄 알아. 내 프로필에 맞는 서울 신입 정보처리기사 우대 공고 3개 추천해줘.", profile)
        self.assertEqual(reply["status"], "ok")
        self.assertFalse(profile.get("certificates"))
        self.assertEqual(profile["skills"], ["Java", "Spring", "SQL"])
        self.assertEqual(reply["search_context"]["args"]["top_k"], 3)
        args = self.jobs.search_jobs.call_args.kwargs
        self.assertEqual(args["certificates"], ["정보처리기사"])
        self.assertEqual(args["requirement_type"], "preferred")
        self.assertNotIn("skills", args)
        self.assertEqual(args["query"], "")

    def test_certificate_is_a_filter_not_a_topic_or_profile_fact(self):
        self.tool("search_jobs", query="정보처리기사", filters={"location": "서울", "career": "신입"})
        self.answer("결과")
        chat("서울 신입 정보처리기사 우대 공고 찾아줘", {})
        args = self.jobs.search_jobs.call_args.kwargs
        self.assertEqual(args["query"], "")
        self.assertEqual(args["certificates"], ["정보처리기사"])
        self.assertEqual(args["requirement_type"], "preferred")

    def test_profile_certificates_do_not_imply_preferred_requirement(self):
        self.tool("search_jobs", requirement_type="preferred", profile_update={"certificates": ["SQLD", "ADsP"]})
        profile = {}
        chat("SQLD, ADsP를 보유하고 있어. 내 프로필에 맞는 데이터 분석 공고 3개 추천해줘.", profile)
        self.assertEqual(profile["certificates"], ["SQLD", "ADsP"])
        self.assertNotIn("requirement_type", self.jobs.search_jobs.call_args.kwargs)

    def test_past_project_keeps_the_performed_work_and_not_the_request(self):
        task = "Python으로 데이터 분석 프로젝트를 수행하고 머신러닝 분류 모델을 개발했어"
        for prefix, expected in [(task, [task]), ("팀원이 " + task, []), ("Python 프로젝트를 수행할 계획이야", [])]:
            with self.subTest(prefix=prefix):
                profile = {}
                self.tool("search_jobs", profile_update={"skills": ["Python"]})
                chat(prefix + ". 내 프로필에 맞는 데이터 분석 공고 3개 추천해줘.", profile)
                self.assertEqual(profile.get("projects", []), expected)

    def test_dba_work_survives_a_skills_only_tool_call_and_scores_in_both_views(self):
        work = "MySQL 데이터베이스를 2년간 운영했고 AWS RDS에서 백업과 복구를 직접 수행했어"
        profile = {}
        job = dict(SOURCE, role="DBA", career="경력")
        self.jobs.search_jobs.return_value = [job]
        self.jobs.get_job_detail.return_value = dict(job, requirements=[
            dict(kind="required", name=text, evidence=text, applies_to="공통") for text in (
                "MySQL 기반 데이터베이스를 2년 이상 운영해 본 경험이 있는 분",
                "데이터베이스 보안, 백업 및 복구에 대한 이해도가 높은 분",
            )])
        self.tool("search_jobs", filters={"role": "DBA"}, profile_update={
            "career": "경력", "experience_years": 2, "skills": ["MySQL", "SQL", "Python"],
            "certificates": ["SQLD"]})
        result = chat(f"DBA 경력 2년이야. {work}. SQL과 Python을 쓰고 SQLD 보유했어. "
                      "나한테 맞는 DBA 공고 3개 추천해줘.", profile)
        self.assertEqual(profile["projects"], [work])
        self.assertNotIn(work, str(self.jobs.search_jobs.call_args))
        self.assertNotIn(work, str(result["search_context"]))
        self.tool("analyze_skills")
        detail = chat("이 공고 지원 조건 분석해줘", profile, 42)
        for reply in (result, detail):
            self.assertIn("직무적합도 75%", reply["answer"])
        self.assertEqual(detail["checks"][0]["result"], "unknown")

    def test_save_only_recovers_all_work_without_replacing_education_or_inferring_years(self):
        profile = {}
        first = "MySQL을 1.5년간 운영했습니다"
        second = "Node.js로 주문 API를 직접 구현했어요"
        message = f"{first}.{second}. 내 프로필에 저장만 해줘."
        self.tool("save_profile", projects=["Python 강의 수강", first + "."])
        chat(message, profile)
        self.tool("search_jobs")
        chat(message, profile)
        self.assertEqual([s.rstrip(".") for s in profile["projects"]], ["Python 강의 수강", first, second])
        self.assertNotIn("experience_years", profile)
        self.jobs.search_jobs.assert_not_called()

    def test_empty_tool_update_can_still_capture_work(self):
        work = "AWS RDS에서 백업과 복구를 직접 수행했습니다"
        for tool in ("save_profile", "search_jobs"):
            with self.subTest(tool=tool):
                profile = {}
                self.tool(tool)
                chat(work + (". DBA 공고 찾아줘" if tool == "search_jobs" else "."), profile)
                self.assertEqual(profile.get("projects"), [work])

    def test_unchanged_profile_does_not_add_tool_arguments(self):
        for name, question in (("analyze_skills", "이 공고에서 내가 충족하는 조건은 뭐야?"),
                               ("build_roadmap", "그럼 뭘 먼저 준비할까?")):
            with self.subTest(name=name), patch("agent.chat._execute", return_value={"status": "ok"}) as execute:
                self.tool(name)
                profile = {"skills": ["Python"]}
                chat(question, profile, 42)
                execute.assert_called_once_with(name, {}, profile, 42)
                self.assertEqual(profile, {"skills": ["Python"]})

    def test_reanalysis_updates_selected_job_in_one_turn_and_preserves_duration(self):
        from functools import partial
        from agent.analysis import analyze_skills
        from agent.dialog import Dialog

        work = "Python 강의를 수강했고, Java와 Spring Boot로 주문 API를 직접 개발했어"
        message = work + ". 내 프로필에 반영해서 이 공고 적합도를 다시 계산해줘."
        years = "Kotlin 또는 Java 기반의 서비스 개발 경험이 3년 이상이신 분"
        job = dict(SOURCE, role="백엔드", requirements=[
            dict(kind="required", name=t, evidence=t, applies_to="신입")
            for t in ("Python 개발 경험", "Java 개발 경험", "Spring Boot 개발 경험", years)])
        self.jobs.get_job_detail.return_value = job
        dialog = Dialog(partial(chat, delegate_actions=True), partial(analyze_skills, include_fit=True), Mock())
        dialog.jobs, dialog.job_id, dialog.search_career = [SOURCE], 42, "신입"
        for name, args in [
            ("analyze_skills", {}),
            ("analyze_skills", {"profile_update": {"skills": ["Java"], "projects": ["Java", work + "."]}}),
            ("save_profile", {"projects": ["Java와 Spring Boot로 주문 API를 직접 개발했어"]}),
            ("search_jobs", {"profile_update": {"skills": ["Java"]}}),
        ]:
            with self.subTest(tool=name, args=args):
                self.tool(name, **args)
                reply = dialog.ask(message)["reply"]
                self.assertEqual(reply["status"], "ok")
                self.assertIn("Python 개발 경험 · 50점", reply["answer"])
                self.assertIn("Java 개발 경험 · 100점", reply["answer"])
                self.assertIn("Spring Boot 개발 경험 · 100점", reply["answer"])
                self.assertIn("역량 100점 · 수행 기간은 별도 확인", reply["answer"])
                self.assertEqual(reply["checks"][-1]["result"], "unknown")
                self.assertIsNone(dialog.profile["experience_years"])
                self.assertEqual(dialog.profile["projects"], [work])
                self.assertEqual(dialog.job_id, 42)
        self.assertEqual(len(self.requests), 4)
        self.assertEqual(self.jobs.get_job_detail.call_count, 4)
        self.jobs.search_jobs.assert_not_called()

    @patch("agent.simulate.certificate_table", return_value=[])
    def test_project_after_roadmap_is_measured_against_the_same_job(self, certificates):
        from functools import partial
        from agent.analysis import analyze_skills
        from agent.dialog import Dialog
        from agent.resume import apply
        from agent.simulate import after, assessor, make_plan

        requirements = [
            "computer science\n관련 전공 또는 부전공자\n(정보처리기사 등 자격증 보유)",
            "리눅스 , C 또는\nC++ 및 DBMS",
            "금융기관 유사 시스템 구축 경험 가능자",
            "병역필 또는 면제자",
        ]
        self.jobs.get_job_detail.return_value = dict(SOURCE, role="서버/백엔드 개발자 신입", requirements=[
            dict(kind="required", name=" ".join(t.split()), evidence=t, applies_to="공통") for t in requirements])
        message = ("정보처리기사 취득했고 인턴 3개월 하면서 linux에 대한 업무도 했어. "
                   "그리고 부트캠프 6개월 동안 금융기관 시스템 구현 프로젝트를 진행했어.\n직무적합도 재분석 해줘")
        for tool in ("analyze_skills", "build_roadmap", None):
            with self.subTest(tool=tool):
                dialog = Dialog(partial(chat, delegate_actions=True), partial(analyze_skills, include_fit=True),
                                self.roadmap.build_roadmap)
                dialog.jobs, dialog.job_id, dialog.search_career = [SOURCE], 42, "신입"
                dialog.profile = apply(dialog.profile, [
                    dict(name="데이터베이스", type="강의", skills=["SQL"], months=None, output=False)])
                prior = dialog.ask("목표 직무적합도를 80%로 설정하고 준비 로드맵을 만들어줘")
                checks, source = prior["analysis"]["checks"], prior["analysis"]["sources"][0]
                plan = make_plan(checks, prior["profile"], dialog.goal, job=source)
                _, forecast = after(checks, prior["profile"], plan["steps"], assessor(source))
                self.assertEqual((plan["before"], forecast, dialog.goal), (25, 75, 80))
                if tool:
                    self.tool(tool)
                else:
                    self.answer("프로필을 업데이트했습니다.")
                reply = dialog.ask(message)["reply"]
                self.assertEqual(reply["status"], "ok")
                self.assertIn("직무적합도 75%", reply["answer"])
                self.assertIn("필수 요건 충족률 25%", reply["answer"])
                self.assertEqual([c["result"] for c in reply["checks"]], ["unknown", "unknown", "met", "unknown"])
                self.assertEqual(dialog.profile["certificates"], ["정보처리기사"])
                self.assertTrue(any("linux" in p for p in dialog.profile["projects"]))
                self.assertEqual(dialog.job_id, 42)
                self.assertEqual(prior["analysis"]["fit"]["rate"], .25)
                self.assertEqual(prior["profile"]["certificates"], [])
                self.assertEqual(len(prior["profile"]["projects"]), 1)
        self.jobs.search_jobs.assert_not_called()

    def test_web_work_after_roadmap_is_scored_from_original_sentences(self):
        from functools import partial
        from agent.analysis import analyze_skills
        from agent.dialog import Dialog

        requirements = [
            "웹 표준(HTML5, CSS3, JavaScript ES6+)에 대한 이해를 갖추신 분",
            "React, TypeScript를 활용한 프론트엔드 개발·운영 경험이 있으신 분",
            "Git(GitHub)을 활용한 협업 경험이 있으신 분",
        ]
        self.jobs.get_job_detail.return_value = dict(SOURCE, requirements=[
            dict(kind="required", name=t, evidence=t, applies_to="공통") for t in requirements])
        first = ("공동구매 서비스에서 HTML, CSS, JavaScript로 주문 화면을 직접 개발했어. "
                 "Git으로 형상관리도 직접 수행했어. 직무적합도 재분석 해줘")
        second = ("HTML5, CSS3, JavaScript 강의를 수강했어. React와 TypeScript로 쇼핑몰 프론트엔드를 직접 개발하고 운영했어. "
                  "Git(GitHub)을 활용한 협업을 직접 수행했어. 직무적합도 재분석 해줘")
        direct = second.replace(" 강의를 수강했어", "로 쇼핑몰 화면을 직접 개발했어")
        for tool, args in [
            ("analyze_skills", {}),
            ("save_profile", {"skills": ["HTML", "CSS", "JavaScript", "Git"]}),
            ("build_roadmap", {"profile_update": {"projects": ["HTML, CSS, JavaScript로 화면 개발 및 Git 협업"]}}),
            ("get_job_detail", {}),
            ("get_skill_stats", {"skill": "Git"}),
        ]:
            for message, expected, checks in [
                (first, [100, 0, 50], ["unknown", "unknown", "unknown"]),
                (second, [50, 100, 100], ["unknown", "met", "met"]),
                (direct, [100, 100, 100], ["met", "met", "met"]),
            ]:
                with self.subTest(tool=tool, message=message):
                    dialog = Dialog(partial(chat, delegate_actions=True), partial(analyze_skills, include_fit=True),
                                    self.roadmap.build_roadmap)
                    dialog.jobs, dialog.job_id, dialog.search_career = [SOURCE], 42, "신입"
                    dialog.profile["skills"] = ["Python"]
                    plan = dialog.ask("목표 직무적합도를 80%로 설정하고 준비 로드맵을 만들어 줘.")
                    self.tool(tool, **args)
                    turn = dialog.ask(message)
                    self.assertEqual(dialog.job_id, 42)
                    self.assertEqual(plan["analysis"]["fit"]["rate"], 0)
                    self.assertEqual(dialog.profile["projects"], message.split(". ")[:-1])
                    self.assertEqual([c["result"] for c in turn["reply"]["checks"]], checks)
                    for need, score in zip(requirements, expected):
                        self.assertIn(f"{need} · {score}점", turn["reply"]["answer"])
                    if message == first:
                        self.assertIn("협업 근거 확인 필요", turn["reply"]["answer"])
                        self.tool("analyze_skills")
                        both = dialog.ask(second)["reply"]["answer"]
                        self.assertIn("직무적합도 100%", both)
        self.jobs.get_skill_stats.assert_not_called()

    def test_reanalysis_validates_update_before_saving_or_looking_up_the_job(self):
        for args in ({"profile_update": {"experience_years": -1}}, {"posting_job_id": 77}):
            self.tool("analyze_skills", **args)
            profile = {"skills": ["Python"]}
            reply = chat("SQL로 매출을 분석했어. 다시 분석해줘.", profile, 42)
            self.assertEqual(reply["status"], "error")
            self.assertEqual(profile, {"skills": ["Python"]})
        self.jobs.get_job_detail.assert_not_called()

    def test_reanalysis_with_certificate_and_explicit_save_only(self):
        profile = {"skills": ["Python"]}
        self.tool("analyze_skills", profile_update={"certificates": ["SQLD"]})
        result = chat("SQLD 취득했어. 이 공고 적합도 다시 계산해줘", profile, 42)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(profile, {"skills": ["Python"], "certificates": ["SQLD"]})
        self.jobs.certificate_scores.assert_called_once_with(["SQLD"])
        self.tool("analyze_skills", profile_update={"skills": ["Java"]})
        chat("Java 쓸 수 있어. 분석하지 말고 저장만 해줘", profile, 42)
        self.assertEqual(profile["skills"], ["Python", "Java"])
        self.jobs.get_job_detail.assert_called_once_with(42)

    def test_roadmap_uses_new_evidence_in_the_same_turn(self):
        self.tool("build_roadmap", profile_update={"skills": ["SQL"]})
        profile = {}
        chat("SQL로 매출을 직접 분석했어. 이 공고 로드맵 다시 만들어줘.", profile, 42)
        analysis, saved = self.roadmap.build_roadmap.call_args.args
        self.assertEqual(saved["projects"], ["SQL로 매출을 직접 분석했어"])
        self.assertEqual(saved["skills"], ["SQL"])
        self.assertEqual(analysis["checks"][0]["result"], "met")
        self.jobs.get_job_detail.assert_called_once_with(42)

    def test_reanalysis_skips_hypothetical_work_and_does_not_guess_a_job(self):
        for prefix in ("팀원이 Java 개발을 했어", "Java로 API를 구현하고 싶어", "공고에서 Java를 요구해"):
            self.tool("analyze_skills")
            profile = {}
            chat(prefix + ". 이 공고 적합도 다시 계산해줘.", profile, 42)
            self.assertFalse(profile)
        self.tool("analyze_skills", profile_update={"skills": ["Java"]})
        reply = chat("Java로 개발했어. 적합도 다시 계산해줘.", profile)
        self.assertIn("골라", reply["answer"])
        self.assertFalse(profile)

    def test_reanalysis_recovers_separate_course_and_work_during_learning(self):
        state = dict(stage="hours", job_id=42, answers=[], career=None)
        profile = {"_learning": state}
        self.tool("analyze_skills")
        reply = chat("Python 강의를 수강했어. Java로 API를 개발했어, 이 공고 적합도 다시 계산해줘", profile, 42)
        self.assertEqual(state["stage"], "done")
        self.assertTrue(reply["checks"])
        self.assertEqual(profile["projects"], ["Python 강의를 수강했어", "Java로 API를 개발했어"])

    def test_reanalysis_keeps_course_credit_separate_from_work_in_the_same_sentence(self):
        self.jobs.get_job_detail.return_value = dict(SOURCE, requirements=[
            dict(kind="required", name=t, evidence=t, applies_to="공통")
            for t in ("Python 개발 경험", "Java 개발 경험")])
        for prefix in ("Python 강의를 수강한 후", "Python 강의를 듣고", "Python 강의만 들었고"):
            with self.subTest(prefix=prefix):
                self.tool("analyze_skills")
                reply = chat(prefix + " Java로 API를 직접 개발했어. 다시 분석해줘.", {}, 42)
                self.assertIn("Python 개발 경험 · 50점", reply["answer"])
                self.assertIn("Java 개발 경험 · 100점", reply["answer"])

    def test_work_replaces_bare_technology_in_projects_and_excludes_the_job_request(self):
        profile = {}
        work = "MySQL을 운영했어, AWS RDS에서 백업과 복구를 담당했어"
        self.tool("search_jobs", profile_update={"projects": ["MySQL", "AWS", "Java 강의 수강"]})
        chat(work + ", DBA 공고 추천해줘", profile)
        self.assertEqual(profile["projects"], ["Java 강의 수강", work])
        self.assertNotIn("DBA 공고", str(profile))

    def test_do_not_turn_others_plans_or_contact_details_into_work(self):
        for text in ("동료가 MySQL을 운영했고 AWS 백업도 수행했어", "MySQL 운영을 맡고 싶어요",
                     "MySQL 운영을 하지 않았어요", "MySQL 운영을 담당한 건 아닙니다", "MySQL을 안 운영했어",
                     "정보처리기사 필기 공부를 완료했어",
                     "MySQL을 운영하는 법을 공부했습니다", "공고에는 MySQL을 운영했다고 적혀 있어요",
                     "예시 이력서: MySQL을 2년간 운영했습니다", "제가 MySQL을 운영했나요?",
                     "test@example.org에서 MySQL을 운영했어", "010-1234-5678로 연락해서 서버를 구축했어요"):
            with self.subTest(text=text):
                profile = {}
                self.tool("save_profile")
                chat(text + "\n프로필에 저장만 해줘", profile)
                self.assertFalse(profile.get("projects"))

    def test_correct_invalid_certificate_search_once(self):
        self.tool("search_jobs", certificate="정보처리기사")
        self.tool("search_jobs", certificates=["정보처리기사"], requirement_type="preferred")
        self.answer("우대 공고입니다.")
        profile = {}
        r = chat("정보처리기사가 있으면 우대사항이 되는 공고 찾아줘", profile)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(profile, {})
        self.assertIn("validation_errors", self.requests[1]["input"][-1]["output"])
        self.jobs.search_jobs.assert_called_once_with(query="", top_k=5, profile={},
            certificates=["정보처리기사"], requirement_type="preferred")

    def test_two_invalid_calls_do_not_touch_profile_or_database(self):
        for _ in range(2):
            self.tool("search_jobs", requirement_type="other", profile_update={"skills": ["SQL"]})
        profile = {}
        reply = chat("공고 찾아줘", profile)
        self.assertEqual(reply["status"], "error")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(profile, {})
        self.jobs.search_jobs.assert_not_called()

    def test_multi_region_and_experience(self):
        self.tool("search_jobs", filters={"locations": ["서울", "경기"], "experience_years": 1.5, "role":"백엔드"})
        self.answer("검색 결과입니다.")
        chat("서울경기권 백엔드 경력 1.5년 공고 찾아줘", {})
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["filters"],
                         {"location":"서울경기권", "role":"백엔드", "experience_years":1.5})

    def test_filtered_statistics(self):
        self.tool("get_skill_stats", skill="정보처리기사", requirement_type="preferred")
        self.jobs.get_skill_stats.return_value = dict(skill="정보처리기사", total=10, matched=2, rate=.2)
        r = chat("정보처리기사를 우대하는 공고 비율은?", {})
        self.assertIn("우대 요건", r["answer"])
        self.jobs.get_skill_stats.assert_called_once_with(skill="정보처리기사", requirement_type="preferred")

    def test_statistics(self):
        self.tool("get_skill_stats", skill="SQL", filters={"location": "서울"})
        stats = {"skill": "SQL", "matched": 1, "total": 4, "rate": 0.25}
        self.jobs.get_skill_stats.return_value = stats
        reply = chat("서울에서 SQL 언급 비율은?", {})
        self.jobs.get_skill_stats.assert_called_once_with(skill="SQL", filters={"location": "서울"})
        self.assertEqual(reply["stats"], stats)
        self.assertIn("25.0%", reply["answer"])
        self.assertIn("서울", reply["answer"])
        self.assertEqual(len(self.requests), 1)

    def test_no_population_is_different_from_no_matches(self):
        for total, rate, status in [(0, None, "no_data"), (4, 0, "ok")]:
            with self.subTest(total=total):
                self.tool("get_skill_stats", skill="SQL")
                self.jobs.get_skill_stats.return_value = dict(skill="SQL", matched=0, total=total, rate=rate)
                reply = chat("SQL 언급 통계", {})
                self.assertEqual(reply["status"], status)
                self.assertEqual(reply["stats"]["rate"], rate)

    def test_invalid_tool_requests_do_not_run(self):
        for name, args in [("other", {}), ("get_job_detail", {"posting_job_id": 123}),
                           ("search_jobs", {"query": "", "top_k": 21}),
                           ("search_jobs", {"query": "", "filters": {"location": ["서울"]}}),
                           ("get_skill_stats", {"skill": " "})]:
            with self.subTest(name=name, args=args):
                self.tool(name, **args)
                if name in ("search_jobs", "get_skill_stats"):
                    self.tool(name, **args)
                self.assertEqual(chat("공고 관련 질문", {}, 42)["status"], "error")
        self.jobs.search_jobs.assert_not_called()
        self.jobs.get_job_detail.assert_not_called()
        self.jobs.get_skill_stats.assert_not_called()

    def test_explicit_region_and_track_changes_override_stale_tool_filters(self):
        from agent.dialog import Dialog
        dialog = Dialog(chat, None, None)
        for query, args, expected in [
            ("서울 신입 공고 3개 찾아줘", {}, dict(location="서울", career="신입")),
            ("서울 말고 부산 신입 공고로 바꿔줘", dict(mode="refine", filters={"location": "서울"}),
             dict(location="부산", career="신입")),
            ("신입 말고 경력 3년으로 바꿔줘", dict(mode="refine"),
             dict(location="부산", career="경력", experience_years=3)),
            ("경력직 대신 신입으로 변경해줘", dict(mode="refine"), dict(location="부산", career="신입")),
            ("수도권 신입 인턴 공고 찾아줘", {}, dict(location="수도권", career="신입", employment_type="인턴")),
            ("서울에서 SQL을 쓰는 신입 공고 찾아줘", {}, dict(location="서울", career="신입")),
        ]:
            self.tool("search_jobs", **args)
            self.answer("목록")
            self.assertEqual(dialog.ask(query)["reply"]["status"], "ok", query)
            self.assertEqual(self.jobs.search_jobs.call_args.kwargs["filters"], expected, query)
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["skills"], ["SQL"])

    def test_clear_certificate_filter_does_not_restore_it_or_invert_an_exclusion(self):
        from agent.dialog import Dialog
        dialog = Dialog(chat, None, None)
        self.tool("search_jobs", filters={"location": "서울"})
        self.answer("목록")
        dialog.ask("서울 정보처리기사 우대 공고 찾아줘")
        self.assertEqual(self.jobs.search_jobs.call_args.kwargs["certificates"], ["정보처리기사"])
        self.tool("search_jobs", mode="refine", clear=["certificates", "requirement_type"])
        self.answer("서울 전체")
        dialog.ask("정보처리기사 우대 조건을 빼고 다시 찾아줘")
        args = self.jobs.search_jobs.call_args.kwargs
        self.assertNotIn("certificates", args)
        self.assertNotIn("requirement_type", args)
        self.assertEqual(args["filters"], {"location": "서울"})
        self.jobs.search_jobs.reset_mock()
        for query in ("정보처리기사 필수는 제외해줘", "정보처리기사 우대가 아닌 공고 찾아줘", "SQL 필수인 공고는 빼줘"):
            self.tool("search_jobs", mode="refine", requirement_type="required")
            self.assertIn("제외", dialog.ask(query)["reply"]["answer"])
        self.jobs.search_jobs.assert_not_called()
        self.assertEqual(dialog.profile["_search"]["args"]["filters"], {"location": "서울"})

    def test_stats_followup_about_required_count_keeps_scope(self):
        from agent.search_context import statistics_followup
        scope = dict(skill="SQL", filters={"location": "서울", "career": "신입"})
        for query in ("그중 필수인 건 몇 개야?", "그럼 필수로 요구하는 곳은 몇 건이야?"):
            self.assertEqual(statistics_followup(query, scope), dict(scope, requirement_type="required"))

    def test_explicit_counts_override_a_stale_recommendation_tool(self):
        profile = {}
        self.jobs.get_skill_stats.return_value = dict(skill="SQL", total=92, matched=5, rate=5/92)
        self.tool("search_jobs", query="SQL", filters={"role": "데이터 분석"})
        reply = chat("서울 신입 공고에서 SQL은 몇 개야?", profile)
        self.assertEqual(reply["stats"]["total"], 92)
        self.jobs.get_skill_stats.assert_called_once_with(
            skill="SQL", filters={"location": "서울", "career": "신입"})
        self.jobs.search_jobs.assert_not_called()
        self.tool("get_skill_stats", skill="SQL", filters={"role":"데이터 분석"})
        chat("그중 필수인 건 몇 개야?", profile)
        self.jobs.get_skill_stats.assert_called_with(
            skill="SQL", filters={"location":"서울","career":"신입"}, requirement_type="required")

    def test_empty_and_service_errors(self):
        self.assertEqual(chat("  ", {})["status"], "error")
        self.factory.assert_not_called()
        self.tool("search_jobs", query="")
        self.jobs.search_jobs.return_value = []
        self.assertEqual(chat("공고 검색", {})["status"], "no_data")
        self.tool("search_jobs", query="")
        self.jobs.search_jobs.side_effect = RuntimeError("DB 내부 메시지")
        with self.assertLogs(level="WARNING"):
            reply = chat("공고 검색", {})
        self.assertEqual(reply["status"], "error")
        self.assertNotIn("DB 내부 메시지", reply["answer"])
        self.factory.side_effect = RuntimeError("모델 장애")
        with self.assertLogs(level="WARNING"):
            self.assertEqual(chat("통계 조회", {})["status"], "error")


if __name__ == "__main__":
    unittest.main()
