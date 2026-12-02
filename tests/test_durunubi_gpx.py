"""두루누비 GPX fetch·파싱과 Durunubi·관광사진 typed 행(네트워크 없음 — httpx.MockTransport)."""

from __future__ import annotations

import httpx
import pytest

from visitkorea import (
    DurunubiCourseItem,
    DurunubiGpxTrack,
    PhotoGalleryItem,
    TourApiHubClient,
    fetch_durunubi_gpx,
    parse_durunubi_gpx,
)
from visitkorea.exceptions import (
    TourApiNoDataError,
    TourApiParseError,
    TourApiRequestError,
    TourApiServerError,
)

from .conftest import FakeResponse, FakeSession, tour_payload

GPX = b"""<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<gpx xmlns="http://www.topografix.com/GPX/1/1" creator="Korea Tourism Organization" version="1.1">
    <trk>
        <name>south-coast-1</name>
        <trkseg>
            <trkpt lat="35.1009" lon="129.1240"><ele>12.5</ele></trkpt>
            <trkpt lat="35.1012" lon="129.1251"><ele>13.0</ele></trkpt>
            <trkpt lat="35.1020" lon="129.1260"></trkpt>
        </trkseg>
        <trkseg>
            <trkpt lat="35.1100" lon="129.1300"><ele>x</ele></trkpt>
            <trkpt lat="bad" lon="129.1301"></trkpt>
            <trkpt lat="35.1110" lon="129.1310"/>
        </trkseg>
    </trk>
</gpx>
"""

URL = (
    "https://www.durunubi.kr/editImgUp.do?filePath="
    "/data/koreamobility/course/summap/T_CRS_MNG0000005116.gpx"
)


def test_parse_track_segments_points_and_elevation() -> None:
    track = parse_durunubi_gpx(GPX, source_url=URL)
    assert isinstance(track, DurunubiGpxTrack)
    assert track.name == "south-coast-1"
    assert len(track.segments) == 2
    first = track.segments[0]
    assert (first[0].lon, first[0].lat, first[0].ele) == (129.124, 35.1009, 12.5)
    assert first[2].ele is None
    # 깨진 좌표(lat="bad")는 버리고, 숫자 아닌 ele는 None이다.
    assert [(p.lon, p.lat, p.ele) for p in track.segments[1]] == [
        (129.13, 35.11, None),
        (129.131, 35.111, None),
    ]
    assert track.point_count == 5


def test_parse_route_points_when_no_track() -> None:
    gpx = b"""<gpx xmlns="http://www.topografix.com/GPX/1/1"><rte><name>r</name>
    <rtept lat="37.5" lon="127.0"/><rtept lat="37.6" lon="127.1"/></rte></gpx>"""
    track = parse_durunubi_gpx(gpx)
    assert track.name == "r"
    assert track.point_count == 2


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (
            b"<gpx xmlns='http://www.topografix.com/GPX/1/1'><trk><trkseg/></trk></gpx>",
            TourApiNoDataError,
        ),
        (b"<html><body>error</body></html>", TourApiParseError),
        (b"<gpx", TourApiParseError),
        (
            b'<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY a "aaaa">]><gpx>&a;</gpx>',
            TourApiParseError,
        ),
    ],
)
def test_parse_rejects_empty_or_unsafe_documents(body: bytes, error: type[Exception]) -> None:
    with pytest.raises(error):
        parse_durunubi_gpx(body)


def _client(handler: httpx.MockTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=handler)


async def test_fetch_downloads_and_parses() -> None:
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, content=GPX, headers={"content-type": "application/gpx+xml"})

    async with _client(httpx.MockTransport(handle)) as client:
        track = await fetch_durunubi_gpx(URL, client=client)
    assert seen == [URL]
    assert track.point_count == 5
    assert track.source_url == URL


@pytest.mark.parametrize(
    "url",
    [
        "http://www.durunubi.kr/a.gpx",
        "https://evil.example.com/a.gpx",
        "https://www.durunubi.kr.evil.com/a.gpx",
        "https://user:pw@www.durunubi.kr/a.gpx",
        "https://www.durunubi.kr:8443/a.gpx",
        "file:///etc/passwd",
    ],
)
async def test_fetch_refuses_urls_outside_the_allowlist(url: str) -> None:
    def handle(request: httpx.Request) -> httpx.Response:  # pragma: no cover - must not be called
        raise AssertionError("no request may be sent")

    async with _client(httpx.MockTransport(handle)) as client:
        with pytest.raises(TourApiRequestError) as caught:
            await fetch_durunubi_gpx(url, client=client)
    assert caught.value.failure_kind == "request"


@pytest.mark.parametrize(
    ("status", "error", "kind"),
    [
        (302, TourApiRequestError, "request"),
        (404, TourApiRequestError, "request"),
        (503, TourApiServerError, "server"),
    ],
)
async def test_fetch_classifies_http_failures(
    status: int, error: type[Exception], kind: str
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers={"location": "https://evil.example.com/"})

    async with _client(httpx.MockTransport(handle)) as client:
        with pytest.raises(error) as caught:
            await fetch_durunubi_gpx(URL, client=client)
    assert getattr(caught.value, "failure_kind", None) == kind


async def test_fetch_stops_at_the_size_cap() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=GPX)

    async with _client(httpx.MockTransport(handle)) as client:
        with pytest.raises(TourApiParseError):
            await fetch_durunubi_gpx(URL, client=client, max_bytes=64)


async def test_fetch_transport_error_is_server_failure() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    async with _client(httpx.MockTransport(handle)) as client:
        with pytest.raises(TourApiServerError):
            await fetch_durunubi_gpx(URL, client=client)


async def test_durunubi_course_reads_required_time_from_manual_field() -> None:
    session = FakeSession(
        [
            FakeResponse(
                tour_payload(
                    {
                        "routeIdx": "T_ROUTE_MNG0000000001",
                        "crsIdx": "T_CRS_MNG0000005116",
                        "crsKorNm": "남파랑길 1코스",
                        "crsDstnc": "19",
                        "crsTotlRqrmHour": "420",
                        "crsLevel": "2",
                        "crsCycle": "비순환형",
                        "crsTourInfo": "관광 포인트",
                        "travelerinfo": "여행자정보",
                        "brdDiv": "DNWW",
                        "createdtime": "20210409043400",
                        "modifiedtime": "20210409043525",
                        "gpxpath": URL,
                        "crsSummary": "",
                        "crsContents": "",
                        "sigun": "",
                    }
                )
            )
        ]
    )
    hub = TourApiHubClient("KEY", session=session)
    page = await hub.durunubi.typed.course_list()
    item = page.items[0]
    assert isinstance(item, DurunubiCourseItem)
    assert item.required_time == "420"
    assert item.cycle == "비순환형"
    assert item.tour_info == "관광 포인트"
    assert item.traveler_info == "여행자정보"
    assert item.brd_div == "DNWW"
    assert item.modified_time == "20210409043525"


async def test_photo_gallery_typed_rows() -> None:
    session = FakeSession(
        [
            FakeResponse(
                tour_payload(
                    {
                        "galContentId": "2541463",
                        "galContentTypeId": "17",
                        "galTitle": "정림사지박물관",
                        "galWebImageUrl": "https://tong.visitkorea.or.kr/cms2/website/63/2541463.jpg",
                        "galPhotographyMonth": "201708",
                        "galPhotographyLocation": "충청남도 부여군",
                        "galPhotographer": "한국관광공사 김지호",
                        "galSearchKeyword": "정림사지박물관, 부여",
                        "galCreatedtime": "20180403185048",
                        "galModifiedtime": "20261119114517",
                    }
                )
            )
        ]
    )
    hub = TourApiHubClient("KEY", session=session)
    page = await hub.photo_gallery.typed.gallery_list1()
    item = page.items[0]
    assert isinstance(item, PhotoGalleryItem)
    assert item.gallery_content_id == "2541463"
    assert item.photography_location == "충청남도 부여군"
    assert item.raw["galContentTypeId"] == "17"
