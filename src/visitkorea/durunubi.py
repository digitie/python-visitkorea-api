"""두루누비 코스 GPX(`courseList`의 `gpxpath`)를 받아 점 목록으로 파싱한다.

`gpxpath`는 data.go.kr 게이트웨이가 아니라 두루누비 웹(`https://www.durunubi.kr/...`)의 GPX 1.1
파일이다. 응답 값을 그대로 URL로 따라가므로 다음을 지킨다.

- https와 허용 호스트(`durunubi.kr`, `www.durunubi.kr`)만 부른다. redirect는 따라가지 않는다.
- 본문 크기 상한(`max_bytes`, 기본 5 MiB)을 넘으면 읽기를 멈추고 실패한다.
- DOCTYPE·ENTITY 선언이 있는 문서는 파싱하지 않는다(엔티티 확장 방지).

파싱은 `trk/trkseg/trkpt`를 우선하고, 트랙 점이 없으면 `rte/rtept`를 쓴다. 고도(`ele`)는
있으면 남긴다. 결과는 frozen 모델(`DurunubiGpxTrack`)이다.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from typing import Final
from urllib.parse import urlsplit

import httpx
from pydantic import Field

from ._transport import borrow_transport, reject_session_with_transport
from .exceptions import (
    TourApiNoDataError,
    TourApiParseError,
    TourApiRequestError,
    TourApiServerError,
)
from .models import TourApiModel

__all__ = [
    "DURUNUBI_GPX_ALLOWED_HOSTS",
    "DurunubiGpxPoint",
    "DurunubiGpxTrack",
    "fetch_durunubi_gpx",
    "parse_durunubi_gpx",
]

DURUNUBI_GPX_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"durunubi.kr", "www.durunubi.kr"})
"""GPX를 받아도 되는 호스트(응답 `gpxpath`를 그대로 따라가므로 좁힌다)."""

_DEFAULT_MAX_BYTES: Final = 5 * 1024 * 1024
_DEFAULT_TIMEOUT: Final = 20.0
_GPX_ENDPOINT: Final = "durunubi-gpx"


class DurunubiGpxPoint(TourApiModel):
    """GPX 점 하나(WGS84)."""

    lon: float
    lat: float
    ele: float | None = None


class DurunubiGpxTrack(TourApiModel):
    """GPX 한 파일의 선 — 세그먼트(끊긴 구간)마다 점 순서 그대로."""

    name: str | None = None
    segments: tuple[tuple[DurunubiGpxPoint, ...], ...]
    source_url: str | None = Field(default=None, repr=False)

    @property
    def point_count(self) -> int:
        return sum(len(segment) for segment in self.segments)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in element if _local(child.tag) == name]


def _point(element: ET.Element) -> DurunubiGpxPoint | None:
    try:
        lat = float(element.attrib["lat"])
        lon = float(element.attrib["lon"])
    except (KeyError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    ele: float | None = None
    for child in _children(element, "ele"):
        try:
            value = float((child.text or "").strip())
        except ValueError:
            continue
        if math.isfinite(value):
            ele = value
        break
    return DurunubiGpxPoint(lon=lon, lat=lat, ele=ele)


def _segment(points: list[ET.Element]) -> tuple[DurunubiGpxPoint, ...]:
    return tuple(point for element in points if (point := _point(element)) is not None)


def parse_durunubi_gpx(data: bytes, *, source_url: str | None = None) -> DurunubiGpxTrack:
    """GPX 1.1 문서 → :class:`DurunubiGpxTrack`.

    점이 하나도 없으면 `TourApiNoDataError`, 문서가 GPX가 아니거나 깨졌으면 `TourApiParseError`.
    """

    head = data[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in data.lower():
        raise TourApiParseError(
            "durunubi gpx: DOCTYPE/ENTITY 선언이 있는 문서는 파싱하지 않는다",
            endpoint=_GPX_ENDPOINT,
            failure_kind="parse",
        )
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise TourApiParseError(
            f"durunubi gpx: XML 파싱 실패: {exc}", endpoint=_GPX_ENDPOINT, failure_kind="parse"
        ) from exc
    if _local(root.tag) != "gpx":
        raise TourApiParseError(
            f"durunubi gpx: 최상위 요소가 gpx가 아니다({_local(root.tag)})",
            endpoint=_GPX_ENDPOINT,
            failure_kind="parse",
        )
    name: str | None = None
    segments: list[tuple[DurunubiGpxPoint, ...]] = []
    for track in _children(root, "trk"):
        if name is None:
            for child in _children(track, "name"):
                name = (child.text or "").strip() or None
                break
        for segment in _children(track, "trkseg"):
            points = _segment(_children(segment, "trkpt"))
            if points:
                segments.append(points)
    if not segments:
        for route in _children(root, "rte"):
            if name is None:
                for child in _children(route, "name"):
                    name = (child.text or "").strip() or None
                    break
            points = _segment(_children(route, "rtept"))
            if points:
                segments.append(points)
    if not segments:
        raise TourApiNoDataError(
            "durunubi gpx: 트랙·경로 점이 없다", endpoint=_GPX_ENDPOINT, failure_kind="no_data"
        )
    return DurunubiGpxTrack(name=name, segments=tuple(segments), source_url=source_url)


def _checked_url(url: str) -> str:
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or host not in DURUNUBI_GPX_ALLOWED_HOSTS:
        raise TourApiRequestError(
            f"durunubi gpx: 허용하지 않는 URL(https + {sorted(DURUNUBI_GPX_ALLOWED_HOSTS)}만)",
            endpoint=_GPX_ENDPOINT,
            failure_kind="request",
        )
    if parts.username or parts.password or (parts.port not in (None, 443)):
        raise TourApiRequestError(
            "durunubi gpx: 인증정보·비표준 포트가 든 URL은 부르지 않는다",
            endpoint=_GPX_ENDPOINT,
            failure_kind="request",
        )
    return url.strip()


async def fetch_durunubi_gpx(
    url: str,
    *,
    client: httpx.AsyncClient | None = None,
    timeout: float = _DEFAULT_TIMEOUT,
    max_bytes: int = _DEFAULT_MAX_BYTES,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> DurunubiGpxTrack:
    """두루누비 `gpxpath` 한 파일을 받아 파싱한다.

    `client`를 주면 그 세션을 쓰고 닫지 않는다(여러 코스를 받을 때 연결 재사용).
    `http_transport`를 주면 라이브러리가 만드는 세션이 그 transport로 보낸다(호출 로그 래퍼 등).
    transport는 빌린 것이라 닫지 않는다(호출자 소유). `client`와 함께 주면 `ValueError`. 실패 분류:
    URL 거부·4xx·redirect = `request`, 5xx·전송 실패 = `server`, 크기 초과·파싱 = `parse`,
    점 없음 = `no_data`.
    """

    reject_session_with_transport(client, http_transport)
    checked = _checked_url(url)
    owned = client is None
    if client is not None:
        session = client
    elif http_transport is not None:
        session = httpx.AsyncClient(
            timeout=timeout, follow_redirects=False, transport=borrow_transport(http_transport)
        )
    else:
        session = httpx.AsyncClient(timeout=timeout, follow_redirects=False)
    try:
        try:
            async with session.stream(
                "GET", checked, timeout=timeout, follow_redirects=False
            ) as response:
                status = response.status_code
                if 300 <= status < 400:
                    raise TourApiRequestError(
                        f"durunubi gpx: redirect(HTTP {status})는 따라가지 않는다",
                        status_code=status,
                        endpoint=_GPX_ENDPOINT,
                        failure_kind="request",
                    )
                if status >= 500:
                    raise TourApiServerError(
                        f"durunubi gpx: HTTP {status}",
                        status_code=status,
                        endpoint=_GPX_ENDPOINT,
                        failure_kind="server",
                    )
                if status >= 400:
                    raise TourApiRequestError(
                        f"durunubi gpx: HTTP {status}",
                        status_code=status,
                        endpoint=_GPX_ENDPOINT,
                        failure_kind="request",
                    )
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise TourApiParseError(
                            f"durunubi gpx: 본문이 상한 {max_bytes} bytes를 넘는다",
                            status_code=status,
                            endpoint=_GPX_ENDPOINT,
                            failure_kind="parse",
                        )
        except httpx.HTTPError as exc:
            raise TourApiServerError(
                f"durunubi gpx: 전송 실패: {type(exc).__name__}",
                endpoint=_GPX_ENDPOINT,
                failure_kind="server",
            ) from exc
    finally:
        if owned:
            await session.aclose()
    return parse_durunubi_gpx(bytes(body), source_url=checked)
