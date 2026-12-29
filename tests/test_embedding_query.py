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
