"""``http_transport=`` 주입 — 라이브러리가 만드는 세션이 주입 transport로 보내고, 닫지 않는다."""

from __future__ import annotations

import httpx
import pytest

from visitkorea import KrTourApiClient, TourApiHubClient, fetch_durunubi_gpx
from visitkorea._http import build_session

from .conftest import FakeSession
from .test_durunubi_gpx import GPX, URL
from .test_transport_async import payload


class RecordingTransport(httpx.AsyncBaseTransport):
    """요청을 기록하고 ``aclose`` 호출 여부를 센다."""

    def __init__(self, body: bytes | None = None, *, json_payload: object = None) -> None:
        self.requests: list[httpx.Request] = []
        self.closed = 0
        self._body = body
        self._json = json_payload

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self._body is not None:
            return httpx.Response(200, content=self._body)
        return httpx.Response(200, json=self._json)

    async def aclose(self) -> None:
        self.closed += 1


async def test_kr_tour_api_client_routes_through_injected_transport() -> None:
    transport = RecordingTransport(json_payload=payload())
    async with KrTourApiClient("mock-key", http_transport=transport, max_rps=100) as client:
        await client.area_codes()
    assert len(transport.requests) == 1
    request = transport.requests[0]
    assert request.url.path.endswith("/areaCode2")
    # 라이브러리 자신의 헤더·서비스키는 그대로 실린다.
    assert request.headers["User-Agent"].startswith("Mozilla/5.0 (compatible; visitkorea/")
    assert request.url.params["serviceKey"] == "mock-key"
    assert transport.closed == 0


async def test_hub_and_service_clients_route_through_injected_transport() -> None:
    transport = RecordingTransport(json_payload=payload())
    hub = TourApiHubClient("mock-key", http_transport=transport, max_rps=100)
    await hub.call("gocamping", "based_list")
    await hub.service("photo_gallery").call("gallery_list")
    await hub.aclose()
    assert [r.url.path.rsplit("/", 2)[-2] for r in transport.requests] == [
        "GoCamping",
        "PhotoGalleryService1",
    ]
    assert transport.closed == 0


async def test_fetch_durunubi_gpx_routes_through_injected_transport() -> None:
    transport = RecordingTransport(GPX)
    track = await fetch_durunubi_gpx(URL, http_transport=transport)
    assert [str(r.url) for r in transport.requests] == [URL]
    assert track.point_count == 5
    assert transport.closed == 0


async def test_default_session_keeps_retries_zero_transport() -> None:
    session = build_session()
    try:
        inner = session._transport
        assert isinstance(inner, httpx.AsyncHTTPTransport)
        assert inner._pool._retries == 0
        assert session.follow_redirects is True
    finally:
        await session.aclose()


@pytest.mark.parametrize("factory", ["client", "hub"])
def test_session_and_http_transport_together_is_rejected(factory: str) -> None:
    cls = KrTourApiClient if factory == "client" else TourApiHubClient
    with pytest.raises(ValueError, match="session or http_transport"):
        cls("mock-key", session=FakeSession([]), http_transport=RecordingTransport())


async def test_fetch_durunubi_gpx_rejects_client_with_http_transport() -> None:
    async with httpx.AsyncClient() as client:
        with pytest.raises(ValueError, match="session or http_transport"):
            await fetch_durunubi_gpx(URL, client=client, http_transport=RecordingTransport())


def test_http_transport_type_is_checked() -> None:
    client = KrTourApiClient("mock-key", http_transport=object())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="AsyncBaseTransport"):
        _ = client._http.session
