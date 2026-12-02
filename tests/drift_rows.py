"""시험 fixture 행을 원천 키 집합에 맞게 채우는 도우미.

형식 변경 검사는 모델이 읽는 필드의 키가 모든 행에서 사라지면 실패한다. 다른 동작을 보는 시험의
최소 fixture는 이 도우미로 나머지 키를 빈 값으로 채운다 — 원천은 값이 없어도 키는 보낸다.
"""

from __future__ import annotations

from typing import Any

from visitkorea._drift import RowSchema
from visitkorea._service_views import SERVICE_ROW_SCHEMAS
from visitkorea.client import (
    _CODE_ITEM,
    _IMAGE_INFO,
    _INTRO_BY_CONTENT_TYPE,
    _PET_TOUR_INFO,
    _TOUR_DETAIL,
    _TOUR_ITEM,
)
from visitkorea.hub import _RELATED_TOUR

CODE_ITEM = _CODE_ITEM
INTRO_12 = _INTRO_BY_CONTENT_TYPE["12"]
IMAGE_INFO = _IMAGE_INFO
PET_TOUR_INFO = _PET_TOUR_INFO
TOUR_DETAIL = _TOUR_DETAIL
TOUR_ITEM = _TOUR_ITEM
RELATED_TOUR = _RELATED_TOUR
GOCAMPING = SERVICE_ROW_SCHEMAS["gocamping"]["basedList"]
DURUNUBI_COURSE = SERVICE_ROW_SCHEMAS["durunubi"]["courseList"]


def complete(row: dict[str, Any], *schemas: RowSchema) -> dict[str, Any]:
    """`row`에 없는 필드의 첫 원천 키를 빈 값으로 더한 사본(검사 제외 필드는 건너뛴다)."""
    filled: dict[str, Any] = {}
    for schema in schemas:
        for name, aliases in schema.fields.items():
            if name in schema.optional or any(alias in row for alias in aliases):
                continue
            filled.setdefault(aliases[0], "")
    return filled | row
