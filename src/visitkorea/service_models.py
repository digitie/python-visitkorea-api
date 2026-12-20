"""Typed response models for individual TourAPI Hub services.

These models map documented field names for each service to typed attributes. Every
model preserves the full upstream record in `raw`, so fields that are not yet stably
modeled remain accessible. Field names follow the service manuals; until they are
confirmed against live fixtures, `raw` stays the single source of truth.
"""

from __future__ import annotations

import math

from kraddr.base import PlaceCoordinate
from pydantic import Field

from .models import RawRecord, TourApiModel


class _CoordinateModel(TourApiModel):
    """Base for service models that expose WGS84 coordinates via map_x/map_y."""

    map_x: float | None
    map_y: float | None

    @property
    def coordinate(self) -> PlaceCoordinate | None:
        """Return standardized WGS84 coordinates when both axes are finite and in range."""

        if self.map_x is None or self.map_y is None:
            return None
        if not (
            math.isfinite(self.map_x)
            and math.isfinite(self.map_y)
            and -180.0 <= self.map_x <= 180.0
            and -90.0 <= self.map_y <= 90.0
        ):
            return None
        return PlaceCoordinate(lat=self.map_y, lon=self.map_x)


class GoCampingItem(_CoordinateModel):
    """Camping site record from the GoCamping service."""

    content_id: str | None
    facility_name: str | None
    line_intro: str | None
    induty: str | None
    do_name: str | None
    sigungu_name: str | None
    addr1: str | None
    addr2: str | None
    tel: str | None
    homepage: str | None
    first_image_url: str | None
    raw: RawRecord = Field(repr=False)


class DurunubiRouteItem(TourApiModel):
    """두루누비 길 정보. route_idx로 코스와 연결한다."""

    route_idx: str | None
    name: str | None
    summary: str | None
    description: str | None
    brd_div: str | None
    created_time: str | None
    modified_time: str | None
    raw: RawRecord = Field(repr=False)


class DurunubiCourseItem(TourApiModel):
    """Walking/cycling course record from the Durunubi service."""

    route_idx: str | None
    course_idx: str | None
    name: str | None
    distance: str | None
    required_time: str | None
    level: str | None
    summary: str | None
    contents: str | None
    sigun: str | None
    gpx_path: str | None
    cycle: str | None = None
    tour_info: str | None = None
    traveler_info: str | None = None
    brd_div: str | None = None
    created_time: str | None = None
    modified_time: str | None = None
    raw: RawRecord = Field(repr=False)


class PhotoGalleryItem(TourApiModel):
    """Tourism photo record from the PhotoGalleryService1 service.

    `gallery_content_id` is the gallery's own id; the response has no TourAPI place `contentid`.
    """

    gallery_content_id: str | None
    title: str | None
    web_image_url: str | None
    photography_month: str | None
    photography_location: str | None
    photographer: str | None
    search_keyword: str | None
    created_time: str | None
    modified_time: str | None
    raw: RawRecord = Field(repr=False)


class DataLabVisitorItem(TourApiModel):
    """Regional visitor-statistics record from the DataLab service."""

    base_ymd: str | None
    daywk_name: str | None
    area_code: str | None
    area_name: str | None
    signgu_code: str | None
    signgu_name: str | None
    tour_division_name: str | None
    visitor_count: str | None
    raw: RawRecord = Field(repr=False)


class OdiiItem(_CoordinateModel):
    """Audio-guide theme/story record from the Odii service."""

    story_id: str | None
    title: str | None
    theme_id: str | None
    theme_name: str | None
    mp3_path: str | None
    script: str | None
    image_path: str | None
    raw: RawRecord = Field(repr=False)


class MedicalTourItem(_CoordinateModel):
    """Medical-tourism record from the MdclTursmService service."""

    content_id: str | None
    content_type_id: str | None
    title: str | None
    addr1: str | None
    addr2: str | None
    tel: str | None
    first_image: str | None
    raw: RawRecord = Field(repr=False)


class WellnessTourItem(_CoordinateModel):
    """Wellness-tourism record from the WellnessTursmService service."""

    content_id: str | None
    content_type_id: str | None
    title: str | None
    addr1: str | None
    addr2: str | None
    tel: str | None
    first_image: str | None
    raw: RawRecord = Field(repr=False)
