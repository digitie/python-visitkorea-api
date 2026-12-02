from __future__ import annotations

from datetime import date

import pytest
from kraddr.base import PlaceCoordinate
from pydantic import ValidationError

from visitkorea import Page, resolve_service_key
from visitkorea.client import KrTourApiClient
from visitkorea.enums import AreaCode, Arrange, ContentType, Language
from visitkorea.exceptions import TourApiAuthError, TourApiNoDataError, TourApiRequestError

from .conftest import FakeResponse, FakeSession, tour_payload
from .drift_rows import INTRO_12, complete


def sample_tour_item() -> dict[str, str]:
    return {
        "contentid": "126508",
        "contenttypeid": "12",
        "title": "경복궁",
        "addr1": "서울특별시 종로구 사직로 161",
        "addr2": "",
        "areacode": "1",
        "sigungucode": "23",
        "cat1": "A02",
        "cat2": "A0201",
        "cat3": "A02010100",
        "lDongRegnCd": "11",
        "lDongSignguCd": "110",
        "lclsSystm1": "HS",
        "lclsSystm2": "HS01",
        "lclsSystm3": "HS010100",
        "createdtime": "20240101112233",
        "modifiedtime": "20240102112233",
        "tel": "02-3700-3900",
        "firstimage": "https://example.com/main.jpg",
        "firstimage2": "https://example.com/thumb.jpg",
        "mapx": "126.9769",
        "mapy": "37.5796",
        "mlevel": "6",
        "dist": "125.4",
        "zipcode": "03045",
        "cpyrhtDivCd": "Type1",
        "showFlag": "1",
        # 형식 변경 검사: 엔드포인트별 키는 값이 없어도 원천이 보낸다.
        "eventstartdate": "",
        "eventenddate": "",
        "telname": "",
    }


def test_page_context_defaults_are_backwards_compatible():
    page = Page(items=(), total_count=0, page_no=1, num_of_rows=10, raw={})

    assert page.context.service_name is None
    assert page.context.endpoint is None
    assert page.context.request_params == {}
    assert page.context.collected_at is None
    assert page.service_name is None
    assert page.endpoint is None
    assert page.has_next_page is False
    assert page.next_page_no is None


def test_page_next_page_helpers_use_pagination_metadata():
    page = Page(items=(), total_count=11, page_no=2, num_of_rows=5, raw={})

    assert page.has_next_page is True
    assert page.next_page_no == 3


async def test_search_keyword_sends_filters_and_parses_item(fake_client_factory):
    client, session = fake_client_factory(FakeResponse(tour_payload(sample_tour_item())))

    page = await client.search_keyword(
        "궁",
        content_type_id=ContentType.TOURIST_ATTRACTION,
        l_dong_regn_cd="11",
        l_dong_signgu_cd="110",
        lcls_systm1="HS",
        arrange=Arrange.MODIFIED_WITH_IMAGE,
    )

    call = session.calls[0]
    assert call["url"].endswith("/KorService2/searchKeyword2")
    assert call["params"]["keyword"] == "궁"
    assert call["params"]["contentTypeId"] == "12"
    assert call["params"]["lDongRegnCd"] == "11"
    assert call["params"]["lDongSignguCd"] == "110"
    assert call["params"]["arrange"] == "Q"

    assert page.context.service_name == "KorService2"
    assert page.context.endpoint == "searchKeyword2"
    assert page.context.collected_at is not None
    assert page.context.collected_at.tzinfo is not None
    assert page.context.request_params["MobileOS"] == "ETC"
    assert page.context.request_params["MobileApp"] == "visitkorea"
    assert page.context.request_params["_type"] == "json"
    assert page.context.request_params["keyword"] == "궁"
    assert page.context.request_params["contentTypeId"] == "12"
    assert "serviceKey" not in page.context.request_params
    assert page.endpoint == "searchKeyword2"
    assert page.request_params == page.context.request_params

    item = page.items[0]
    assert item.content_id == "126508"
    assert item.title == "경복궁"
    assert item.addr2 is None
    assert item.map_x == 126.9769
    assert item.map_y == 37.5796
    assert item.coordinate == PlaceCoordinate(lat=37.5796, lon=126.9769)
    assert item.distance_m == 125.4
    assert item.created_time is not None
    assert item.created_time.year == 2024
    assert item.show_flag == "1"
    assert item.model_dump()["content_id"] == "126508"
    with pytest.raises(ValidationError, match="frozen"):
        item.title = "changed"  # type: ignore[misc]


async def test_festival_dates_are_normalized(fake_client_factory):
    client, session = fake_client_factory(FakeResponse(tour_payload([])))

    (
        await client.search_festival(
            date(2026, 4, 30),
            event_end_date="20260501",
            modified_time=date(2026, 4, 1),
        )
    )

    params = session.calls[0]["params"]
    assert session.calls[0]["url"].endswith("/searchFestival2")
    assert params["eventStartDate"] == "20260430"
    assert params["eventEndDate"] == "20260501"
    assert params["modifiedtime"] == "20260401"


async def test_search_festival_parses_event_dates_into_item(fake_client_factory):
    festival_row = sample_tour_item() | {
        "contentid": "999",
        "contenttypeid": "15",
        "eventstartdate": "20260501",
        "eventenddate": "20260507",
    }
    client, _session = fake_client_factory(FakeResponse(tour_payload(festival_row)))

    page = await client.search_festival(date(2026, 5, 1))

    item = page.items[0]
    assert item.event_start_date == "20260501"
    assert item.event_end_date == "20260507"
    # list 응답엔 overview/homepage가 없음 → None (detailCommon에서 보강).
    assert item.overview is None
    assert item.homepage is None


async def test_tour_item_fills_overview_homepage_when_present_in_raw(fake_client_factory):
    row = sample_tour_item() | {
        "overview": "상세 설명 텍스트",
        "homepage": '<a href="https://example.com">홈페이지</a>',
    }
    client, _session = fake_client_factory(FakeResponse(tour_payload(row)))

    page = await client.search_keyword("궁")

    item = page.items[0]
    assert item.overview == "상세 설명 텍스트"
    assert item.homepage.startswith("<a")
    # 비축제 item은 event 날짜 None.
    assert item.event_start_date is None


async def test_area_location_and_stay_endpoints(fake_client_factory):
    client, session = fake_client_factory(
        FakeResponse(tour_payload([])),
        FakeResponse(tour_payload([])),
        FakeResponse(tour_payload([])),
    )

    (await client.area_based_list(area_code=AreaCode.SEOUL, num_of_rows=5))
    (await client.location_based_list(map_x=126.9, map_y=37.5, radius=500))
    (await client.search_stay(area_code=AreaCode.SEOUL))

    assert session.calls[0]["url"].endswith("/areaBasedList2")
    assert session.calls[0]["params"]["areaCode"] == "1"
    assert session.calls[0]["params"]["numOfRows"] == 5
    assert session.calls[1]["url"].endswith("/locationBasedList2")
    assert session.calls[1]["params"]["mapX"] == 126.9
    assert session.calls[1]["params"]["radius"] == 500
    assert session.calls[2]["url"].endswith("/searchStay2")


async def test_location_radius_validation(fake_client_factory):
    client, _session = fake_client_factory(FakeResponse(tour_payload([])))

    with pytest.raises(ValueError, match="radius"):
        (await client.location_based_list(map_x=126.9, map_y=37.5, radius=20001))
    with pytest.raises(ValueError, match="coordinate"):
        (await client.location_based_list(radius=100))
    with pytest.raises(ValueError, match="cannot be combined"):
        (
            await client.location_based_list(
                coordinate=PlaceCoordinate(lat=37.5, lon=126.9),
                map_x=126.9,
                radius=100,
            )
        )


async def test_location_accepts_standard_coordinate_inputs(fake_client_factory):
    client, session = fake_client_factory(
        FakeResponse(tour_payload([])),
        FakeResponse(tour_payload([])),
        FakeResponse(tour_payload([])),
        FakeResponse(tour_payload([])),
    )

    (
        await client.location_based_list(
            coordinate=PlaceCoordinate(lat=37.5796, lon=126.9769),
            radius=1000,
        )
    )
    (await client.location_based_list(coordinate=(37.5, 127.0), radius=1000))
    (
        await client.location_based_list(
            coordinate={"longitude": 127.1, "latitude": 37.6}, radius=1000
        )
    )
    (await client.location_based_list(coordinate={"mapX": 127.2, "mapY": 37.7}, radius=1000))

    assert session.calls[0]["params"]["mapX"] == 126.9769
    assert session.calls[0]["params"]["mapY"] == 37.5796
    assert session.calls[1]["params"]["mapX"] == 127.0
    assert session.calls[2]["params"]["mapY"] == 37.6
    assert session.calls[3]["params"]["mapX"] == 127.2


async def test_more_client_validation(fake_client_factory):
    client, _session = fake_client_factory(FakeResponse(tour_payload([])))

    with pytest.raises(ValueError, match="keyword"):
        (await client.search_keyword(" "))
    with pytest.raises(ValueError, match="content_id"):
        (await client.detail_common(""))
    with pytest.raises(ValueError, match="content_id"):
        (await client.detail_images(""))
    with pytest.raises(ValueError, match="show_flag"):
        (await client.area_based_sync_list(show_flag="Y"))
    with pytest.raises(ValueError, match="page_no"):
        (await client.area_codes(page_no=0))
    with pytest.raises(ValueError, match="num_of_rows"):
        (await client.area_codes(num_of_rows=1001))
    with pytest.raises(TourApiRequestError, match="cat2"):
        (await client.category_codes(cat2="A0201"))
    with pytest.raises(TourApiRequestError, match="lcls_systm3"):
        (await client.classification_system_codes(lcls_systm1="HS", lcls_systm3="HS010100"))
    with pytest.raises(ValueError, match="content_id"):
        (await client.detail_intro("", "12"))


async def test_dependent_filter_validation(fake_client_factory):
    client, _session = fake_client_factory(FakeResponse(tour_payload([])))

    with pytest.raises(TourApiRequestError, match="sigungu_code"):
        (await client.area_based_list(sigungu_code="23"))
    with pytest.raises(TourApiRequestError, match="cat3"):
        (await client.area_based_list(cat1="A02", cat3="A02010100"))
    with pytest.raises(TourApiRequestError, match="l_dong_signgu_cd"):
        (await client.area_based_list(l_dong_signgu_cd="110"))
    with pytest.raises(TourApiRequestError, match="lcls_systm2"):
        (await client.area_based_list(lcls_systm2="HS01"))


async def test_detail_common_raises_no_data_for_empty_detail(fake_client_factory):
    client, _session = fake_client_factory(
        FakeResponse(tour_payload(None, result_code="03", result_msg="NO_DATA")),
    )

    with pytest.raises(TourApiNoDataError):
        (await client.detail_common("missing"))


async def test_detail_common_parses_detail(fake_client_factory):
    row = sample_tour_item() | {
        "homepage": "<a href='https://example.com'>홈</a>",
        "overview": "설명",
    }
    client, _session = fake_client_factory(FakeResponse(tour_payload(row)))

    detail = await client.detail_common("126508")

    assert detail.content_id == "126508"
    assert detail.homepage is not None
    assert detail.overview == "설명"
    assert detail.coordinate == PlaceCoordinate(lat=37.5796, lon=126.9769)
    assert detail.copyright_division_code == "Type1"
    assert detail.context.service_name == "KorService2"
    assert detail.context.endpoint == "detailCommon2"
    assert detail.context.request_params["contentId"] == "126508"
    assert "serviceKey" not in detail.context.request_params


async def test_detail_intro_info_and_images(fake_client_factory):
    intro = complete({"contentid": "1", "contenttypeid": "12", "infocenter": "안내"}, INTRO_12)
    repeat = {
        "contentid": "1",
        "contenttypeid": "25",
        "serialnum": "0",
        "infoname": "코스",
        "infotext": "본문",
        "fldgubun": "1",
    }
    image = {
        "contentid": "1",
        "serialnum": "1",
        "imgname": "대표",
        "originimgurl": "https://example.com/origin.jpg",
        "smallimageurl": "https://example.com/small.jpg",
        "cpyrhtDivCd": "Type3",
    }
    client, session = fake_client_factory(
        FakeResponse(tour_payload(intro)),
        FakeResponse(tour_payload(repeat)),
        FakeResponse(tour_payload(image)),
    )

    intro_page = await client.detail_intro("1", ContentType.TOURIST_ATTRACTION)
    repeat_page = await client.detail_info("1", "25")
    image_page = await client.detail_images("1", image_yn=True)

    assert intro_page.items[0].raw["infocenter"] == "안내"
    assert repeat_page.items[0].info_name == "코스"
    assert image_page.items[0].origin_img_url == "https://example.com/origin.jpg"
    assert intro_page.context.endpoint == "detailIntro2"
    assert repeat_page.context.endpoint == "detailInfo2"
    assert image_page.context.endpoint == "detailImage2"
    assert session.calls[2]["params"]["imageYN"] == "Y"
    # TourAPI 4.0 v2 rejects subImageYN with resultCode=10; it must never be sent.
    assert "subImageYN" not in session.calls[2]["params"]


async def test_detail_pet_tour_parses_typed_fields(fake_client_factory):
    row = {
        "contentid": "126508",
        "contenttypeid": "12",
        "acmpyTypeCd": "동반가능",
        "acmpyPsblCpam": "소형견",
        "acmpyNeedMtr": "목줄 필수",
        "relaAcdntRiskMtr": "낙상 주의",
        "relaPosesFcltyetc": "급수대",
        "etcAcmpyInfo": "내부 동반 불가",
        "relaFrnshPrdlst": "",
        "relaRntlPrdlst": "",
        "relaPurcPrdlst": "",
        "unmodeled_field": "원문보존",
    }
    client, session = fake_client_factory(FakeResponse(tour_payload(row)))

    page = await client.detail_pet_tour("126508")

    item = page.items[0]
    assert item.content_id == "126508"
    assert item.pet_companion_type == "동반가능"
    assert item.pet_companion_possible == "소형견"
    assert item.pet_companion_need == "목줄 필수"
    assert item.accident_risk == "낙상 주의"
    assert item.related_facility_etc == "급수대"
    assert item.etc_companion_info == "내부 동반 불가"
    assert item.raw["unmodeled_field"] == "원문보존"
    assert session.calls[0]["url"].endswith("/KorService2/detailPetTour2")
    assert session.calls[0]["params"]["contentId"] == "126508"
    assert page.context.endpoint == "detailPetTour2"

    with pytest.raises(ValueError, match="content_id"):
        (await client.detail_pet_tour(""))


async def test_sync_and_code_endpoints(fake_client_factory):
    client, session = fake_client_factory(
        FakeResponse(tour_payload(sample_tour_item())),
        FakeResponse(tour_payload({"code": "1", "name": "서울", "rnum": "1"})),
        FakeResponse(tour_payload({"lDongRegnCd": "11", "lDongRegnNm": "서울특별시", "rnum": "1"})),
        FakeResponse(tour_payload({"lclsSystm1Cd": "HS", "lclsSystm1Nm": "역사관광", "rnum": "1"})),
    )

    sync_page = await client.area_based_sync_list(show_flag="1", area_code="1", sigungu_code="23")
    area_page = await client.area_codes()
    legal_page = await client.legal_dong_codes(list_yn=True)
    lcls_page = await client.classification_system_codes(list_yn=True)

    assert sync_page.items[0].show_flag == "1"
    assert session.calls[0]["params"]["showFlag"] == "1"
    assert area_page.items[0].code == "1"
    assert legal_page.items[0].code == "11"
    assert lcls_page.items[0].name == "역사관광"


async def test_code_cache_avoids_duplicate_requests(fake_client_factory):
    cache: dict = {}
    client, session = fake_client_factory(
        FakeResponse(tour_payload({"code": "1", "name": "서울", "rnum": "1"})),
        code_cache=cache,
    )

    first = await client.area_codes()
    second = await client.area_codes()

    assert first.items[0].code == "1"
    assert second is first
    assert len(session.calls) == 1
    assert len(cache) == 1

    # A different parameter set is a distinct cache entry and would issue a new request.
    with pytest.raises(AssertionError, match="no fake response left"):
        (await client.area_codes(area_code="1"))


async def test_client_iter_pages_increments_page_no(fake_client_factory):
    client, session = fake_client_factory(
        FakeResponse(
            tour_payload(
                [
                    {"code": "1", "name": "서울", "rnum": "1"},
                    {"code": "2", "name": "인천", "rnum": "1"},
                ],
                page_no=1,
                num_of_rows=2,
                total_count=3,
            )
        ),
        FakeResponse(
            tour_payload(
                {"code": "3", "name": "대전", "rnum": "1"},
                page_no=2,
                num_of_rows=2,
                total_count=3,
            )
        ),
    )

    pages = [item async for item in client.iter_pages(client.area_codes, num_of_rows=2)]

    assert [page.page_no for page in pages] == [1, 2]
    assert [item.code for page in pages for item in page.items] == ["1", "2", "3"]
    assert [call["params"]["pageNo"] for call in session.calls] == [1, 2]
    assert all(call["params"]["numOfRows"] == 2 for call in session.calls)


async def test_client_iter_pages_no_data_is_empty_iterator(fake_client_factory):
    client, session = fake_client_factory(
        FakeResponse(tour_payload(None, result_code="03", result_msg="NO_DATA")),
    )

    pages = [item async for item in client.iter_pages(client.area_codes)]

    assert pages == []
    assert session.calls[0]["params"]["pageNo"] == 1


async def test_client_iter_pages_max_items_stops_before_next_fetch(fake_client_factory):
    client, session = fake_client_factory(
        FakeResponse(
            tour_payload(
                [
                    {"code": "1", "name": "서울", "rnum": "1"},
                    {"code": "2", "name": "인천", "rnum": "1"},
                ],
                page_no=1,
                num_of_rows=2,
                total_count=3,
            )
        ),
        FakeResponse(
            tour_payload(
                {"code": "3", "name": "대전", "rnum": "1"},
                page_no=2,
                num_of_rows=2,
                total_count=3,
            )
        ),
    )

    pages = [
        item async for item in client.iter_pages(client.area_codes, num_of_rows=2, max_items=2)
    ]

    assert [page.page_no for page in pages] == [1]
    assert len(session.calls) == 1


async def test_raw_endpoint_preserves_raw_records(fake_client_factory):
    rows = [{"custom": "value"}, {"custom": "value2"}]
    client, session = fake_client_factory(FakeResponse(tour_payload(rows)))

    page = await client.raw_endpoint("customEndpoint2", {"foo": "bar", "serviceKey": "LEAK"})

    assert page.items[0]["custom"] == "value"
    assert page.items[1]["custom"] == "value2"
    assert session.calls[0]["url"].endswith("/customEndpoint2")
    assert session.calls[0]["params"]["foo"] == "bar"
    assert page.context.endpoint == "customEndpoint2"
    assert page.context.request_params["foo"] == "bar"
    assert "serviceKey" not in page.context.request_params


async def test_env_and_language_errors(monkeypatch, tmp_path, fake_client_factory):
    monkeypatch.delenv("DATA_GO_KR_SERVICE_KEY", raising=False)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(TourApiAuthError):
        KrTourApiClient()
    with pytest.raises(TourApiAuthError):
        KrTourApiClient.from_env()
    with pytest.raises(ValueError, match="unsupported language"):
        KrTourApiClient("KEY", language="xx")
    language_client = KrTourApiClient("KEY", language=Language.KOREAN, session=FakeSession([]))
    assert language_client.service_name == "KorService2"

    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", "ENV_KEY")
    client, session = fake_client_factory(FakeResponse(tour_payload([])))
    env_client = KrTourApiClient(session=session)
    (await env_client.area_codes())
    assert client.service_key == "TEST_KEY"
    assert session.calls[0]["params"]["serviceKey"] == "ENV_KEY"


def test_dotenv_service_key_lookup_is_source_specific(monkeypatch, tmp_path):
    monkeypatch.delenv("DATA_GO_KR_SERVICE_KEY", raising=False)
    monkeypatch.delenv("VISITKOREA_API_SERVICE_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        "\n".join(
            [
                'DATA_GO_KR_SERVICE_KEY=" DATA_KEY "',
                "VISITKOREA_API_SERVICE_KEY= API_KEY ",
            ]
        ),
        encoding="utf-8",
    )

    client = KrTourApiClient.from_env(session=FakeSession([]))

    assert client.service_key == "DATA_KEY"
    assert resolve_service_key(source="api.visitkorea") == "API_KEY"
