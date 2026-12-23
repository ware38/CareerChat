"""선택 실행. --live를 줄 때만 OpenAI API에 소량의 유료 요청을 보낸다."""
import os
import sys
from contracts import DETAIL_TOOL


def main():
    if sys.argv[1:] != ["--live"]:
        print("API 호출 없음. 수업 환경에서 모델을 테스트하려면 python check_models.py --live")
        return
    from openai import OpenAI
    from dotenv import load_dotenv
    load_dotenv()
    client = OpenAI(max_retries=0, timeout=30)
    llm = os.getenv("LLM_MODEL", "gpt-4o-mini")
    emb = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")
    failed = False
    for model, kind in [(llm, "function"), (emb, "embedding")]:
        try:
            if kind == "function":
                res = client.responses.create(model=model, input="모집 직무 ID 101의 조건을 조회해 줘.",
                                              tools=[DETAIL_TOOL], tool_choice="required", store=False)
                calls = [item for item in res.output if item.type == "function_call"]
                import json
                if not any(c.name == "get_job_detail" and json.loads(c.arguments) == {"posting_job_id": 101} for c in calls):
                    raise ValueError("Unexpected tool request")
                print(model, "함수 호출 요청 확인")
            else:
                vec = client.embeddings.create(model=model, input="채용공고 검색").data[0].embedding
                print(model, "실제 벡터 차원", len(vec))
                if len(vec) != 1536:
                    raise ValueError("Unexpected embedding dimensions")
        except Exception as exc:
            failed = True
            print(model, type(exc).__name__, getattr(exc, "status_code", None), getattr(exc, "code", None))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
