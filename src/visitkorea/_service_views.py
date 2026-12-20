"""Row parsers and typed views that re-type generic Hub pages per service."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from ._convert import strip_or_none, to_float_or_none
from ._drift import RowSchema, check_schema_drift
from ._pagination import iter_paginated_pages
from ._redact import credential_values, redact_exception, redact_result
from .exceptions import TourApiError, TourApiParseError, TourApiRequestError
from .models import Page, RawRecord, TourApiModel
from .service_models import (
    DataLabVisitorItem,
    DurunubiCourseItem,
    DurunubiRouteItem,
    GoCampingItem,
    MedicalTourItem,
    OdiiItem,
    PhotoGalleryItem,
    WellnessTourItem,
)

if TYPE_CHECKING:
    from .hub import TourApiServiceClient

ItemParser = Callable[[Mapping[str, Any]], TourApiModel]
_T = TypeVar("_T", bound=TourApiModel)


# --- 원천 키 표 -------------------------------------------------------------------
# 서비스마다 "모델 필드 → 원천 키(alias)" 표를 두고 파서와 형식 변경 검사(`_drift.py`)가 같이 쓴다.
# 2026-12-02 실응답으로 대조했다(`tests/data/schema-drift/`).

_GOCAMPING = RowSchema({
    "content_id": ("contentId",),
    "facility_name": ("facltNm",),
    "line_intro": ("intro", "lineIntro"),
    "induty": ("induty",),
    "do_name": ("doNm",),
    "sigungu_name": ("sigunguNm",),
    "addr1": ("addr1",),
    "addr2": ("addr2",),
    "tel": ("tel",),
    "homepage": ("homepage",),
    "first_image_url": ("firstImageUrl",),
    "map_x": ("mapX",),
    "map_y": ("mapY",),
})

# 공공데이터포털 15101974 routeList_item. 실응답 확보 전에는 경고만 낸다.
_DURUNUBI_ROUTE = RowSchema({
    "route_idx": ("routeIdx",),
    "name": ("themeNm",),
    "summary": ("linemsg",),
    "description": ("themedescs",),
    "brd_div": ("brdDiv",),
    "created_time": ("createdtime",),
    "modified_time": ("modifiedtime",),
}, verified=False)

_DURUNUBI_COURSE = RowSchema({
    "route_idx": ("routeIdx",),
    "course_idx": ("crsIdx",),
    "name": ("crsKorNm",),
    "distance": ("crsDstnc",),
    # 매뉴얼·실응답 필드는 `crsTotlRqrmHour`(분)다. `crsTotlRti`는 옛 이름 fallback.
    "required_time": ("crsTotlRqrmHour", "crsTotlRti"),
    "level": ("crsLevel",),
    "summary": ("crsSummary",),
    "contents": ("crsContents",),
    "sigun": ("sigun",),
    "gpx_path": ("gpxpath",),
    "cycle": ("crsCycle",),
    "tour_info": ("crsTourInfo",),
    "traveler_info": ("travelerinfo",),
    "brd_div": ("brdDiv",),
    "created_time": ("createdtime",),
    "modified_time": ("modifiedtime",),
})

_PHOTO_GALLERY = RowSchema({
    "gallery_content_id": ("galContentId",),
    "title": ("galTitle",),
    "web_image_url": ("galWebImageUrl",),
    "photography_month": ("galPhotographyMonth",),
    "photography_location": ("galPhotographyLocation",),
    "photographer": ("galPhotographer",),
    "search_keyword": ("galSearchKeyword",),
    "created_time": ("galCreatedtime",),
    "modified_time": ("galModifiedtime",),
})

_DATALAB_FIELDS: dict[str, tuple[str, ...]] = {
    "base_ymd": ("baseYmd",),
    "daywk_name": ("daywkDivNm",),
    "area_code": ("areaCode",),
    "area_name": ("areaNm",),
    "signgu_code": ("signguCode",),
    "signgu_name": ("signguNm",),
    "tour_division_name": ("touDivNm",),
    "visitor_count": ("touNum",),
}
_DATALAB = RowSchema(_DATALAB_FIELDS)

#: Odii는 테마(관광지) 행과 이야기 행의 모양이 다르다. `tid`는 두 행 모두의 관광지 id다.
#: 2026-12-02 실응답: 이야기 음성은 `audioUrl`, 테마 이름은 테마 행의 `title`이다.
_ODII_FIELDS: dict[str, tuple[str, ...]] = {
    "story_id": ("stid", "stId"),
    # 이야기 행의 `title`은 소속 관광지 이름이다 — 이야기 제목(`audioTitle`)이 비었을 때 그것을
    # 대신 쓰지 않도록 행 종류별 표를 나눈다(`_ODII_STORY`/`_ODII_THEME`).
    "title": ("stTitle", "audioTitle"),
    "theme_id": ("themaId", "tid"),
    "theme_name": ("themaName",),
    "mp3_path": ("mp3path", "audioPath", "audioUrl"),
    "script": ("scriptDetail", "script"),
    "image_path": ("imgPath", "imageUrl"),
    "map_x": ("mapX",),
    "map_y": ("mapY",),
}
_ODII_STORY = RowSchema(_ODII_FIELDS)
_ODII_THEME = RowSchema({**_ODII_FIELDS, "title": ("title", "themaName")})


def _is_odii_story(row: Mapping[str, Any]) -> bool:
    return any(key in row for key in ("stid", "stId", "audioTitle", "stTitle"))

#: 의료·웰니스관광(2024 매뉴얼 계열)은 KorService2와 키 이름이 다르다(`contentId`, `baseAddr`,
#: `detailAddr`, `orgImage`, `mapX`/`mapY`). 옛 KorService2 이름도 계속 읽는다.
_MEDICAL_FIELDS: dict[str, tuple[str, ...]] = {
    "content_id": ("contentid", "contentId"),
    "content_type_id": ("contenttypeid",),
    "title": ("title",),
    "addr1": ("addr1", "baseAddr"),
    "addr2": ("addr2", "detailAddr"),
    "tel": ("tel",),
    "first_image": ("firstimage", "orgImage"),
    "map_x": ("mapx", "mapX"),
    "map_y": ("mapy", "mapY"),
}
# 의료관광 목록 실응답(2026-12-02)에 콘텐츠 타입 키가 없다 — 늘 None.
_MEDICAL = RowSchema(_MEDICAL_FIELDS, optional=frozenset({"content_type_id"}))
# 미검증: 웰니스는 키 미등록(403)으로 실응답을 대조하지 못했다. 같은 매뉴얼 계열이라 의료관광과
# 같은 표를 쓰되 미검증으로 둔다(사라져도 경고만).
_WELLNESS = _MEDICAL.as_unverified()


def _s(schema: RowSchema, row: Mapping[str, Any], name: str) -> str | None:
    return strip_or_none(schema.first(row, name))


def _f(schema: RowSchema, row: Mapping[str, Any], name: str) -> float | None:
    return to_float_or_none(schema.first(row, name))


def _gocamping_item(row: Mapping[str, Any]) -> GoCampingItem:
    s = _GOCAMPING
    return GoCampingItem(
        content_id=_s(s, row, "content_id"),
        facility_name=_s(s, row, "facility_name"),
        line_intro=_s(s, row, "line_intro"),
        induty=_s(s, row, "induty"),
        do_name=_s(s, row, "do_name"),
        sigungu_name=_s(s, row, "sigungu_name"),
        addr1=_s(s, row, "addr1"),
        addr2=_s(s, row, "addr2"),
        tel=_s(s, row, "tel"),
        homepage=_s(s, row, "homepage"),
        first_image_url=_s(s, row, "first_image_url"),
        map_x=_f(s, row, "map_x"),
        map_y=_f(s, row, "map_y"),
        raw=row,
    )


def _join_id(schema: RowSchema, row: Mapping[str, Any], field: str) -> str | None:
    value = schema.first(row, field)
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    return strip_or_none(value)


def _durunubi_route_item(row: Mapping[str, Any]) -> DurunubiRouteItem:
    s = _DURUNUBI_ROUTE
    return DurunubiRouteItem(
        route_idx=_join_id(s, row, "route_idx"),
        name=_s(s, row, "name"),
        summary=_s(s, row, "summary"),
        description=_s(s, row, "description"),
        brd_div=_s(s, row, "brd_div"),
        created_time=_s(s, row, "created_time"),
        modified_time=_s(s, row, "modified_time"),
        raw=row,
    )


def _durunubi_course_item(row: Mapping[str, Any]) -> DurunubiCourseItem:
    s = _DURUNUBI_COURSE
    return DurunubiCourseItem(
        route_idx=_join_id(s, row, "route_idx"),
        course_idx=_join_id(s, row, "course_idx"),
        name=_s(s, row, "name"),
        distance=_s(s, row, "distance"),
        required_time=_s(s, row, "required_time"),
        level=_s(s, row, "level"),
        summary=_s(s, row, "summary"),
        contents=_s(s, row, "contents"),
        sigun=_s(s, row, "sigun"),
        gpx_path=_s(s, row, "gpx_path"),
        cycle=_s(s, row, "cycle"),
        tour_info=_s(s, row, "tour_info"),
        traveler_info=_s(s, row, "traveler_info"),
        brd_div=_s(s, row, "brd_div"),
        created_time=_s(s, row, "created_time"),
        modified_time=_s(s, row, "modified_time"),
        raw=row,
    )


def _photo_gallery_item(row: Mapping[str, Any]) -> PhotoGalleryItem:
    s = _PHOTO_GALLERY
    return PhotoGalleryItem(
        gallery_content_id=_s(s, row, "gallery_content_id"),
        title=_s(s, row, "title"),
        web_image_url=_s(s, row, "web_image_url"),
        photography_month=_s(s, row, "photography_month"),
        photography_location=_s(s, row, "photography_location"),
        photographer=_s(s, row, "photographer"),
        search_keyword=_s(s, row, "search_keyword"),
        created_time=_s(s, row, "created_time"),
        modified_time=_s(s, row, "modified_time"),
        raw=row,
    )


def _datalab_visitor_item(row: Mapping[str, Any]) -> DataLabVisitorItem:
    s = _DATALAB
    return DataLabVisitorItem(
        base_ymd=_s(s, row, "base_ymd"),
        daywk_name=_s(s, row, "daywk_name"),
        area_code=_s(s, row, "area_code"),
        area_name=_s(s, row, "area_name"),
        signgu_code=_s(s, row, "signgu_code"),
        signgu_name=_s(s, row, "signgu_name"),
        tour_division_name=_s(s, row, "tour_division_name"),
        visitor_count=_s(s, row, "visitor_count"),
        raw=row,
    )


def _odii_item(row: Mapping[str, Any]) -> OdiiItem:
    s = _ODII_STORY if _is_odii_story(row) else _ODII_THEME
    return OdiiItem(
        story_id=_s(s, row, "story_id"),
        title=_s(s, row, "title"),
        theme_id=_s(s, row, "theme_id"),
        theme_name=_s(s, row, "theme_name"),
        mp3_path=_s(s, row, "mp3_path"),
        script=_s(s, row, "script"),
        image_path=_s(s, row, "image_path"),
        map_x=_f(s, row, "map_x"),
        map_y=_f(s, row, "map_y"),
        raw=row,
    )


def _medical_tour_item(row: Mapping[str, Any]) -> MedicalTourItem:
    s = _MEDICAL
    return MedicalTourItem(
        content_id=_s(s, row, "content_id"),
        content_type_id=_s(s, row, "content_type_id"),
        title=_s(s, row, "title"),
        addr1=_s(s, row, "addr1"),
        addr2=_s(s, row, "addr2"),
        tel=_s(s, row, "tel"),
        first_image=_s(s, row, "first_image"),
        map_x=_f(s, row, "map_x"),
        map_y=_f(s, row, "map_y"),
        raw=row,
    )


def _wellness_tour_item(row: Mapping[str, Any]) -> WellnessTourItem:
    s = _WELLNESS
    return WellnessTourItem(
        content_id=_s(s, row, "content_id"),
        content_type_id=_s(s, row, "content_type_id"),
        title=_s(s, row, "title"),
        addr1=_s(s, row, "addr1"),
        addr2=_s(s, row, "addr2"),
        tel=_s(s, row, "tel"),
        first_image=_s(s, row, "first_image"),
        map_x=_f(s, row, "map_x"),
        map_y=_f(s, row, "map_y"),
        raw=row,
    )


SERVICE_ITEM_PARSERS: dict[str, ItemParser] = {
    "gocamping": _gocamping_item,
    "durunubi": _durunubi_course_item,
    "photo_gallery": _photo_gallery_item,
    "datalab": _datalab_visitor_item,
    "odii": _odii_item,
    "medical": _medical_tour_item,
    "wellness": _wellness_tour_item,
}


_ODII_THEME_OPS = (
    "themeBasedList", "themeLocationBasedList", "themeSearchList", "themeBasedSyncList",
)
_ODII_STORY_OPS = (
    "storyBasedList", "storyLocationBasedList", "storySearchList", "storyBasedSyncList",
)
_MEDICAL_LIST_OPS = ("areaBasedList", "locationBasedList", "searchKeyword")


def _verified_if(sampled: bool, schema: RowSchema) -> RowSchema:
    return schema if sampled else schema.as_unverified()


#: typed view가 형식 변경을 검사하는 (서비스, 오퍼레이션). 행 모양이 서비스 모델과 다른 오퍼레이션
#: (고캠핑 `imageList`, 두루누비 `routeList`, 상세·코드 오퍼레이션 등)은 검사하지 않는다.
#: 2026-12-02에 표본을 뜬 오퍼레이션만 검증이다: 고캠핑 basedList, 두루누비 courseList, 관광사진
#: galleryList1, DataLab 2종, Odii themeBasedList·storyBasedList, 의료 areaBasedList·searchKeyword.
#: 같은 모양으로 문서화된 나머지는 `as_unverified()`로 둔다.
SERVICE_ROW_SCHEMAS: dict[str, dict[str, RowSchema]] = {
    "gocamping": {
        "basedList": _GOCAMPING,
        **dict.fromkeys(
            ("locationBasedList", "searchList", "basedSyncList"), _GOCAMPING.as_unverified()
        ),
    },
    "durunubi": {"courseList": _DURUNUBI_COURSE, "routeList": _DURUNUBI_ROUTE},
    "photo_gallery": {
        "galleryList1": _PHOTO_GALLERY,
        "gallerySearchList1": _PHOTO_GALLERY.as_unverified(),
    },
    "datalab": {
        # 광역 단위 목록에는 시군구가, 기초 단위 목록에는 광역이 없다(2026-12-02 실응답).
        "metcoRegnVisitrDDList": _DATALAB.with_optional("signgu_code", "signgu_name"),
        "locgoRegnVisitrDDList": _DATALAB.with_optional("area_code", "area_name"),
    },
    "odii": {
        # 테마 행에는 이야기 id·음성·대본이 없다. 두 행 모두 `themaName`은 오지 않는다(테마 이름은
        # 테마 행의 `title`).
        **{
            op: _verified_if(
                op == "themeBasedList",
                _ODII_THEME.with_optional("story_id", "mp3_path", "script", "theme_name"),
            )
            for op in _ODII_THEME_OPS
        },
        **{
            op: _verified_if(
                op == "storyBasedList", _ODII_STORY.with_optional("theme_name")
            )
            for op in _ODII_STORY_OPS
        },
    },
    "medical": {
        op: _verified_if(op in {"areaBasedList", "searchKeyword"}, _MEDICAL)
        for op in (*_MEDICAL_LIST_OPS, "mdclTursmSyncList")
    },
    "wellness": dict.fromkeys((*_MEDICAL_LIST_OPS, "wellnessTursmSyncList"), _WELLNESS),
}


def row_schema_for(service_key: str, operation: str | None) -> RowSchema | None:
    if operation is None:
        return None
    return SERVICE_ROW_SCHEMAS.get(service_key, {}).get(operation)


def require_item_parser(service_key: str) -> ItemParser:
    """Return the typed-row parser for a service key, or raise if none is registered."""

    parser = SERVICE_ITEM_PARSERS.get(service_key)
    if parser is None:
        known = ", ".join(sorted(SERVICE_ITEM_PARSERS))
        raise TourApiRequestError(
            f"{service_key}: no typed model is registered; typed services are: {known}"
        )
    return parser


def _parse_rows(
    rows: Iterable[Mapping[str, Any]],
    parser: Callable[[Mapping[str, Any]], _T],
    *,
    endpoint: str | None,
    service_name: str | None,
) -> tuple[_T, ...]:
    try:
        return tuple(parser(row) for row in rows)
    except (TypeError, ValueError) as exc:
        raise TourApiParseError(
            f"{endpoint}: failed to parse item: {exc}",
            endpoint=endpoint,
            service_name=service_name,
            failure_kind="parse",
        ) from exc


def _retype_page(page: Page[RawRecord], parser: ItemParser) -> Page[TourApiModel]:
    parsed = _parse_rows(
        page.items,
        parser,
        endpoint=page.context.endpoint,
        service_name=page.context.service_name,
    )
    return cast("Page[TourApiModel]", page.model_copy(update={"items": parsed}))


class TypedServiceView:
    """Async generic view that parses one service's raw rows into its typed model."""

    def __init__(self, client: TourApiServiceClient, parser: ItemParser) -> None:
        self._client = client
        self._parser = parser

    @property
    def operations(self) -> tuple[str, ...]:
        return self._client.operations

    async def call(
        self,
        operation: str,
        params: Mapping[str, Any] | None = None,
        *,
        page_no: int | None = 1,
        num_of_rows: int | None = 10,
        **kwargs: Any,
    ) -> Page[TourApiModel]:
        try:
            page = await self._client._call(
                operation, params=params, page_no=page_no, num_of_rows=num_of_rows, **kwargs
            )
            parser = self._parser
            if self._client.definition.key == "durunubi" and page.context.endpoint == "routeList":
                parser = _durunubi_route_item
            typed = _retype_page(page, parser)
            schema = row_schema_for(self._client.definition.key, page.context.endpoint)
            if schema is not None:
                check_schema_drift(
                    page.items, schema, endpoint=page.context.endpoint,
                    service_name=page.context.service_name, mode=self._client.schema_drift,
                )
            return redact_result(
                typed,
                self._client._http.service_key,
                *credential_values(params),
                *credential_values(kwargs),
            )

        except TourApiError as exc:
            redact_exception(
                exc,
                self._client._http.service_key,
                *credential_values(params),
                *credential_values(kwargs),
            )
            raise exc from None

    async def iter_pages(
        self,
        operation: str,
        params: Mapping[str, Any] | None = None,
        *,
        page_no: int = 1,
        num_of_rows: int = 10,
        max_pages: int | None = None,
        max_items: int | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[Page[TourApiModel]]:
        base_params = dict(params or {})
        base_params.pop("pageNo", None)
        base_params.pop("numOfRows", None)

        async def get_page(next_page_no: int, page_size: int) -> Page[TourApiModel]:
            return await self.call(
                operation,
                params=base_params,
                page_no=next_page_no,
                num_of_rows=page_size,
                **kwargs,
            )

        async for page in iter_paginated_pages(
            get_page,
            page_no=page_no,
            num_of_rows=num_of_rows,
            max_pages=max_pages,
            max_items=max_items,
        ):
            yield page

    def __getattr__(self, name: str) -> Callable[..., Any]:
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            operation = self._client._resolve_operation(name)
        except TourApiRequestError as exc:
            raise AttributeError(name) from exc

        async def caller(
            params: Mapping[str, Any] | None = None,
            *,
            page_no: int | None = 1,
            num_of_rows: int | None = 10,
            **kwargs: Any,
        ) -> Page[TourApiModel]:
            return await self.call(
                operation, params=params, page_no=page_no, num_of_rows=num_of_rows, **kwargs
            )

        return caller
