"""검색 안내 문구와 실제 임베딩 요청을 DB·모델 호출 없이 비교한다."""
import unittest
from unittest.mock import patch

from agent import learning
from agent.chat import _execute
from agent.profile import describe_search, personalized_search
from rag import jobs


class EmbeddingQueryTest(unittest.TestCase):
    def setUp(self):
        self.profile = dict(career="경력", experience_years=2, skills=["SQL", "Python"],
                            certificates=["SQLD"], projects=["외부로 보내지 않을 프로젝트 원문"])
        self.candidates = self.enterContext(patch.object(jobs, "candidates", return_value=[]))
        self.embed = self.enterContext(patch.object(jobs.vectors, "query_vector", return_value=("demo", [1])))

    def test_employment_scope_for_interns(self):
        from rag.recommend import conditions, eligible

        types = ["인턴", "채용연계형 인턴", "정규직", "계약직", "기타", None]
        for name, expected in [("인턴", types[:2]), ("인턴십", types[:2]),
                               ("채용 연계형인턴", types[1:2]), ("채용 연계 인턴", types[1:2]),
                               ("일반 인턴", ["인턴"]), ("정규직", ["정규직"]), ("전체", types)]:
            with self.subTest(name=name):
                scope = conditions({"employment_type": name})
                self.assertEqual([t for t in types if eligible(dict(employment_type=t, location="서울"), scope)], expected)

    def test_exact_skill_is_applied_before_limit_even_for_related_jobs(self):
        def row(jid, role, text, score, kind="required"):
            req = dict(kind=kind, evidence=text, similarity=score)
            return dict(posting_job_id=jid, role=role, requirements=[req])

        self.candidates.return_value = [
            row(1, "데이터 분석가", "NoSQL, MySQL, PostgreSQL, SQLD", .98),
            row(2, "백엔드 개발자", "SQL 사용", .65),
            row(3, "DBA", "SQL 활용", .72, "preferred"),
        ]
        def lookup(**kwargs):
            return jobs.search_jobs("", {"role": "데이터 분석"}, skills=["SQL"], top_k=1, **kwargs)

        self.assertEqual(lookup()[0]["excerpt"], "[우대] SQL 활용")
        self.assertEqual(lookup(requirement_type="required")[0]["posting_job_id"], 2)
        self.assertEqual(lookup(within_ids=[1]), [])

    def test_role_group_before_limit_preserves_similarity_and_scope(self):
        self.candidates.return_value = [
            dict(posting_job_id=i, role=name, requirements=[dict(similarity=sim)])
            for i, name, sim in [(1, "영업", .92), (2, "백엔드 개발자", .53), (3, "서버 개발자", .62),
                                 (4, "풀스택 개발자", .78)]]

        def ids(role, **kwargs):
            rows = jobs.search_rows("Java", {"role": role}, **kwargs)
            return [r["posting_job_id"] for r in rows]

        self.assertEqual(ids("백엔드", top_k=2), [3, 2])
        self.assertEqual(ids("백엔드", within_ids=[1, 2, 4]), [2, 1, 4])
        self.assertEqual(ids("백엔드 / 풀스택"), [4, 3, 2, 1])
        self.assertEqual(ids("백엔드", targets=[1, 3]), [1, 3])
        self.assertEqual(ids(None), [1, 4, 3, 2])

    def test_role_order_handles_ties_missing_vectors_and_negative_scores(self):
        self.candidates.return_value = [
            dict(posting_job_id=1, role="서버 개발자", requirements=[{}]),
            dict(posting_job_id=4, role="백엔드", requirements=[dict(similarity=.4)]),
            dict(posting_job_id=2, role="영업", requirements=[dict(similarity=.9)]),
            dict(posting_job_id=3, role="백엔드", requirements=[dict(similarity=.2), dict(similarity=.4)]),
            dict(posting_job_id=5, role="백엔드", requirements=[dict(similarity=-.1)]),
        ]
        rows = jobs.search_rows("", {"role": "백엔드"})
        self.assertEqual([r["posting_job_id"] for r in rows], [3, 4, 5, 1, 2])
        self.assertEqual(rows[0]["best"]["similarity"], .4)
        self.assertIsNone(rows[3]["similarity"])

    def test_specific_roles_do_not_expand_to_an_entire_industry(self):
        from rag.recommend import requested_role, title_matches

        for role, match, other in [
            ("해외영업", "Global Sales", "국내영업"),
            ("해외 영업", "해외영업 사원", "국내영업"),
            ("보안", "정보보호 엔지니어", "시설보안"),
            ("데이터 분석가", "Data Analyst", "데이터 엔지니어"),
            ("사무직", "연구행정 및 일반사무", "사무직 생산관리직 신입"),
            ("일반 사무직", "사무보조", "해외영업"),
            ("회계직", "총무/경리", "회계 시스템 개발자"),
            ("회계 담당자", "회계사원", "인사담당자"),
            ("프론트엔드 엔지니어", "Front-End Developer", "프론트 데스크"),
            ("Front-End Engineer", "프런트엔드 개발자", "임베디드 개발자"),
            ("프런트엔드", "웹퍼블리싱", "서버 개발자"),
            ("Java 개발자", "Java 개발자", "소프트웨어 개발자"),
            ("DB 엔지니어", "DBA", "DB 솔루션 영업"),
        ]:
            with self.subTest(role=role):
                self.assertTrue(title_matches(role, match))
                self.assertFalse(title_matches(role, other))
        for term in ("SQL", "SQLD", "Java", "Python 분석 경험", "전체"):
            self.assertEqual(requested_role(None, term), "")

    def test_chat_and_learning_embed_the_displayed_query_once(self):
        for route in ("chat", "learning"):
            with self.subTest(route=route):
                self.embed.reset_mock()
                profile = self.profile.copy()
                args = personalized_search({"query": "백엔드"}, profile)
                if route == "chat":
                    _execute("search_jobs", args, profile, None)
                else:
                    learning.explore(profile, args)
                self.embed.assert_called_once_with("백엔드 SQL Python SQLD")
                self.assertIn(self.embed.call_args.args[0], describe_search(args))
                self.assertEqual(self.candidates.call_args.args[0]["years"], 2)

    def test_direct_api_preserves_distinct_phrases_and_ignores_case(self):
        jobs.search_jobs("SQL Python", {"role": "DB 엔지니어"},
                         profile=dict(skills=["sql", "SQL Server", "Python", "C++"], certificates=["SQLD"]))
        self.embed.assert_called_once_with("DB 엔지니어 SQL Python SQL Server C++ SQLD")

    def test_compound_terms_keep_shared_words(self):
        args = personalized_search({"query": "데이터 분석", "filters": {"role": "데이터 엔지니어"}},
                                   dict(skills=["SQL Server", "SQL", "Spring Boot", "Spring Security"]))
        _execute("search_jobs", args, {}, None)
        self.embed.assert_called_once_with("데이터 엔지니어 데이터 분석 SQL Server Spring Boot Spring Security")
        self.assertIn(self.embed.call_args.args[0], describe_search(args))

    def test_nonpersonalized_search_does_not_add_saved_skills(self):
        _execute("search_jobs", {"query": "Java"}, self.profile, None)
        self.embed.assert_called_once_with("Java")

    def test_exact_requirement_search_does_not_add_profile_to_topic(self):
        args = personalized_search(dict(query="운영", certificates=["정보처리기사"],
                                        requirement_type="preferred"), self.profile)
        _execute("search_jobs", args, self.profile, None)
        self.embed.assert_called_once_with("운영")
        self.embed.reset_mock()
        jobs.search_jobs("", profile=self.profile, skills=["SQL"])
        self.embed.assert_not_called()
