"""채팅 한 세션의 상태를 관리하고 질문에 맞는 검색과 답변을 연결한다."""
import re
from dataclasses import dataclass, field

from openai import OpenAIError
from psycopg import Error as DatabaseError

from rag import statistics
from rag.chat import llm
from rag.chat.answers import evidence_answer, fallback_answer, reference_reply, source_cards
from rag.chat.intent import explicit, offline_plan, reference_role, role_key
from rag.models import client, setting
from rag.profile import describe, snapshot, update
from rag.recommend import candidates, presets, rank_jobs, related_data_jobs
from rag.skill_evidence import search_skill_evidence
from rag.vectors import embed, model_name


@dataclass
class Conversation:
    source: str = "local"
    filters: dict = field(default_factory=dict)
    history: list = field(default_factory=list)
    previous: list = field(default_factory=list)
    selected: list = field(default_factory=list)
    facts: dict = field(default_factory=dict)
    topic: str = ""
    vectors: dict = field(default_factory=dict)
    exact_role: bool = False
    reference_topic: str = ""

    @property
    def profile(self):
        return snapshot(self.facts, self.filters)

    @property
    def skills(self):
        return self.facts.get("skills", []) + self.facts.get("certificates", [])

    def ask(self, text, *, online=True, progress=None):
        """질문 하나를 받아 답변과 근거 공고를 반환한다."""
        text = text.strip()
        direct = self._direct_reply(text, online, progress)
        if direct:
            return direct
        if online and setting("OPENAI_API_KEY"):
            try:
                with client() as base:
                    return self._online_reply(text, base.with_options(timeout=25, max_retries=0), progress)
            except (OpenAIError, ValueError, TypeError, IndexError, AttributeError, KeyError):
                mode = "AI 연결 실패 · 기본 검색"
        else:
            mode = "공고 검색"
        hits, detail, answer = self.retrieve(text, offline_plan(text))
        return self._finish(text, hits, detail, answer, mode)

    def _direct_reply(self, text, online, progress):
        """인사·통계·참고 자료·프로필은 추천 목록과 분리한다."""
        if not text:
            return {"answer":"질문을 입력해 주세요.","sources":[],"mode":"안내"}
        if text in ("안녕","안녕하세요","안녕하세요!","안녕!","도움말"):
            return {"answer":"안녕하세요! 원하는 일이나 보유 기술을 알려 주세요. 공고에서 관련 조건을 찾아 함께 살펴볼게요.","sources":[],"mode":"안내"}
        last_reference = self.reference_topic
        self.reference_topic = ""
        if statistics.requested(text):
            filters = offline_plan(text)
            rows = candidates(filters.get("track"), self.source, sizes=statistics.by_size(text))
            return dict(answer=statistics.summarize(rows, text, filters), sources=[],
                        detail=False, mode="공고 통계 · 현재 질문 기준")
        if self.source == "supabase" and online and setting("OPENAI_API_KEY"):
            role = reference_role(text, last_reference)
            if role:
                if progress:
                    progress("직무별 공고에서 원문을 찾고 있어요…")
                try:
                    reply = reference_reply(text, role, search_skill_evidence)
                except (DatabaseError, OpenAIError, ValueError, KeyError):
                    reply = None
                if reply:
                    self.reference_topic = role
                    return reply
        before = self.profile
        update(self.facts, text)
        edited = before != self.profile and re.search("정정|빼줘|삭제해|수정해|추가해", text)
        if (re.search(r"(?:내|현재|저장된)\s*(?:프로필|스펙)\s*(?:보여|확인|알려|정리)", text)
                or (edited and not re.search("추천|공고|검색|찾아", text))):
            return dict(answer=describe(self.profile), sources=[], detail=False, mode="내 프로필")

    def _online_reply(self, text, api, progress):
        model = setting("LLM_MODEL", "gpt-4o-mini")
        messages = [{"role": "system", "content": llm.SYSTEM}, *self.history[-6:],
                    {"role": "user", "content": text}]
        state = dict(filters=self.filters, profile=self.profile, topic=self.topic,
                     has_selection=bool(self.selected))
        plan, call, advice = llm.plan_search(api, model, text, messages, state)
        if advice:
            self.history.extend([{"role": "user", "content": text}, {"role": "assistant", "content": advice}])
            return dict(answer=advice, sources=[], detail=False, mode="OpenAI · 진로 상담")
        if progress:
            progress("공고 원문에서 근거를 찾고 있어요…")
        hits, detail, answer = self.retrieve(text, plan, api)
        mode = "OpenAI · 공고 검색"
        if hits and not answer:
            answer = evidence_answer(text, hits, detail, self.skills)
        if hits and not answer:
            if progress:
                progress("지원 조건을 대조하고 있어요…")
            try:
                answer = llm.explain(api, model, messages, plan, call, hits, detail,
                                     self.filters.get("track", "전체"))
            except (OpenAIError, ValueError, TypeError, IndexError, AttributeError, KeyError):
                mode = "AI 연결 실패 · 기본 검색"
        return self._finish(text, hits, detail, answer, mode)

    def _finish(self, text, hits, detail, answer, mode):
        answer = answer or evidence_answer(text, hits, detail, self.skills) or fallback_answer(text, hits, detail)
        sources = source_cards(hits)
        note = "\n".join(f"{i}. {s['title']}" for i,s in enumerate(sources,1)) if not detail else ""
        self.history.extend([{"role":"user","content":text},{"role":"assistant","content":answer+"\n"+note}])
        return dict(answer=answer,sources=sources,detail=detail,mode=mode)


    def _apply_conditions(self, text, plan, given, numbers):
        """사용자가 직접 말한 조건을 모델이 추출한 조건보다 우선한다."""
        # 모델이 추측한 DB ID나 이전 대화의 지역을 화면 번호로 해석하지 않는다.
        if numbers:
            plan = {"intent":"detail"}
        elif self.selected and plan.get("intent") in ("detail","advice") and not given and not offline_plan(text).get("role"):
            plan = {"intent":"detail", "skills":plan.get("skills")}
        elif "region" in given and re.search("그중|그 중|만 보여|만 골라|만 찾아",text):
            plan = {**offline_plan(text), "intent":"search"}
        plan = {**plan, **given}
        if not numbers and not re.search("비교|우대|필수|자격요건|부족|보완", text) and (
                "추천" in text or any(k in given for k in ("region","employment","role","track"))):
            plan["intent"] = "search"
        f = self.filters
        if not numbers and "priority" in given:
            f["priority"] = given["priority"]
            plan["intent"] = "search"
        elif given.get("prefer"):
            f["priority"] = "근무지"
        elif "region" in given and f.get("priority") == "근무지":
            f.pop("priority")
        if not numbers and plan.get("intent") == "search":
            if plan.get("role") and role_key(plan["role"]) != role_key(f.get("role", "")):
                self.exact_role = False
            if re.search(r"(?:DBA|관리자|엔지니어|분석가?|직무|해외\s*영업|engineer|analyst|administrator)\s*(?:공고\s*)?만|대안\s*제외|정확히\s*일치", text, re.I):
                self.exact_role = True
            elif re.search(r"비슷한|유사\s*직무|관련\s*직무|대안도", text):
                self.exact_role = False
        for key in ("region","employment","role","track","years","prefer"):
            if plan.get(key) is not None:
                f[key] = plan[key]
        if f.get("track") != "경력":
            f.pop("years",None)
        if not numbers:
            update(self.facts, text, plan.get("skills"))
        if plan.get("topic"):
            self.topic = plan["topic"]
        detail = bool(numbers) or plan.get("intent") in ("detail","advice","compare")
        targets = [self.previous[n-1] for n in numbers]
        if detail and not targets and not plan.get("role"):
            targets = self.selected or (self.previous if len(self.previous)==1 or plan.get("intent")=="compare" else [])

        return detail, targets

    def _query_vector(self, api):
        vector = None
        if self.topic:
            if api is not None:
                key = (model_name(), self.topic)
                if key not in self.vectors:
                    self.vectors[key] = (key[0],embed([self.topic],key[0],api)[0])
                vector = self.vectors[key]
            elif self.source=="local":
                options = presets()
                matches = [(sum(t in k for t in self.topic.split()),v) for k,v in options.items()]
                score, candidate = max(matches,key=lambda kv:kv[0],default=(0,None))
                vector = candidate if score else None

        return vector

    def retrieve(self, text, plan, api=None):
        """대상 선택 → 공고 조회 → 순위 계산 → 다음 질문용 ID 저장."""
        given = explicit(text)
        numbers = given.get("numbers", [])
        if any(n<1 or n>len(self.previous) for n in numbers):
            return [], True, "직전 목록에 없는 번호예요. 목록에 표시된 번호를 골라 주세요."

        detail, targets = self._apply_conditions(text, plan, given, numbers)
        f = self.filters
        track = f.get("track")
        if track == "전체":
            track = None
        vector = None if targets else self._query_vector(api)
        rows = candidates(track,self.source,vector)
        if not rows and vector:
            rows = candidates(track,self.source)
        role = f.get("role","전체")

        hits, roles, exact = rank_jobs(rows, self.profile, f, track, targets)
        if roles:
            if not exact and not detail and not self.exact_role:
                alternatives = related_data_jobs(hits, "|".join(map(role_key, roles)))
                if alternatives:
                    self.previous = [r["posting_job_id"] for r in alternatives]
                    self.selected = []
                    return alternatives, False, (
                        f"현재 조건에 맞는 **{role}** 공고는 없어요. "
                        "다른 직무 중 관련 기술이 필수 또는 우대 요건에 나온 공고를 골랐어요. "
                        "번호를 고르면 해당 공고의 지원 조건을 확인해 드릴게요.")
            hits = exact
        if targets:
            by_id = {r["posting_job_id"]:r for r in hits}
            if not all(n in by_id for n in targets):
                return [],True,"선택한 포지션은 현재 조건과 맞지 않아요. 조건을 바꾸거나 다시 검색해 주세요."
            hits = [by_id[n] for n in targets]
        if not hits:
            self.previous, self.selected = [], []
            scope = "진인프라 공고 7개 포지션" if self.source=="local" else "접수 중인 공고"
            return [],False,f"현재 {scope}에서 이 조건에 맞는 결과가 없어요. 지역이나 직무 조건을 넓혀 볼까요?"
        hits = hits[:7]
        ids = [r["posting_job_id"] for r in hits]
        if not targets or not detail:
            self.previous = ids
        self.selected = ids if detail and len(ids)==1 else []
        return hits,detail,None
