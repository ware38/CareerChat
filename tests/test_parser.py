import json

from agent.parser import parse_posting


def main():
    raw_text = """
    예시기업 신입사원 채용

    데이터 분석은 정규직,
    마케팅은 채용연계형 인턴을 모집합니다.

    신입 데이터 분석 직무는 SQL 활용이 필수이며
    Python 프로젝트 경험을 우대합니다.

    신입 마케팅 직무는 콘텐츠 기획 경험이 필수입니다.
    """

    result = parse_posting(raw_text)

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()