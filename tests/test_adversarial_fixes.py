from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from visitkorea import KrTourApiClient, TourApiHubClient
from visitkorea._convert import to_float_or_none, to_int_or_none, to_yyyymmdd
from visitkorea._http import TourApiHttp, _raise_for_xml_error
from visitkorea._pagination import iter_paginated_pages
from visitkorea.debug import debug_error, redact_sensitive, save_fixture
from visitkorea.durunubi import parse_durunubi_gpx
from visitkorea.exceptions import (
    TourApiAuthError,
    TourApiError,
    TourApiParseError,
    TourApiRequestError,
)
from visitkorea.models import Page, TourDetail, TourItem
from visitkorea.service_models import GoCampingItem


class _FailConnectSession:
    def __init__(self) -> None:
        self.calls = 0

    async def get(self, url: str, *, params: Any = None, timeout: Any = None) -> Any:
        self.calls += 1
        raise httpx.ConnectError("connection refused")


def test_save_fixture_rejects_path_traversal(tmp_path: Path) -> None:
    for bad_name in ("../escape", "..\\escape", "/abs/path", "a/b", "a\\b", "..", ".", ""):
        with pytest.raises(ValueError, match="invalid function_name"):
            save_fixture(
                base_dir=tmp_path,
                function_name=bad_name,
                case_name="case",
                description="test",
                input_data={},
                request_data={},
                response_data={},
                parsed_result={},
                processed_result={},
            )


def test_redact_sensitive_and_debug_error_scrub_string_secrets(tmp_path: Path) -> None:
    secret = "SUPER_SECRET_KEY_12345"
    url = f"https://apis.data.go.kr/B551011/KorService2/areaCode2?serviceKey={secret}&numOfRows=1"
    redacted = redact_sensitive({"url": url, "header": f"Bearer {secret}"})
    assert secret not in redacted["url"]
    assert "serviceKey=<REDACTED>" in redacted["url"]
    assert secret not in redacted["header"]
    assert "Bearer <REDACTED>" in redacted["header"]

    exc = RuntimeError(f"failed calling {url}")
    err = debug_error(exc)
    assert secret not in err["message"]
    assert secret not in err["traceback"]

    saved = save_fixture(
        base_dir=tmp_path,
        function_name="areaCode2",
        case_name="redaction",
        description="check redaction",
        input_data={"serviceKey": secret},
        request_data={"url": url},
        response_data={"url": url},
        parsed_result={"url": url, "serviceKey": secret},
        processed_result={"note": f"api_key={secret}"},
    )
    content = saved.read_text(encoding="utf-8")
    assert secret not in content


async def test_connect_retries_are_additive_and_capped() -> None:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    session = _FailConnectSession()
    http = TourApiHttp(
        service_key="test-key",
        base_url="https://apis.data.go.kr/B551011",
        service_name="KorService2",
        mobile_os="ETC",
        mobile_app="test",
        retries=3,
        max_retries=2,
        backoff_factor=0.1,
        max_backoff=0.75,
        session=session,
        sleep=fake_sleep,
    )
    with pytest.raises(TourApiError):
        await http.get("areaCode2")

    # Additive: 1 initial + 3 connect retries + 2 max_retries = 6 total calls (not (3+1)*(2+1)=12)
    assert session.calls == 6
    assert all(delay <= 0.75 for delay in sleeps)


async def test_raw_endpoint_rejects_traversal_and_query_injection() -> None:
    async with KrTourApiClient("test-key", session=_FailConnectSession()) as client:
        for bad in ("../OtherService/op", "areaCode2?foo=bar", "areaCode2#frag", "", "a\\b"):
            with pytest.raises(TourApiRequestError) as exc_info:
                await client.raw_endpoint(bad)
            assert exc_info.value.failure_kind == "request"


def test_hub_errors_set_failure_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    for env_name in (
        "DATA_GO_KR_SERVICE_KEY",
        "VISITKOREA_API_SERVICE_KEY",
        "API_VISITKOREA_SERVICE_KEY",
        "KTO_VISITKOREA_SERVICE_KEY",
    ):
        monkeypatch.delenv(env_name, raising=False)

    with pytest.raises(TourApiAuthError) as auth_exc:
        TourApiHubClient(service_key="", service_key_source="data.go.kr")
    assert auth_exc.value.failure_kind == "auth"

    with pytest.raises(TourApiAuthError) as env_exc:
        TourApiHubClient.from_env("NON_EXISTENT_KEY_VAR", service_key_source="data.go.kr")
    assert env_exc.value.failure_kind == "auth"

    hub = TourApiHubClient("test-key")
    with pytest.raises(TourApiRequestError) as req_exc:
        hub.service("does_not_exist")
    assert req_exc.value.failure_kind == "request"


async def test_hub_debug_fetch_rejects_non_json_with_failure_kind() -> None:
    async with TourApiHubClient("test-key") as hub:
        with pytest.raises(TourApiRequestError) as exc_info:
            await hub.debug_fetch("kor", "areaCode2", response_type="xml")
        assert exc_info.value.failure_kind == "request"


def test_xml_doctype_rejected_in_gpx_and_http() -> None:
    padded = b"<!--" + b"a" * 5000 + b"-->\n<!DOCTYPE gpx><gpx/>"
    with pytest.raises(TourApiParseError):
        parse_durunubi_gpx(padded)

    with pytest.raises(TourApiParseError):
        _raise_for_xml_error(
            "<!DOCTYPE OpenAPI_ServiceResponse><OpenAPI_ServiceResponse/>",
            endpoint="areaCode2",
            service_name="KorService2",
            service_key="test-key",
        )


def test_convert_handles_non_finite_and_invalid_calendar_dates() -> None:
    assert to_int_or_none("inf") is None
    assert to_int_or_none("-inf") is None
    assert to_int_or_none("nan") is None
    assert to_float_or_none("inf") is None
    assert to_float_or_none("-inf") is None
    assert to_float_or_none("nan") is None
    assert to_yyyymmdd("20250228", field="event_start_date") == "20250228"
    with pytest.raises(ValueError, match="valid YYYYMMDD"):
        to_yyyymmdd("20259999", field="event_start_date")
    with pytest.raises(ValueError, match="valid YYYYMMDD"):
        to_yyyymmdd("20250230", field="event_start_date")


def test_coordinate_properties_return_none_for_out_of_range_or_non_finite() -> None:
    base_item_kwargs: dict[str, Any] = {
        "content_id": "1",
        "content_type_id": "12",
        "title": "t",
        "addr1": None,
        "addr2": None,
        "zipcode": None,
        "area_code": None,
        "sigungu_code": None,
        "cat1": None,
        "cat2": None,
        "cat3": None,
        "l_dong_regn_cd": None,
        "l_dong_signgu_cd": None,
        "lcls_systm1": None,
        "lcls_systm2": None,
        "lcls_systm3": None,
        "first_image": None,
        "first_image2": None,
        "map_x": 999.0,
        "map_y": 37.5,
        "map_level": None,
        "tel": None,
        "distance_m": None,
        "created_time": None,
        "modified_time": None,
        "copyright_division_code": None,
        "show_flag": None,
        "raw": {},
    }
    assert TourItem(**base_item_kwargs).coordinate is None
    assert TourItem(**{**base_item_kwargs, "map_x": float("nan")}).coordinate is None

    detail = TourDetail(
        content_id="1",
        content_type_id="12",
        title="t",
        homepage=None,
        overview=None,
        tel=None,
        tel_name=None,
        addr1=None,
        addr2=None,
        zipcode=None,
        area_code=None,
        sigungu_code=None,
        cat1=None,
        cat2=None,
        cat3=None,
        l_dong_regn_cd=None,
        l_dong_signgu_cd=None,
        lcls_systm1=None,
        lcls_systm2=None,
        lcls_systm3=None,
        first_image=None,
        first_image2=None,
        map_x=127.0,
        map_y=95.0,
        map_level=None,
        created_time=None,
        modified_time=None,
        copyright_division_code=None,
        raw={},
    )
    assert detail.coordinate is None

    camp = GoCampingItem(
        content_id="1",
        facility_name="c",
        line_intro=None,
        induty=None,
        do_name=None,
        sigungu_name=None,
        addr1=None,
        addr2=None,
        tel=None,
        homepage=None,
        first_image_url=None,
        map_x=float("inf"),
        map_y=37.5,
        raw={},
    )
    assert camp.coordinate is None


async def test_pagination_detects_stall_even_when_page_no_changes() -> None:
    async def fetch_page(page_no: int, num_of_rows: int) -> Page[dict[str, str]]:
        return Page(
            items=({"id": "1"},),
            page_no=page_no,
            num_of_rows=num_of_rows,
            total_count=10,
            raw={
                "response": {
                    "header": {"resultCode": "0000", "resultMsg": "OK"},
                    "body": {
                        "items": {"item": [{"id": "1"}]},
                        "numOfRows": num_of_rows,
                        "pageNo": page_no,
                        "totalCount": 10,
                    },
                }
            },
            endpoint="areaCode2",
            service_name="KorService2",
        )

    with pytest.raises(TourApiParseError, match="did not advance"):
        async for _ in iter_paginated_pages(fetch_page, num_of_rows=1, max_pages=5):
            pass
