"""공고 검색과 직무 참고 자료 조회에 쓰는 직무명 정규화."""
import re


def role_key(role):
    value = re.sub(r"[\s·/-]+", "", role.casefold()).replace("backend", "백엔드")
    value = value.replace("데이터베이스관리자", "dba").replace("databaseadministrator", "dba")
    value = value.replace("dataengineer", "데이터엔지니어").replace("dataanalyst", "데이터분석")
    value = value.replace("데이터분석가", "데이터분석")
    return re.sub(r"(?:백엔드)+(?:개발자?|엔지니어|developer|engineer)?", "백엔드", value)
