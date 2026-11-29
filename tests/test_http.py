from __future__ import annotations

import pytest

from visitkorea._http import DEFAULT_USER_AGENT, TourApiHttp, build_session, tourapi_request_params
from visitkorea.client import KrTourApiClient
from visitkorea.enums import MobileOS
from visitkorea.exceptions import (
    TourApiAuthError,
    TourApiError,
    TourApiNoDataError,
    TourApiParseError,
    TourApiRateLimitError,
    TourApiRequestError,
    TourApiServerError,
)

from .conftest import FakeResponse, FakeSession, tour_payload


def assert_error_metadata(
    exc: TourApiError,
    *,
    failure_kind: str,
    endpoint: str = "areaCode2",
    service_name: str = "KorService2",
    status_code: int | None = None,
    result_code: str | None = None,
) -> None:
    assert exc.failure_kind == failure_kind
    assert exc.endpoint == endpoint
    assert exc.service_name == service_name
    assert exc.status_code == status_code
    assert exc.result_code == result_code
    metadata = exc.metadata
    assert metadata["failure_kind"] == failure_kind
    assert "TEST_KEY" not in str(exc)
    assert "TEST_KEY" not in repr(exc)
    assert "TEST_KEY" not in repr(metadata)


async def test_common_request_params_and_endpoint_url(fake_client_factory):
    client, session = fake_client_factory(
        FakeResponse(tour_payload([])),
        mobile_app="UnitTest",
        mobile_os=MobileOS.WEB,
    )

    page = await client.area_codes()

    assert page.items == ()
    call = session.calls[0]
    assert call["url"] == "https://apis.data.go.kr/B551011/KorService2/areaCode2"
    assert call["params"]["serviceKey"] == "TEST_KEY"
    assert call["params"]["MobileOS"] == "WEB"
    assert call["params"]["MobileApp"] == "UnitTest"
    assert call["params"]["_type"] == "json"
    assert call["params"]["pageNo"] == 1
    assert "areaCode" not in call["params"]


async def test_service_key_whitespace_is_removed_before_request():
    session = FakeSession([FakeResponse(tour_payload([]))])
    client = KrTourApiClient(" \n TEST\t_KEY \r\n", session=session)

    (await client.area_codes())

    assert client.service_key == "TEST_KEY"
    assert session.calls[0]["params"]["serviceKey"] == "TEST_KEY"

    params = tourapi_request_params(
        service_key=" A B\nC ",
        mobile_os="WEB",
        mobile_app="UnitTest",
        params={"serviceKey": " X\tY "},
    )
    assert params["serviceKey"] == "XY"


async def test_non_json_xml_service_key_error_maps_to_auth(fake_client_factory):
    xml = """
    <OpenAPI_ServiceResponse>
      <cmmMsgHeader>
        <errMsg>SERVICE ERROR</errMsg>
        <returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg>
        <returnReasonCode>30</returnReasonCode>
      </cmmMsgHeader>
    </OpenAPI_ServiceResponse>
    """
    client, _session = fake_client_factory(
        FakeResponse(text=xml, json_error=ValueError("not json")),
    )

    with pytest.raises(TourApiAuthError, match="SERVICE_KEY_IS_NOT_REGISTERED_ERROR") as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="auth", result_code="30")


async def test_result_code_03_returns_empty_page(fake_client_factory):
    client, _session = fake_client_factory(
        FakeResponse(tour_payload(None, result_code="03", result_msg="NO_DATA")),
    )

    page = await client.area_codes()

    assert page.is_empty
    assert page.total_count == 0


async def test_result_code_0000_is_treated_as_success(fake_client_factory):
    client, _session = fake_client_factory(
        FakeResponse(tour_payload([], result_code="0000", result_msg="OK")),
    )

    page = await client.area_codes()

    assert page.items == ()


async def test_http_and_header_error_mapping(fake_client_factory):
    client, _session = fake_client_factory(FakeResponse({}, status_code=429, text="too many"))
    with pytest.raises(TourApiRateLimitError) as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="rate_limit", status_code=429)

    client, _session = fake_client_factory(
        FakeResponse(
            {
                "response": {
                    "header": {"resultCode": "99", "resultMsg": "SERVER_ERROR"},
                    "body": {},
                }
            }
        )
    )
    with pytest.raises(TourApiServerError) as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="server", result_code="99")


async def test_unregistered_ip_error_maps_to_auth_error(fake_client_factory):
    client, _session = fake_client_factory(
        FakeResponse(
            {
                "response": {
                    "header": {"resultCode": "32", "resultMsg": "UNREGISTERED_IP_ERROR"},
                    "body": {},
                }
            }
        )
    )
    with pytest.raises(TourApiAuthError) as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="auth", result_code="32")


async def test_malformed_items_shape_raises_parse_error(fake_client_factory):
    payload = tour_payload("not-a-dict")
    client, _session = fake_client_factory(FakeResponse(payload))

    with pytest.raises(TourApiParseError) as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="parse")


async def test_build_session_and_empty_service_key():
    session = build_session(retries=0)
    try:
        assert session is not None
        assert session.headers["User-Agent"] == DEFAULT_USER_AGENT
    finally:
        (await session.aclose())
    retry_session = build_session(retries=1)
    try:
        assert retry_session is not None
    finally:
        (await retry_session.aclose())

    with pytest.raises(TourApiAuthError):
        TourApiHttp(
            "",
            base_url="http://example.com",
            service_name="KorService2",
            mobile_os="ETC",
            mobile_app="test",
        )


async def test_more_http_error_branches(fake_client_factory):
    client, _session = fake_client_factory(FakeResponse("not-object"))
    with pytest.raises(TourApiParseError, match="root") as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="parse")

    client, _session = fake_client_factory(FakeResponse({"response": {}}))
    with pytest.raises(TourApiParseError, match="response.header") as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="parse")

    client, _session = fake_client_factory(
        FakeResponse({"response": {"header": {"resultCode": "00"}, "body": []}})
    )
    with pytest.raises(TourApiParseError, match="body") as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="parse")

    client, _session = fake_client_factory(
        FakeResponse({}, status_code=401, text="denied TEST_KEY")
    )
    with pytest.raises(TourApiAuthError) as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="auth", status_code=401)

    client, _session = fake_client_factory(FakeResponse({}, status_code=403, text="forbidden"))
    with pytest.raises(TourApiAuthError) as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="auth", status_code=403)

    client, _session = fake_client_factory(FakeResponse({}, status_code=400, text="bad TEST_KEY"))
    with pytest.raises(TourApiRequestError) as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="request", status_code=400)

    client, _session = fake_client_factory(FakeResponse({}, status_code=500, text="down TEST_KEY"))
    with pytest.raises(TourApiServerError) as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="server", status_code=500)


async def test_non_xml_json_parse_error_stays_parse_error(fake_client_factory):
    client, _session = fake_client_factory(
        FakeResponse(text="not xml", json_error=ValueError("bad json")),
    )

    with pytest.raises(TourApiParseError, match="not valid JSON") as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="parse")


async def test_json_openapi_service_response_errors(fake_client_factory):
    client, _session = fake_client_factory(
        FakeResponse(
            {
                "OpenAPI_ServiceResponse": {
                    "cmmMsgHeader": {
                        "returnReasonCode": "22",
                        "returnAuthMsg": "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR",
                    }
                }
            }
        )
    )
    with pytest.raises(TourApiRateLimitError) as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="rate_limit", result_code="22")

    client, _session = fake_client_factory(FakeResponse({"OpenAPI_ServiceResponse": []}))
    with pytest.raises(TourApiParseError) as exc_info:
        (await client.area_codes())
    assert_error_metadata(exc_info.value, failure_kind="parse")


async def test_json_result_code_request_error_metadata(fake_client_factory):
    client, _session = fake_client_factory(
        FakeResponse(
            {
                "response": {
                    "header": {
                        "resultCode": "10",
                        "resultMsg": "INVALID_REQUEST_PARAMETER_ERROR",
                    },
                    "body": {},
                }
            }
        )
    )

    with pytest.raises(TourApiRequestError) as exc_info:
        (await client.area_codes())

    assert_error_metadata(exc_info.value, failure_kind="request", result_code="10")


async def test_detail_no_data_error_metadata(fake_client_factory):
    client, _session = fake_client_factory(
        FakeResponse(tour_payload(None, result_code="03", result_msg="NO_DATA")),
    )

    with pytest.raises(TourApiNoDataError) as exc_info:
        (await client.detail_common("missing"))

    assert_error_metadata(
        exc_info.value,
        failure_kind="no_data",
        endpoint="detailCommon2",
        result_code="03",
    )


# Captured shape (2026-11-29, KorService2/detailImage2 with the removed v1 subImageYN flag):
# the v2 gateway answers HTTP 200 with a flat envelope instead of response.header.
FLAT_PARAM_ERROR = {
    "responseTime": "2026-11-29T15:10:29.695",
    "resultCode": "10",
    "resultMsg": "INVALID_REQUEST_PARAMETER_ERROR(subImageYN)",
}


async def test_flat_gateway_parameter_error_maps_to_request_error(fake_client_factory):
    client, _ = fake_client_factory(FakeResponse(FLAT_PARAM_ERROR))

    with pytest.raises(TourApiRequestError, match="subImageYN") as exc_info:
        await client.detail_images("126508")

    assert_error_metadata(
        exc_info.value, failure_kind="request", endpoint="detailImage2", result_code="10"
    )


@pytest.mark.parametrize(
    ("code", "message", "error_type", "failure_kind"),
    [
        ("30", "SERVICE_KEY_IS_NOT_REGISTERED_ERROR", TourApiAuthError, "auth"),
        (
            "22",
            "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR",
            TourApiRateLimitError,
            "rate_limit",
        ),
        ("20", "SERVICE_ACCESS_DENIED_ERROR", TourApiAuthError, "auth"),
        ("33", "UNSIGNED_CALL_ERROR", TourApiAuthError, "auth"),
        ("01", "APPLICATION_ERROR", TourApiServerError, "server"),
        ("02", "DB_ERROR", TourApiServerError, "server"),
        ("04", "HTTP_ERROR", TourApiServerError, "server"),
        ("05", "SERVICETIMEOUT_ERROR", TourApiServerError, "server"),
        ("99", "UNKNOWN_ERROR", TourApiServerError, "server"),
        ("11", "NO_MANDATORY_REQUEST_PARAMETERS_ERROR(contentId)", TourApiRequestError, "request"),
    ],
)
async def test_flat_gateway_error_codes_are_classified(
    fake_client_factory, code, message, error_type, failure_kind
):
    payload = {"responseTime": "2026-11-29T15:10:29.695", "resultCode": code, "resultMsg": message}
    client, _ = fake_client_factory(FakeResponse(payload))

    with pytest.raises(error_type) as exc_info:
        await client.area_codes()

    assert not isinstance(exc_info.value, TourApiParseError)
    assert_error_metadata(exc_info.value, failure_kind=failure_kind, result_code=code)


async def test_flat_gateway_no_data_returns_empty_page(fake_client_factory):
    payload = {"responseTime": "x", "resultCode": "03", "resultMsg": "NODATA_ERROR"}
    client, _ = fake_client_factory(FakeResponse(payload))

    page = await client.area_codes()

    assert page.items == ()


async def test_flat_success_code_without_envelope_stays_parse_error(fake_client_factory):
    payload = {"responseTime": "x", "resultCode": "0000", "resultMsg": "OK"}
    client, _ = fake_client_factory(FakeResponse(payload))

    with pytest.raises(TourApiParseError) as exc_info:
        await client.area_codes()

    assert_error_metadata(exc_info.value, failure_kind="parse", result_code="0000")


@pytest.mark.parametrize(
    ("code", "message"),
    [("01", "APPLICATION_ERROR"), ("02", "DB_ERROR"), ("05", "SERVICETIMEOUT_ERROR")],
)
async def test_enveloped_upstream_fault_codes_are_server_errors(fake_client_factory, code, message):
    client, _ = fake_client_factory(
        FakeResponse(tour_payload([], result_code=code, result_msg=message))
    )

    with pytest.raises(TourApiServerError) as exc_info:
        await client.area_codes()

    assert_error_metadata(exc_info.value, failure_kind="server", result_code=code)


@pytest.mark.parametrize(
    ("code", "message"),
    [("01", "APPLICATION_ERROR"), ("02", "DB_ERROR"), ("05", "SERVICETIMEOUT_ERROR")],
)
async def test_xml_upstream_fault_codes_are_server_errors(fake_client_factory, code, message):
    xml = f"""
    <OpenAPI_ServiceResponse>
      <cmmMsgHeader>
        <errMsg>SERVICE ERROR</errMsg>
        <returnAuthMsg>{message}</returnAuthMsg>
        <returnReasonCode>{code}</returnReasonCode>
      </cmmMsgHeader>
    </OpenAPI_ServiceResponse>
    """
    client, _ = fake_client_factory(FakeResponse(text=xml, json_error=ValueError("not json")))

    with pytest.raises(TourApiServerError) as exc_info:
        await client.area_codes()

    assert_error_metadata(exc_info.value, failure_kind="server", result_code=code)


async def test_integer_result_codes_are_normalized(fake_client_factory):
    # Some gateways send numeric JSON codes: 3 must mean NODATA ("03"), 1 APPLICATION_ERROR ("01").
    nodata = {"responseTime": "x", "resultCode": 3, "resultMsg": "NODATA_ERROR"}
    app_error = {"responseTime": "x", "resultCode": 1, "resultMsg": "APPLICATION_ERROR"}
    enveloped = tour_payload([])
    enveloped["response"]["header"]["resultCode"] = 3
    client, _ = fake_client_factory(
        FakeResponse(nodata), FakeResponse(app_error), FakeResponse(enveloped)
    )

    assert (await client.area_codes()).items == ()
    with pytest.raises(TourApiServerError) as exc_info:
        await client.area_codes()
    assert_error_metadata(exc_info.value, failure_kind="server", result_code="01")
    assert (await client.area_codes()).items == ()
