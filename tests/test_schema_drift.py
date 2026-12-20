"""원천 형식 변경(schema drift) 검사.

2026-12 python-krex-api 사고(휴게소 표준데이터가 필드 이름을 바꿨는데 옛 이름만 읽어 전 행이
오류 없이 None)와 같은 부류를 이 라이브러리에서도 예외로 드러내는지 본다.
표본은 2026-12-02 실응답 body다.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

import visitkorea._service_views as service_views
from visitkorea import (
    KrTourApiClient,
    MedicalTourItem,
    OdiiItem,
    TourApiHubClient,
    TourApiParseError,
    TourApiRequestError,
    TourApiSchemaDriftError,
    TourApiSchemaDriftWarning,
)
from visitkorea._drift import RowSchema, check_schema_drift

from .conftest import FakeResponse, FakeSession

LIVE = Path(__file__).parent / "data" / "schema-drift"


def body(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((LIVE / f"{name}.json").read_text(encoding="utf-8"))
    return data


def envelope(page_body: dict[str, Any]) -> dict[str, Any]:
    return {"response": {"header": {"resultCode": "00", "resultMsg": "OK"}, "body": page_body}}


def rows_of(page_body: dict[str, Any]) -> list[dict[str, Any]]:
    item = page_body["items"]["item"]
    return list(item) if isinstance(item, list) else [item]


def client_for(page_body: dict[str, Any], **kwargs: Any) -> KrTourApiClient:
    return KrTourApiClient("TEST_KEY", session=FakeSession([FakeResponse(envelope(page_body))]),
                           **kwargs)


def hub_for(page_body: dict[str, Any], **kwargs: Any) -> TourApiHubClient:
    return TourApiHubClient("KEY", session=FakeSession([FakeResponse(envelope(page_body))]),
                            **kwargs)


KorCall = Callable[[KrTourApiClient], Awaitable[Any]]

KOR_SAMPLES: list[tuple[str, KorCall]] = [
    ("kor-areaBasedList2", lambda c: c.area_based_list()),
    ("kor-locationBasedList2", lambda c: c.location_based_list(radius=2000, map_x=127, map_y=37)),
    ("kor-searchKeyword2", lambda c: c.search_keyword("경복궁")),
    ("kor-searchFestival2", lambda c: c.search_festival("20261201")),
    ("kor-searchStay2", lambda c: c.search_stay()),
    ("kor-areaBasedSyncList2", lambda c: c.area_based_sync_list()),
    ("kor-detailCommon2", lambda c: c.detail_common("126508")),
    ("kor-detailIntro2", lambda c: c.detail_intro("126508", "12")),
    ("kor-detailIntro2-14-3081404", lambda c: c.detail_intro("3081404", "14")),
    ("kor-detailIntro2-28-2770347", lambda c: c.detail_intro("2770347", "28")),
    ("kor-detailInfo2", lambda c: c.detail_info("126508", "12")),
    ("kor-detailImage2", lambda c: c.detail_images("126508")),
    ("kor-areaCode2", lambda c: c.area_codes()),
    ("kor-categoryCode2", lambda c: c.category_codes()),
    ("kor-ldongCode2", lambda c: c.legal_dong_codes()),
    ("kor-ldongCode2-2", lambda c: c.legal_dong_codes(list_yn=True)),
    ("kor-lclsSystmCode2", lambda c: c.classification_system_codes()),
    ("kor-lclsSystmCode2-2", lambda c: c.classification_system_codes(list_yn=True)),
]


@pytest.mark.parametrize("name, call", KOR_SAMPLES, ids=[name for name, _ in KOR_SAMPLES])
async def test_kor_alias_tables_match_live_samples(name: str, call: KorCall) -> None:
    """지금 원천 키 집합과 파서 alias 표가 어긋나 있지 않다(기본 raise 모드로 통과)."""
    async with client_for(body(name)) as client:
        result = await call(client)
    assert result is not None


HUB_SAMPLES = [
    ("gocamping-basedList", "gocamping", "basedList"),
    ("durunubi-courseList", "durunubi", "courseList"),
    ("photo_gallery-galleryList1", "photo_gallery", "galleryList1"),
    ("datalab-metcoRegnVisitrDDList", "datalab", "metcoRegnVisitrDDList"),
    ("datalab-locgoRegnVisitrDDList", "datalab", "locgoRegnVisitrDDList"),
    ("odii-storyBasedList", "odii", "storyBasedList"),
    ("odii-themeBasedList", "odii", "themeBasedList"),
    ("medical-areaBasedList", "medical", "areaBasedList"),
    ("medical-searchKeyword", "medical", "searchKeyword"),
]


@pytest.mark.parametrize("name, service, operation", HUB_SAMPLES,
                         ids=[name for name, _, _ in HUB_SAMPLES])
async def test_typed_service_alias_tables_match_live_samples(
    name: str, service: str, operation: str
) -> None:
    async with hub_for(body(name)) as hub:
        page = await hub.service(service).typed.call(operation)
    assert page.items


async def test_related_tour_alias_table_matches_live_sample() -> None:
    async with hub_for(body("related_tour-areaBasedList1")) as hub:
        page = await hub.related_tour.area_based_list(base_ym="202610", area_cd="11",
                                                      signgu_cd="11110")
    assert page.items[0].tAtsNm


async def test_medical_rows_now_read_2024_manual_keys() -> None:
    """이미 어긋나 있던 것: 의료관광 목록은 `contentId`·`baseAddr`·`mapX`를 주는데 옛 파서는
    `contentid`·`addr1`·`mapx`만 읽어 전부 None이었다."""
    async with hub_for(body("medical-areaBasedList")) as hub:
        page = await hub.medical.typed.area_based_list()
    item = page.items[0]
    assert isinstance(item, MedicalTourItem)
    assert item.content_id and item.addr1
    assert item.coordinate is not None
    assert "orgImage" in item.raw  # 표본 값은 비어 있다 — 키가 있으므로 drift가 아니다.


async def test_old_medical_table_would_have_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    old = RowSchema(
        {
            "content_id": ("contentid",), "content_type_id": ("contenttypeid",),
            "title": ("title",), "addr1": ("addr1",), "addr2": ("addr2",), "tel": ("tel",),
            "first_image": ("firstimage",), "map_x": ("mapx",), "map_y": ("mapy",),
        },
        optional=frozenset({"content_type_id"}),
    )
    monkeypatch.setitem(service_views.SERVICE_ROW_SCHEMAS["medical"], "areaBasedList", old)
    async with hub_for(body("medical-areaBasedList")) as hub:
        with pytest.raises(TourApiSchemaDriftError) as caught:
            await hub.medical.typed.area_based_list()
    error = caught.value
    assert set(error.missing_fields) == {
        "content_id", "addr1", "addr2", "first_image", "map_x", "map_y",
    }
    assert {"baseAddr", "contentId", "mapX"} <= set(error.unknown_keys)


async def test_odii_rows_now_read_current_keys() -> None:
    async with hub_for(body("odii-storyBasedList")) as hub:
        story = (await hub.odii.typed.call("storyBasedList")).items[0]
    async with hub_for(body("odii-themeBasedList")) as hub:
        theme = (await hub.odii.typed.call("themeBasedList")).items[0]
    assert isinstance(story, OdiiItem) and isinstance(theme, OdiiItem)
    assert story.theme_id and "audioUrl" in story.raw  # 표본의 음성 URL 값은 비어 있다.
    assert theme.title and theme.theme_id


async def test_tour_item_key_missing_from_every_row_raises() -> None:
    page_body = copy.deepcopy(body("kor-areaBasedList2"))
    for row in rows_of(page_body):
        row["mapX"] = row.pop("mapx")
    async with client_for(page_body) as client:
        with pytest.raises(TourApiSchemaDriftError) as caught:
            await client.area_based_list()
    error = caught.value
    assert isinstance(error, TourApiParseError)
    assert error.failure_kind == "parse" and error.result_code == "SCHEMA_DRIFT"
    assert error.endpoint == "areaBasedList2"
    assert error.missing_fields == {"map_x": ("mapx",)}
    assert error.unknown_keys == ("mapX",)
    text = str(error)
    assert "TEST_KEY" not in text and rows_of(page_body)[0]["title"] not in text


async def test_warn_mode_returns_page_with_none() -> None:
    page_body = copy.deepcopy(body("kor-areaBasedList2"))
    for row in rows_of(page_body):
        del row["mapx"]
    async with client_for(page_body, schema_drift="warn") as client:
        with pytest.warns(TourApiSchemaDriftWarning, match="map_x"):
            page = await client.area_based_list()
    assert all(item.map_x is None for item in page.items)


async def test_empty_value_and_sparse_key_are_not_drift() -> None:
    page_body = copy.deepcopy(body("kor-areaBasedList2"))
    rows = rows_of(page_body)
    rows[0]["tel"] = ""
    del rows[1]["zipcode"]
    async with client_for(page_body) as client:
        page = await client.area_based_list()
    assert page.items[0].tel is None and page.items[1].zipcode is None


async def test_endpoint_only_fields_are_checked_only_on_their_endpoint() -> None:
    """`dist`는 locationBasedList2에서만 검사한다 — 다른 목록엔 원래 없다."""
    page_body = copy.deepcopy(body("kor-locationBasedList2"))
    for row in rows_of(page_body):
        del row["dist"]
    async with client_for(page_body) as client:
        with pytest.raises(TourApiSchemaDriftError, match="distance_m"):
            await client.location_based_list(radius=2000, map_x=127, map_y=37)


async def test_unregistered_typed_operation_is_not_checked() -> None:
    """행 모양이 서비스 모델과 다른 오퍼레이션(고캠핑 imageList 등)은 검사하지 않는다."""
    page_body = {"items": {"item": [{"contentId": "1", "imageUrl": "https://x"}]},
                 "numOfRows": 10, "pageNo": 1, "totalCount": 1}
    async with hub_for(page_body) as hub:
        page = await hub.gocamping.typed.call("imageList")
    assert len(page.items) == 1


async def test_raw_call_is_never_checked() -> None:
    page_body = {"items": {"item": [{"unexpected": "1"}]},
                 "numOfRows": 10, "pageNo": 1, "totalCount": 1}
    async with hub_for(page_body) as hub:
        page = await hub.call("gocamping", "basedList")
    assert page.items[0]["unexpected"] == "1"


def test_invalid_mode_is_rejected() -> None:
    with pytest.raises(TourApiRequestError, match="schema_drift"):
        KrTourApiClient("TEST_KEY", schema_drift="ignore")  # type: ignore[arg-type]
    with pytest.raises(TourApiRequestError, match="schema_drift"):
        TourApiHubClient("KEY", schema_drift="ignore")  # type: ignore[arg-type]


def test_unknown_keys_are_capped() -> None:
    row = {f"k{i:02d}": 1 for i in range(40)}
    with pytest.raises(TourApiSchemaDriftError) as caught:
        check_schema_drift([row], RowSchema({"a": ("a",)}), endpoint="x", service_name=None)
    assert len(caught.value.unknown_keys) == TourApiSchemaDriftError.MAX_UNKNOWN_KEYS


def test_registry_tables_name_model_fields() -> None:
    """표의 필드 이름이 모델 필드와 어긋나면(오타) 검사 메시지가 틀린 이름을 가리킨다."""
    from visitkorea import service_models

    models = {
        "gocamping": service_models.GoCampingItem,
        "durunubi": service_models.DurunubiCourseItem,
        "photo_gallery": service_models.PhotoGalleryItem,
        "datalab": service_models.DataLabVisitorItem,
        "odii": service_models.OdiiItem,
        "medical": service_models.MedicalTourItem,
        "wellness": service_models.WellnessTourItem,
    }
    for service, operations in service_views.SERVICE_ROW_SCHEMAS.items():
        for operation, schema in operations.items():
            model = models[service]
            if (service, operation) == ("durunubi", "routeList"):
                model = service_models.DurunubiRouteItem
            assert set(schema.fields) <= set(model.model_fields), (service, operation)


async def test_body_without_items_but_positive_total_is_not_empty() -> None:
    page_body = {"numOfRows": 10, "pageNo": 1, "totalCount": 52, "rows": []}
    async with client_for(page_body) as client:
        with pytest.raises(TourApiSchemaDriftError, match="has no rows"):
            await client.area_based_list()


async def test_empty_items_past_last_page_stays_empty() -> None:
    page_body = {"items": "", "numOfRows": 10, "pageNo": 99, "totalCount": 52}
    async with client_for(page_body) as client:
        assert (await client.area_based_list()).items == ()


#: 실응답 표본이 없어 미검증인 표/오퍼레이션. 승격하면 여기서 뺀다(`_drift.py` 절차).
UNVERIFIED_SERVICE_OPS = {
    ("durunubi", "routeList"),
    ("gocamping", "locationBasedList"), ("gocamping", "searchList"),
    ("gocamping", "basedSyncList"), ("photo_gallery", "gallerySearchList1"),
    ("odii", "themeLocationBasedList"), ("odii", "themeSearchList"),
    ("odii", "themeBasedSyncList"), ("odii", "storyLocationBasedList"),
    ("odii", "storySearchList"), ("odii", "storyBasedSyncList"),
    ("medical", "locationBasedList"), ("medical", "mdclTursmSyncList"),
    *(("wellness", op) for op in service_views.SERVICE_ROW_SCHEMAS["wellness"]),
}


def test_unverified_sets_are_explicit() -> None:
    from visitkorea import client as client_module
    from visitkorea import hub as hub_module

    unverified = {
        (service, op)
        for service, ops in service_views.SERVICE_ROW_SCHEMAS.items()
        for op, schema in ops.items()
        if not schema.verified
    }
    assert unverified == UNVERIFIED_SERVICE_OPS
    tables = {
        name for name, value in vars(client_module).items()
        if isinstance(value, RowSchema) and not value.verified
    }
    assert tables == {"_PET_TOUR_INFO"}
    related = {op for op, s in hub_module._RELATED_TOUR_BY_OPERATION.items() if not s.verified}
    assert related == {"searchKeyword1"}


async def test_wellness_drift_only_warns_even_in_raise_mode(
    caplog: pytest.LogCaptureFixture,
) -> None:
    page_body = copy.deepcopy(body("medical-areaBasedList"))
    for row in rows_of(page_body):
        del row["baseAddr"]
    async with hub_for(page_body) as hub:
        with pytest.warns(TourApiSchemaDriftWarning, match=r"addr1<-addr1/baseAddr\[미검증\]"):
            page = await hub.wellness.typed.area_based_list()
    assert all(item.addr1 is None for item in page.items)
    assert any("[미검증]" in r.getMessage() for r in caplog.records if r.name == "visitkorea")


async def test_pet_tour_drift_only_warns() -> None:
    row = {"contentid": "1", "contenttypeid": "12", "acmpyTypeCd": "동반가능"}
    async with client_for({"items": {"item": [row]}, "numOfRows": 10, "pageNo": 1,
                           "totalCount": 1}) as client:
        with pytest.warns(TourApiSchemaDriftWarning, match="미검증"):
            page = await client.detail_pet_tour("1")
    assert page.items[0].pet_companion_type == "동반가능"


async def test_drift_error_is_not_retryable_and_marks_unverified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import visitkorea.client as client_module

    mixed = RowSchema(
        client_module._TOUR_ITEM.fields, client_module._TOUR_ITEM.optional,
        unverified=frozenset({"zipcode"}),
    )
    monkeypatch.setattr(client_module, "_TOUR_ITEM", mixed)
    page_body = copy.deepcopy(body("kor-areaBasedList2"))
    for row in rows_of(page_body):
        del row["zipcode"]
        row["mapX"] = row.pop("mapx")
    async with client_for(page_body) as client:
        with pytest.raises(TourApiSchemaDriftError) as caught:
            await client.area_based_list()
    error = caught.value
    assert error.retryable is False and TourApiSchemaDriftError.retryable is False
    assert error.unverified_fields == ("zipcode",)
    assert "zipcode<-zipcode[미검증]" in str(error) and "map_x<-mapx[" not in str(error)


async def test_every_drift_is_logged_with_names_only(caplog: pytest.LogCaptureFixture) -> None:
    """warnings 기본 필터는 같은 위치 반복을 한 번만 보이므로 logger에 매번 남긴다."""
    page_body = copy.deepcopy(body("kor-areaBasedList2"))
    for row in rows_of(page_body):
        del row["mapx"]
    responses = [FakeResponse(envelope(page_body)) for _ in range(3)]
    client = KrTourApiClient("TEST_KEY", session=FakeSession(responses), schema_drift="warn")
    with caplog.at_level("WARNING", logger="visitkorea"):
        async with client:
            with pytest.warns(TourApiSchemaDriftWarning):
                for _ in range(3):
                    await client.area_based_list()
    logged = [r for r in caplog.records if r.name == "visitkorea" and "schema drift" in
              r.getMessage()]
    assert len(logged) == 3
    title = rows_of(page_body)[0]["title"]
    assert all(title not in r.getMessage() and "TEST_KEY" not in r.getMessage() for r in logged)


async def test_empty_items_within_declared_range_is_drift() -> None:
    page_body = {"items": "", "numOfRows": 10, "pageNo": 2, "totalCount": 52}
    async with client_for(page_body) as client:
        with pytest.raises(TourApiSchemaDriftError, match="has no rows") as caught:
            await client.area_based_list(page_no=2)
    assert caught.value.retryable is False


async def test_raw_call_empty_items_within_range_is_drift() -> None:
    page_body = {"items": {"item": ""}, "numOfRows": 10, "pageNo": 1, "totalCount": 3}
    async with hub_for(page_body) as hub:
        with pytest.raises(TourApiSchemaDriftError):
            await hub.call("gocamping", "basedList")


async def test_intro_table_follows_content_type() -> None:
    """kor-travel-map이 원문에서 읽는 소개 키가 타입별로 사라지면 잡는다."""
    page_body = copy.deepcopy(body("kor-detailIntro2-14-3081404"))
    for row in rows_of(page_body):
        row["usetimeCulture"] = row.pop("usetimeculture")
    async with client_for(page_body) as client:
        with pytest.raises(TourApiSchemaDriftError) as caught:
            await client.detail_intro("3081404", "14")
    assert caught.value.missing_fields == {"use_time": ("usetimeculture",)}


async def test_intro_unknown_content_type_checks_common_keys_only() -> None:
    row = {"contentid": "1", "contenttypeid": "39", "firstmenu": "국밥"}
    page_body = {"items": {"item": [row]}, "numOfRows": 10, "pageNo": 1, "totalCount": 1}
    async with client_for(page_body) as client:
        page = await client.detail_intro("1", "39")
    assert page.items[0].raw["firstmenu"] == "국밥"


async def test_odii_story_with_empty_audio_title_does_not_take_attraction_title() -> None:
    page_body = copy.deepcopy(body("odii-storyBasedList"))
    rows = rows_of(page_body)
    rows[0]["audioTitle"] = ""
    async with hub_for(page_body) as hub:
        story = (await hub.odii.typed.call("storyBasedList")).items[0]
    assert isinstance(story, OdiiItem)
    assert story.title is None and rows[0]["title"]
