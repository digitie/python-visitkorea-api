"""User-facing TourAPI client."""

from __future__ import annotations

import asyncio
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Mapping,
    MutableMapping,
)
from datetime import date, datetime
from typing import Any, TypeVar
from weakref import WeakValueDictionary

import httpx
from kraddr.base import PlaceCoordinate

from ._auth import DATA_GO_KR_ENV_NAMES, DEFAULT_SERVICE_KEY_SOURCE, resolve_service_key
from ._convert import (
    enum_value,
    strip_or_none,
    to_float_or_none,
    to_int_or_none,
    to_yyyymmdd,
    yn,
)
from ._drift import RowSchema, SchemaDriftMode, check_schema_drift, validate_schema_drift_mode
from ._drift import logger as drift_logger
from ._http import (
    DEFAULT_BACKOFF_FACTOR,
    DEFAULT_MAX_BACKOFF,
    DEFAULT_MAX_RETRIES,
    SessionLike,
    TimeoutValue,
    TourApiHttp,
)
from ._pagination import iter_paginated_pages
from ._provenance import call_context
from ._ratelimit import AsyncTokenBucket
from ._redact import credential_values, redact_exception, redact_result
from ._time import parse_tour_datetime
from .enums import SERVICE_NAME_BY_LANGUAGE, AreaCode, Arrange, ContentType, Language, MobileOS
from .exceptions import (
    TourApiAuthError,
    TourApiError,
    TourApiNoDataError,
    TourApiParseError,
    TourApiRequestError,
    TourApiSchemaDriftError,
)
from .models import (
    CodeItem,
    ImageInfo,
    IntroInfo,
    Page,
    PetTourInfo,
    RawRecord,
    RepeatInfo,
    TourDetail,
    TourItem,
)

DEFAULT_BASE_URL = "https://apis.data.go.kr/B551011"
DEFAULT_ENV_NAMES = DATA_GO_KR_ENV_NAMES
T = TypeVar("T")


class KrTourApiClient:
    """Asyncio-native client for Korea Tourism Organization TourAPI services."""

    def __init__(
        self,
        service_key: str | None = None,
        *,
        language: Language | str = Language.KOREAN,
        service_name: str | None = None,
        mobile_os: MobileOS | str = MobileOS.ETC,
        mobile_app: str = "visitkorea",
        base_url: str = DEFAULT_BASE_URL,
        timeout: TimeoutValue = 10.0,
        retries: int = 3,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff_factor: float = DEFAULT_BACKOFF_FACTOR,
        max_backoff: float = DEFAULT_MAX_BACKOFF,
        max_rps: float = 5.0,
        rate_limiter: AsyncTokenBucket | None = None,
        code_cache: MutableMapping[Any, Page[CodeItem]] | None = None,
        session: SessionLike | None = None,
        service_key_source: str = DEFAULT_SERVICE_KEY_SOURCE,
        schema_drift: SchemaDriftMode = "raise",
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """``schema_drift``: what to do when a source field's keys vanish from every row.

        The default ``"raise"`` raises :class:`TourApiSchemaDriftError` (a
        ``TourApiParseError``). ``"warn"`` only emits :class:`TourApiSchemaDriftWarning` and
        returns the page with that field set to ``None``.

        ``http_transport``: route every request of this client through the given
        ``httpx.AsyncBaseTransport`` (e.g. an outbound call-log wrapper). The client keeps its own
        headers, timeout and redirect policy. The transport is borrowed — closing the client does
        not close it; the caller closes it. Transport-level options the default session sets
        (``AsyncHTTPTransport(retries=0)``, connection limits) become the caller's responsibility.
        Passing both ``session`` and ``http_transport`` raises ``ValueError``.
        """
        self.schema_drift = validate_schema_drift_mode(schema_drift)
        key = resolve_service_key(
            service_key,
            source=service_key_source,
            env_names=DEFAULT_ENV_NAMES,
        )
        if not key:
            raise TourApiAuthError(
                "service_key is required. Pass service_key=... or set DATA_GO_KR_SERVICE_KEY.",
                failure_kind="auth",
            )
        resolved_service_name = service_name or _service_name_for_language(language)
        self.service_key = key
        self.service_name = resolved_service_name
        self.mobile_os = str(enum_value(mobile_os))
        self.mobile_app = mobile_app
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.rate_limiter = rate_limiter if rate_limiter is not None else AsyncTokenBucket(max_rps)
        self._code_cache = code_cache
        self._code_cache_locks: WeakValueDictionary[Any, asyncio.Lock] = WeakValueDictionary()
        self._http = TourApiHttp(
            key,
            base_url=self.base_url,
            service_name=resolved_service_name,
            mobile_os=self.mobile_os,
            mobile_app=mobile_app,
            session=session,
            timeout=timeout,
            retries=retries,
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            max_backoff=max_backoff,
            rate_limiter=self.rate_limiter,
            http_transport=http_transport,
        )

    @classmethod
    def from_env(
        cls,
        name: str = "DATA_GO_KR_SERVICE_KEY",
        *,
        fallback_names: tuple[str, ...] = (),
        service_key_source: str = DEFAULT_SERVICE_KEY_SOURCE,
        env_file_paths: Iterable[str] | None = None,
        **kwargs: Any,
    ) -> KrTourApiClient:
        """Create an async client from environment variables."""

        service_key = resolve_service_key(
            source=service_key_source,
            env_names=(name, *fallback_names),
            env_file_paths=env_file_paths,
        )
        if not service_key:
            names = ", ".join((name, *fallback_names))
            raise TourApiAuthError(
                f"none of these environment variables are set: {names}", failure_kind="auth"
            )
        return cls(service_key=service_key, **kwargs)

    async def __aenter__(self) -> KrTourApiClient:
        if self._http.closed:
            raise RuntimeError("client is closed")
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the owned httpx async client when this instance created it."""

        await self._http.aclose()

    async def raw_endpoint(
        self,
        endpoint: str,
        params: Mapping[str, Any] | None = None,
    ) -> Page[RawRecord]:
        """Call a TourAPI endpoint and return normalized raw item mappings."""

        return await self._get_page(endpoint, dict(params or {}), lambda row: row)

    async def iter_pages(
        self,
        fetch_page: Callable[..., Awaitable[Page[T]]],
        *args: Any,
        page_no: int = 1,
        num_of_rows: int = 10,
        max_pages: int | None = None,
        max_items: int | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[Page[T]]:
        """Asynchronously iterate a page-returning typed client method."""

        async def get_page(next_page_no: int, page_size: int) -> Page[T]:
            return await fetch_page(
                *args,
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

    async def area_based_list(
        self,
        *,
        content_type_id: ContentType | str | None = None,
        area_code: AreaCode | str | None = None,
        sigungu_code: str | None = None,
        cat1: str | None = None,
        cat2: str | None = None,
        cat3: str | None = None,
        l_dong_regn_cd: str | None = None,
        l_dong_signgu_cd: str | None = None,
        lcls_systm1: str | None = None,
        lcls_systm2: str | None = None,
        lcls_systm3: str | None = None,
        arrange: Arrange | str | None = Arrange.MODIFIED_WITH_IMAGE,
        modified_time: str | date | datetime | None = None,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> Page[TourItem]:
        params = self._list_params(
            content_type_id=content_type_id,
            area_code=area_code,
            sigungu_code=sigungu_code,
            cat1=cat1,
            cat2=cat2,
            cat3=cat3,
            l_dong_regn_cd=l_dong_regn_cd,
            l_dong_signgu_cd=l_dong_signgu_cd,
            lcls_systm1=lcls_systm1,
            lcls_systm2=lcls_systm2,
            lcls_systm3=lcls_systm3,
            arrange=arrange,
            modified_time=modified_time,
            page_no=page_no,
            num_of_rows=num_of_rows,
        )
        return await self._get_page("areaBasedList2", params, _tour_item, _TOUR_ITEM)

    async def location_based_list(
        self,
        *,
        radius: int,
        map_x: float | None = None,
        map_y: float | None = None,
        coordinate: PlaceCoordinate | tuple[float, float] | Mapping[str, Any] | None = None,
        content_type_id: ContentType | str | None = None,
        l_dong_regn_cd: str | None = None,
        l_dong_signgu_cd: str | None = None,
        lcls_systm1: str | None = None,
        lcls_systm2: str | None = None,
        lcls_systm3: str | None = None,
        arrange: Arrange | str | None = Arrange.DISTANCE,
        modified_time: str | date | datetime | None = None,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> Page[TourItem]:
        coordinate_value = _resolve_coordinate(map_x=map_x, map_y=map_y, coordinate=coordinate)
        if not 1 <= int(radius) <= 20000:
            raise ValueError("radius must be between 1 and 20000 meters")
        params = self._list_params(
            content_type_id=content_type_id,
            l_dong_regn_cd=l_dong_regn_cd,
            l_dong_signgu_cd=l_dong_signgu_cd,
            lcls_systm1=lcls_systm1,
            lcls_systm2=lcls_systm2,
            lcls_systm3=lcls_systm3,
            arrange=arrange,
            modified_time=modified_time,
            page_no=page_no,
            num_of_rows=num_of_rows,
        )
        params.update(
            {"mapX": coordinate_value.lon, "mapY": coordinate_value.lat, "radius": int(radius)}
        )
        return await self._get_page(
            "locationBasedList2", params, _tour_item, _TOUR_ITEM_LOCATION
        )

    async def search_keyword(
        self,
        keyword: str,
        *,
        content_type_id: ContentType | str | None = None,
        area_code: AreaCode | str | None = None,
        sigungu_code: str | None = None,
        cat1: str | None = None,
        cat2: str | None = None,
        cat3: str | None = None,
        l_dong_regn_cd: str | None = None,
        l_dong_signgu_cd: str | None = None,
        lcls_systm1: str | None = None,
        lcls_systm2: str | None = None,
        lcls_systm3: str | None = None,
        arrange: Arrange | str | None = Arrange.MODIFIED_WITH_IMAGE,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> Page[TourItem]:
        if not keyword.strip():
            raise ValueError("keyword must not be empty")
        params = self._list_params(
            content_type_id=content_type_id,
            area_code=area_code,
            sigungu_code=sigungu_code,
            cat1=cat1,
            cat2=cat2,
            cat3=cat3,
            l_dong_regn_cd=l_dong_regn_cd,
            l_dong_signgu_cd=l_dong_signgu_cd,
            lcls_systm1=lcls_systm1,
            lcls_systm2=lcls_systm2,
            lcls_systm3=lcls_systm3,
            arrange=arrange,
            page_no=page_no,
            num_of_rows=num_of_rows,
        )
        params["keyword"] = keyword
        return await self._get_page("searchKeyword2", params, _tour_item, _TOUR_ITEM)

    async def search_festival(
        self,
        event_start_date: str | date | datetime,
        *,
        event_end_date: str | date | datetime | None = None,
        area_code: AreaCode | str | None = None,
        sigungu_code: str | None = None,
        l_dong_regn_cd: str | None = None,
        l_dong_signgu_cd: str | None = None,
        lcls_systm1: str | None = None,
        lcls_systm2: str | None = None,
        lcls_systm3: str | None = None,
        arrange: Arrange | str | None = Arrange.MODIFIED_WITH_IMAGE,
        modified_time: str | date | datetime | None = None,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> Page[TourItem]:
        params = self._list_params(
            area_code=area_code,
            sigungu_code=sigungu_code,
            l_dong_regn_cd=l_dong_regn_cd,
            l_dong_signgu_cd=l_dong_signgu_cd,
            lcls_systm1=lcls_systm1,
            lcls_systm2=lcls_systm2,
            lcls_systm3=lcls_systm3,
            arrange=arrange,
            modified_time=modified_time,
            page_no=page_no,
            num_of_rows=num_of_rows,
        )
        params["eventStartDate"] = to_yyyymmdd(event_start_date, field="event_start_date")
        params["eventEndDate"] = to_yyyymmdd(event_end_date, field="event_end_date")
        return await self._get_page(
            "searchFestival2", params, _tour_item, _TOUR_ITEM_FESTIVAL
        )

    async def search_stay(
        self,
        *,
        area_code: AreaCode | str | None = None,
        sigungu_code: str | None = None,
        l_dong_regn_cd: str | None = None,
        l_dong_signgu_cd: str | None = None,
        lcls_systm1: str | None = None,
        lcls_systm2: str | None = None,
        lcls_systm3: str | None = None,
        arrange: Arrange | str | None = Arrange.MODIFIED_WITH_IMAGE,
        modified_time: str | date | datetime | None = None,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> Page[TourItem]:
        params = self._list_params(
            area_code=area_code,
            sigungu_code=sigungu_code,
            l_dong_regn_cd=l_dong_regn_cd,
            l_dong_signgu_cd=l_dong_signgu_cd,
            lcls_systm1=lcls_systm1,
            lcls_systm2=lcls_systm2,
            lcls_systm3=lcls_systm3,
            arrange=arrange,
            modified_time=modified_time,
            page_no=page_no,
            num_of_rows=num_of_rows,
        )
        return await self._get_page("searchStay2", params, _tour_item, _TOUR_ITEM)

    async def detail_common(
        self,
        content_id: str,
        *,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> TourDetail:
        if not content_id:
            raise ValueError("content_id must not be empty")
        page = await self._get_page(
            "detailCommon2",
            self._page_params(page_no=page_no, num_of_rows=num_of_rows) | {"contentId": content_id},
            _tour_detail,
            _TOUR_DETAIL,
        )
        if not page.items:
            raise TourApiNoDataError(
                f"detailCommon2 returned no item for content_id={content_id}",
                result_code="03",
                endpoint="detailCommon2",
                service_name=self.service_name,
                failure_kind="no_data",
            )
        return page.items[0].model_copy(update={"context": page.context})

    async def detail_intro(
        self,
        content_id: str,
        content_type_id: ContentType | str,
        *,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> Page[IntroInfo]:
        params = self._detail_params(content_id, content_type_id, page_no, num_of_rows)
        schema = _INTRO_BY_CONTENT_TYPE.get(str(params["contentTypeId"]), _INTRO_INFO)
        return await self._get_page("detailIntro2", params, _intro_info, schema)

    async def detail_info(
        self,
        content_id: str,
        content_type_id: ContentType | str,
        *,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> Page[RepeatInfo]:
        params = self._detail_params(content_id, content_type_id, page_no, num_of_rows)
        return await self._get_page("detailInfo2", params, _repeat_info, _REPEAT_INFO)

    async def detail_images(
        self,
        content_id: str,
        *,
        image_yn: bool | str | None = True,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> Page[ImageInfo]:
        """Fetch image records (detailImage2) for a content ID.

        TourAPI 4.0 v2 (``*Service2``) removed the v1 ``subImageYN`` flag. The gateway now
        rejects it with ``resultCode=10 INVALID_REQUEST_PARAMETER_ERROR(subImageYN)``, so this
        method only sends ``imageYN`` (``Y`` = content images, ``N`` = food-menu images).
        """

        if not content_id:
            raise ValueError("content_id must not be empty")
        params = self._page_params(page_no=page_no, num_of_rows=num_of_rows) | {
            "contentId": content_id,
            "imageYN": yn(image_yn),
        }
        return await self._get_page("detailImage2", params, _image_info, _IMAGE_INFO)

    async def detail_pet_tour(
        self,
        content_id: str,
        *,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> Page[PetTourInfo]:
        """Fetch pet-companion detail records (detailPetTour2) for a content ID."""

        if not content_id:
            raise ValueError("content_id must not be empty")
        params = self._page_params(page_no=page_no, num_of_rows=num_of_rows) | {
            "contentId": content_id,
        }
        return await self._get_page(
            "detailPetTour2", params, _pet_tour_info, _PET_TOUR_INFO
        )

    async def area_based_sync_list(
        self,
        *,
        content_type_id: ContentType | str | None = None,
        area_code: AreaCode | str | None = None,
        sigungu_code: str | None = None,
        cat1: str | None = None,
        cat2: str | None = None,
        cat3: str | None = None,
        l_dong_regn_cd: str | None = None,
        l_dong_signgu_cd: str | None = None,
        lcls_systm1: str | None = None,
        lcls_systm2: str | None = None,
        lcls_systm3: str | None = None,
        show_flag: str | None = None,
        arrange: Arrange | str | None = Arrange.MODIFIED_WITH_IMAGE,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> Page[TourItem]:
        if show_flag is not None and show_flag not in {"0", "1"}:
            raise ValueError("show_flag must be '0' or '1'")
        params = self._list_params(
            content_type_id=content_type_id,
            area_code=area_code,
            sigungu_code=sigungu_code,
            cat1=cat1,
            cat2=cat2,
            cat3=cat3,
            l_dong_regn_cd=l_dong_regn_cd,
            l_dong_signgu_cd=l_dong_signgu_cd,
            lcls_systm1=lcls_systm1,
            lcls_systm2=lcls_systm2,
            lcls_systm3=lcls_systm3,
            arrange=arrange,
            page_no=page_no,
            num_of_rows=num_of_rows,
        )
        params["showFlag"] = show_flag
        return await self._get_page(
            "areaBasedSyncList2", params, _tour_item, _TOUR_ITEM_SYNC
        )

    async def area_codes(
        self,
        area_code: AreaCode | str | None = None,
        *,
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> Page[CodeItem]:
        params = self._page_params(page_no=page_no, num_of_rows=num_of_rows) | {
            "areaCode": enum_value(area_code)
        }
        return await self._cached_code_page("areaCode2", params)

    async def category_codes(
        self,
        *,
        content_type_id: ContentType | str | None = None,
        cat1: str | None = None,
        cat2: str | None = None,
        cat3: str | None = None,
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> Page[CodeItem]:
        _validate_category_chain(cat1=cat1, cat2=cat2, cat3=cat3)
        params = self._page_params(page_no=page_no, num_of_rows=num_of_rows) | {
            "contentTypeId": enum_value(content_type_id),
            "cat1": cat1,
            "cat2": cat2,
            "cat3": cat3,
        }
        return await self._cached_code_page("categoryCode2", params)

    async def legal_dong_codes(
        self,
        *,
        l_dong_regn_cd: str | None = None,
        list_yn: bool | str | None = False,
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> Page[CodeItem]:
        params = self._page_params(page_no=page_no, num_of_rows=num_of_rows) | {
            "lDongRegnCd": l_dong_regn_cd,
            "lDongListYn": yn(list_yn),
        }
        return await self._cached_code_page("ldongCode2", params)

    async def classification_system_codes(
        self,
        *,
        lcls_systm1: str | None = None,
        lcls_systm2: str | None = None,
        lcls_systm3: str | None = None,
        list_yn: bool | str | None = False,
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> Page[CodeItem]:
        _validate_lcls_chain(
            lcls_systm1=lcls_systm1,
            lcls_systm2=lcls_systm2,
            lcls_systm3=lcls_systm3,
        )
        params = self._page_params(page_no=page_no, num_of_rows=num_of_rows) | {
            "lclsSystm1": lcls_systm1,
            "lclsSystm2": lcls_systm2,
            "lclsSystm3": lcls_systm3,
            "lclsSystmListYn": yn(list_yn),
        }
        return await self._cached_code_page("lclsSystmCode2", params)

    def _detail_params(
        self,
        content_id: str,
        content_type_id: ContentType | str,
        page_no: int,
        num_of_rows: int,
    ) -> dict[str, Any]:
        if not content_id:
            raise ValueError("content_id must not be empty")
        return self._page_params(page_no=page_no, num_of_rows=num_of_rows) | {
            "contentId": content_id,
            "contentTypeId": enum_value(content_type_id),
        }

    def _list_params(
        self,
        *,
        content_type_id: ContentType | str | None = None,
        area_code: AreaCode | str | None = None,
        sigungu_code: str | None = None,
        cat1: str | None = None,
        cat2: str | None = None,
        cat3: str | None = None,
        l_dong_regn_cd: str | None = None,
        l_dong_signgu_cd: str | None = None,
        lcls_systm1: str | None = None,
        lcls_systm2: str | None = None,
        lcls_systm3: str | None = None,
        arrange: Arrange | str | None = None,
        modified_time: str | date | datetime | None = None,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> dict[str, Any]:
        _validate_page(page_no, num_of_rows)
        _validate_legacy_area(area_code=area_code, sigungu_code=sigungu_code)
        _validate_category_chain(cat1=cat1, cat2=cat2, cat3=cat3)
        _validate_ldong_chain(
            l_dong_regn_cd=l_dong_regn_cd,
            l_dong_signgu_cd=l_dong_signgu_cd,
        )
        _validate_lcls_chain(
            lcls_systm1=lcls_systm1,
            lcls_systm2=lcls_systm2,
            lcls_systm3=lcls_systm3,
        )
        return {
            "pageNo": page_no,
            "numOfRows": num_of_rows,
            "arrange": enum_value(arrange),
            "contentTypeId": enum_value(content_type_id),
            "modifiedtime": to_yyyymmdd(modified_time, field="modified_time"),
            "areaCode": enum_value(area_code),
            "sigunguCode": sigungu_code,
            "cat1": cat1,
            "cat2": cat2,
            "cat3": cat3,
            "lDongRegnCd": l_dong_regn_cd,
            "lDongSignguCd": l_dong_signgu_cd,
            "lclsSystm1": lcls_systm1,
            "lclsSystm2": lcls_systm2,
            "lclsSystm3": lcls_systm3,
        }

    def _page_params(self, *, page_no: int, num_of_rows: int) -> dict[str, int]:
        _validate_page(page_no, num_of_rows)
        return {"pageNo": page_no, "numOfRows": num_of_rows}

    async def _cached_code_page(
        self,
        endpoint: str,
        params: Mapping[str, Any],
    ) -> Page[CodeItem]:
        if self._http.closed:
            raise RuntimeError("client is closed")
        if self._code_cache is None:
            return await self._get_page(endpoint, params, _code_item, _CODE_ITEM)
        key = _code_cache_key(endpoint, params)
        cached = self._code_cache.get(key)
        if cached is not None:
            return cached
        lock = self._code_cache_locks.setdefault(key, asyncio.Lock())
        async with lock:
            cached = self._code_cache.get(key)
            if cached is not None:
                return cached
            page = await self._get_page(endpoint, params, _code_item, _CODE_ITEM)
            self._code_cache[key] = page
            return page

    async def _get_page(
        self,
        endpoint: str,
        params: Mapping[str, Any],
        parser: Callable[[Mapping[str, Any]], T],
        schema: RowSchema | None = None,
    ) -> Page[T]:
        try:
            body = await self._http.get(endpoint, params=params)
            rows = _extract_items(body, endpoint, service_name=self.service_name)
            try:
                parsed = tuple(parser(row) for row in rows)
            except (TypeError, ValueError) as exc:
                raise TourApiParseError(
                    f"{endpoint}: failed to parse item: {exc}",
                    endpoint=endpoint,
                    service_name=self.service_name,
                    failure_kind="parse",
                ) from exc
            if schema is not None:
                check_schema_drift(
                    rows, schema, endpoint=endpoint, service_name=self.service_name,
                    mode=self.schema_drift,
                )
            raw_total_count = to_int_or_none(body.get("totalCount"))
            return redact_result(
                Page(
                    items=parsed,
                    total_count=raw_total_count if raw_total_count is not None else len(parsed),
                    page_no=to_int_or_none(params.get("pageNo"))
                    or to_int_or_none(body.get("pageNo"))
                    or 1,
                    num_of_rows=(
                        to_int_or_none(body.get("numOfRows"))
                        or to_int_or_none(params.get("numOfRows"))
                        or len(parsed)
                    ),
                    raw=body,
                    context=call_context(
                        service_name=self.service_name,
                        endpoint=endpoint,
                        mobile_os=self.mobile_os,
                        mobile_app=self.mobile_app,
                        params=params,
                    ),
                ),
                self.service_key,
                *credential_values(params),
            )

        except TourApiError as exc:
            redact_exception(exc, self.service_key, *credential_values(params))
            raise exc from None


TourApiClient = KrTourApiClient


def _code_cache_key(endpoint: str, params: Mapping[str, Any]) -> tuple[Any, ...]:
    return (endpoint, tuple(sorted((str(k), str(v)) for k, v in params.items())))


def _service_name_for_language(language: Language | str) -> str:
    try:
        return SERVICE_NAME_BY_LANGUAGE[str(language).lower()]
    except KeyError as exc:
        supported = ", ".join(sorted(SERVICE_NAME_BY_LANGUAGE))
        raise ValueError(f"unsupported language {language!r}; supported: {supported}") from exc


def _resolve_coordinate(
    *,
    map_x: float | None,
    map_y: float | None,
    coordinate: PlaceCoordinate | tuple[float, float] | Mapping[str, Any] | None,
) -> PlaceCoordinate:
    if coordinate is not None:
        if map_x is not None or map_y is not None:
            raise ValueError("coordinate cannot be combined with map_x or map_y")
        if isinstance(coordinate, PlaceCoordinate):
            return coordinate
        if isinstance(coordinate, tuple):
            return PlaceCoordinate.from_tuple(coordinate)
        if isinstance(coordinate, Mapping):
            coordinate_value = PlaceCoordinate.from_mapping(coordinate)
            if coordinate_value is None:
                raise ValueError(
                    "coordinate mapping requires longitude/latitude, lon/lat, or mapX/mapY"
                )
            return coordinate_value
        raise TypeError("coordinate must be PlaceCoordinate, (latitude, longitude), or mapping")
    if map_x is None or map_y is None:
        raise ValueError("location_based_list requires coordinate or both map_x and map_y")
    return PlaceCoordinate(lat=map_y, lon=map_x)


def _check_envelope(body: Mapping[str, Any], endpoint: str, service_name: str | None) -> None:
    """양수 totalCount인데 선언 범위 안의 페이지가 비었으면 envelope 형식 변경이다.

    `items`가 없거나 `""`·`[]`·`{"item": ""}`로 와도 `(pageNo-1)*numOfRows < totalCount`면
    행이 있어야 한다. 마지막 페이지 너머의 빈 페이지만 정상 빈 결과다.
    데이터가 없으므로 모드와 무관하게 예외다.
    """
    try:
        total = to_int_or_none(body.get("totalCount")) or 0
        size = to_int_or_none(body.get("numOfRows"))
        page = to_int_or_none(body.get("pageNo")) or 1
    except ValueError:
        return
    if total <= 0 or (size and (page - 1) * size >= total):
        return
    keys = tuple(sorted(str(key) for key in body)[: TourApiSchemaDriftError.MAX_UNKNOWN_KEYS])
    message = (
        f"{endpoint}: schema drift — totalCount={total} but page {page} has no rows "
        f"(items absent or empty; body keys: {', '.join(keys) or '-'})"
    )
    drift_logger.warning(message)
    raise TourApiSchemaDriftError(
        message,
        missing_fields={"items": ("items",)},
        unknown_keys=keys,
        endpoint=endpoint,
        service_name=service_name,
    )


def _extract_items(
    body: Mapping[str, Any],
    endpoint: str,
    *,
    service_name: str | None = None,
) -> tuple[Mapping[str, Any], ...]:
    items = body.get("items")
    if items in (None, "", []):
        _check_envelope(body, endpoint, service_name)
        return ()
    item_data: Any
    if isinstance(items, Mapping):
        item_data = items.get("item")
    else:
        item_data = items
    if item_data in (None, "", []):
        _check_envelope(body, endpoint, service_name)
        return ()
    if isinstance(item_data, Mapping):
        return (item_data,)
    if isinstance(item_data, list) and all(isinstance(item, Mapping) for item in item_data):
        return tuple(item_data)
    raise TourApiParseError(
        f"{endpoint}: response.body.items.item was not an object or list",
        endpoint=endpoint,
        service_name=service_name,
        failure_kind="parse",
    )


# --- 원천 키 표 -------------------------------------------------------------------
# 파서마다 "모델 필드 → 원천 키(alias)" 표 하나를 두고 파서와 형식 변경 검사가 같이 쓴다
# (`_drift.py`). 새 alias는 표에만 더한다. 2026-12-02 KorService2 실응답으로 키 집합을 대조했다
# (`tests/data/schema-drift/`).

_TOUR_ITEM_FIELDS: dict[str, tuple[str, ...]] = {
    "content_id": ("contentid",),
    "content_type_id": ("contenttypeid",),
    "title": ("title",),
    "addr1": ("addr1",),
    "addr2": ("addr2",),
    "area_code": ("areacode",),
    "sigungu_code": ("sigungucode",),
    "cat1": ("cat1",),
    "cat2": ("cat2",),
    "cat3": ("cat3",),
    "l_dong_regn_cd": ("lDongRegnCd",),
    "l_dong_signgu_cd": ("lDongSignguCd",),
    "lcls_systm1": ("lclsSystm1",),
    "lcls_systm2": ("lclsSystm2",),
    "lcls_systm3": ("lclsSystm3",),
    "created_time": ("createdtime",),
    "modified_time": ("modifiedtime",),
    "tel": ("tel",),
    "first_image": ("firstimage",),
    "first_image2": ("firstimage2",),
    "map_x": ("mapx",),
    "map_y": ("mapy",),
    "map_level": ("mlevel",),
    "distance_m": ("dist",),
    "zipcode": ("zipcode",),
    "copyright_division_code": ("cpyrhtDivCd",),
    "show_flag": ("showflag", "showFlag"),
    "event_start_date": ("eventstartdate",),
    "event_end_date": ("eventenddate",),
    "overview": ("overview",),
    "homepage": ("homepage",),
}
#: 목록 엔드포인트 하나에서만 오는 필드. 그 엔드포인트에서만 검사한다 —
#: `dist`는 locationBasedList2, `eventstartdate`/`eventenddate`는 searchFestival2,
#: `showflag`는 areaBasedSyncList2. `overview`/`homepage`는 목록에 오지 않는다(detail 병합용).
_TOUR_ITEM_ENDPOINT_ONLY = frozenset({
    "distance_m", "event_start_date", "event_end_date", "show_flag", "overview", "homepage",
})


def _tour_item_schema(*required_extras: str) -> RowSchema:
    return RowSchema(_TOUR_ITEM_FIELDS, _TOUR_ITEM_ENDPOINT_ONLY - frozenset(required_extras))


_TOUR_ITEM = _tour_item_schema()
_TOUR_ITEM_LOCATION = _tour_item_schema("distance_m")
_TOUR_ITEM_FESTIVAL = _tour_item_schema("event_start_date", "event_end_date")
_TOUR_ITEM_SYNC = _tour_item_schema("show_flag")

_TOUR_DETAIL = RowSchema({
    "content_id": ("contentid",),
    "content_type_id": ("contenttypeid",),
    "title": ("title",),
    "homepage": ("homepage",),
    "overview": ("overview",),
    "tel": ("tel",),
    "tel_name": ("telname",),
    "addr1": ("addr1",),
    "addr2": ("addr2",),
    "zipcode": ("zipcode",),
    "area_code": ("areacode",),
    "sigungu_code": ("sigungucode",),
    "cat1": ("cat1",),
    "cat2": ("cat2",),
    "cat3": ("cat3",),
    "l_dong_regn_cd": ("lDongRegnCd",),
    "l_dong_signgu_cd": ("lDongSignguCd",),
    "lcls_systm1": ("lclsSystm1",),
    "lcls_systm2": ("lclsSystm2",),
    "lcls_systm3": ("lclsSystm3",),
    "first_image": ("firstimage",),
    "first_image2": ("firstimage2",),
    "map_x": ("mapx",),
    "map_y": ("mapy",),
    "map_level": ("mlevel",),
    "created_time": ("createdtime",),
    "modified_time": ("modifiedtime",),
    "copyright_division_code": ("cpyrhtDivCd",),
})

#: areaCode2·categoryCode2는 `code`/`name`, 목록형(`lDongListYn=Y`·`lclsSystmListYn=Y`)은
#: 단계별 `…Cd`/`…Nm`을 준다. 앞선 alias가 먼저다.
_CODE_ITEM = RowSchema({
    "code": (
        "code", "lDongRegnCd", "lDongSignguCd", "lclsSystm1Cd", "lclsSystm2Cd", "lclsSystm3Cd",
    ),
    "name": (
        "name", "lDongRegnNm", "lDongSignguNm", "lclsSystm1Nm", "lclsSystm2Nm", "lclsSystm3Nm",
    ),
    "rnum": ("rnum",),
})

_INTRO_INFO = RowSchema({
    "content_id": ("contentid",),
    "content_type_id": ("contenttypeid",),
})


def _intro_schema(**fields: tuple[str, ...]) -> RowSchema:
    return RowSchema({**_INTRO_INFO.fields, **fields})


#: detailIntro2 행 키는 contentTypeId마다 접미사가 다르다. kor-travel-map이 원문 행에서 읽어
#: 저장하는 키(`visitkorea_attractions._INTRO_FIELDS`: 관광지 12·문화시설 14·레포츠 28)를
#: 타입별로 검사한다.
#: 2026-12-02 실응답(12: 126508, 14: 3081404·130400, 28: 2770347·2702352)으로 대조했다. 그 타입에
#: 원천이 아예 두지 않는 키(관광지의 이용요금 등)는 넣지 않는다. 다른 타입은 공통 키만 본다.
_INTRO_BY_CONTENT_TYPE: dict[str, RowSchema] = {
    "12": _intro_schema(
        use_time=("usetime",), rest_date=("restdate",), parking_info=("parking",),
        info_center=("infocenter",), pet_allowed=("chkpet",),
    ),
    "14": _intro_schema(
        use_time=("usetimeculture",), rest_date=("restdateculture",),
        parking_info=("parkingculture",), parking_fee=("parkingfee",), use_fee=("usefee",),
        discount=("discountinfo",), info_center=("infocenterculture",),
        pet_allowed=("chkpetculture",),
    ),
    "28": _intro_schema(
        use_time=("usetimeleports",), rest_date=("restdateleports",),
        parking_info=("parkingleports",), parking_fee=("parkingfeeleports",),
        use_fee=("usefeeleports",), reservation=("reservation",),
        info_center=("infocenterleports",), pet_allowed=("chkpetleports",),
    ),
}

_REPEAT_INFO = RowSchema(
    {
        "content_id": ("contentid",),
        "content_type_id": ("contenttypeid",),
        "serial_num": ("serialnum",),
        "info_name": ("infoname",),
        "info_text": ("infotext",),
        "field_group": ("fldgubun",),
        "sub_name": ("subname",),
        "sub_detail_overview": ("subdetailoverview",),
        "sub_detail_img": ("subdetailimg",),
    },
    # detailInfo2 행 모양은 contentTypeId마다 다르다(여행코스 25: `sub*`, 숙박 32: `room*`,
    # 그 밖: `serialnum`/`infoname`/`infotext`/`fldgubun`). 공통 키만 검사한다.
    optional=frozenset({
        "serial_num", "info_name", "info_text", "field_group",
        "sub_name", "sub_detail_overview", "sub_detail_img",
    }),
)

_IMAGE_INFO = RowSchema({
    "content_id": ("contentid",),
    "serial_num": ("serialnum",),
    "image_name": ("imgname",),
    "origin_img_url": ("originimgurl",),
    "small_image_url": ("smallimageurl",),
    "copyright_division_code": ("cpyrhtDivCd",),
})

#: 미검증: 2026-12-02 KorService2 `detailPetTour2`는 두 콘텐츠 모두 0행이라 실응답 키를 대조하지
#: 못했다. 표는 매뉴얼 이름이다(`_drift.py`의 승격 절차).
_PET_TOUR_INFO = RowSchema({
    "content_id": ("contentid",),
    "content_type_id": ("contenttypeid",),
    "pet_companion_type": ("acmpyTypeCd",),
    "pet_companion_possible": ("acmpyPsblCpam",),
    "pet_companion_need": ("acmpyNeedMtr",),
    "accident_risk": ("relaAcdntRiskMtr",),
    # 옛 KorPetTourService 매뉴얼 이름은 `relaPosesFclty`(관련 구비 시설)로 보인다 — 실응답으로
    # 확인하지 못해(미검증 표) 두 이름을 다 읽는다.
    "related_facility_etc": ("relaPosesFclty", "relaPosesFcltyetc"),
    "related_furnished_items": ("relaFrnshPrdlst",),
    "related_rental_items": ("relaRntlPrdlst",),
    "related_purchase_items": ("relaPurcPrdlst",),
    "etc_companion_info": ("etcAcmpyInfo",),
}, verified=False)


def _str(schema: RowSchema, row: Mapping[str, Any], name: str) -> str | None:
    return strip_or_none(schema.first(row, name))


def _tour_item(row: Mapping[str, Any]) -> TourItem:
    s = _TOUR_ITEM
    return TourItem(
        content_id=_str(s, row, "content_id"),
        content_type_id=_str(s, row, "content_type_id"),
        title=_str(s, row, "title"),
        addr1=_str(s, row, "addr1"),
        addr2=_str(s, row, "addr2"),
        area_code=_str(s, row, "area_code"),
        sigungu_code=_str(s, row, "sigungu_code"),
        cat1=_str(s, row, "cat1"),
        cat2=_str(s, row, "cat2"),
        cat3=_str(s, row, "cat3"),
        l_dong_regn_cd=_str(s, row, "l_dong_regn_cd"),
        l_dong_signgu_cd=_str(s, row, "l_dong_signgu_cd"),
        lcls_systm1=_str(s, row, "lcls_systm1"),
        lcls_systm2=_str(s, row, "lcls_systm2"),
        lcls_systm3=_str(s, row, "lcls_systm3"),
        created_time=parse_tour_datetime(s.first(row, "created_time")),
        modified_time=parse_tour_datetime(s.first(row, "modified_time")),
        tel=_str(s, row, "tel"),
        first_image=_str(s, row, "first_image"),
        first_image2=_str(s, row, "first_image2"),
        map_x=to_float_or_none(s.first(row, "map_x")),
        map_y=to_float_or_none(s.first(row, "map_y")),
        map_level=_str(s, row, "map_level"),
        distance_m=to_float_or_none(s.first(row, "distance_m")),
        zipcode=_str(s, row, "zipcode"),
        copyright_division_code=_str(s, row, "copyright_division_code"),
        show_flag=_str(s, row, "show_flag"),
        event_start_date=_str(s, row, "event_start_date"),
        event_end_date=_str(s, row, "event_end_date"),
        overview=_str(s, row, "overview"),
        homepage=_str(s, row, "homepage"),
        raw=row,
    )


def _tour_detail(row: Mapping[str, Any]) -> TourDetail:
    s = _TOUR_DETAIL
    return TourDetail(
        content_id=_str(s, row, "content_id"),
        content_type_id=_str(s, row, "content_type_id"),
        title=_str(s, row, "title"),
        homepage=_str(s, row, "homepage"),
        overview=_str(s, row, "overview"),
        tel=_str(s, row, "tel"),
        tel_name=_str(s, row, "tel_name"),
        addr1=_str(s, row, "addr1"),
        addr2=_str(s, row, "addr2"),
        zipcode=_str(s, row, "zipcode"),
        area_code=_str(s, row, "area_code"),
        sigungu_code=_str(s, row, "sigungu_code"),
        cat1=_str(s, row, "cat1"),
        cat2=_str(s, row, "cat2"),
        cat3=_str(s, row, "cat3"),
        l_dong_regn_cd=_str(s, row, "l_dong_regn_cd"),
        l_dong_signgu_cd=_str(s, row, "l_dong_signgu_cd"),
        lcls_systm1=_str(s, row, "lcls_systm1"),
        lcls_systm2=_str(s, row, "lcls_systm2"),
        lcls_systm3=_str(s, row, "lcls_systm3"),
        first_image=_str(s, row, "first_image"),
        first_image2=_str(s, row, "first_image2"),
        map_x=to_float_or_none(s.first(row, "map_x")),
        map_y=to_float_or_none(s.first(row, "map_y")),
        map_level=_str(s, row, "map_level"),
        created_time=parse_tour_datetime(s.first(row, "created_time")),
        modified_time=parse_tour_datetime(s.first(row, "modified_time")),
        copyright_division_code=_str(s, row, "copyright_division_code"),
        raw=row,
    )


def _code_item(row: Mapping[str, Any]) -> CodeItem:
    s = _CODE_ITEM
    return CodeItem(
        code=_str(s, row, "code"),
        name=_str(s, row, "name"),
        rnum=to_int_or_none(s.first(row, "rnum")),
        raw=row,
    )


def _intro_info(row: Mapping[str, Any]) -> IntroInfo:
    s = _INTRO_INFO
    return IntroInfo(
        content_id=_str(s, row, "content_id"),
        content_type_id=_str(s, row, "content_type_id"),
        raw=row,
    )


def _repeat_info(row: Mapping[str, Any]) -> RepeatInfo:
    s = _REPEAT_INFO
    return RepeatInfo(
        content_id=_str(s, row, "content_id"),
        content_type_id=_str(s, row, "content_type_id"),
        serial_num=_str(s, row, "serial_num"),
        info_name=_str(s, row, "info_name"),
        info_text=_str(s, row, "info_text"),
        field_group=_str(s, row, "field_group"),
        sub_name=_str(s, row, "sub_name"),
        sub_detail_overview=_str(s, row, "sub_detail_overview"),
        sub_detail_img=_str(s, row, "sub_detail_img"),
        raw=row,
    )


def _image_info(row: Mapping[str, Any]) -> ImageInfo:
    s = _IMAGE_INFO
    return ImageInfo(
        content_id=_str(s, row, "content_id"),
        serial_num=_str(s, row, "serial_num"),
        image_name=_str(s, row, "image_name"),
        origin_img_url=_str(s, row, "origin_img_url"),
        small_image_url=_str(s, row, "small_image_url"),
        copyright_division_code=_str(s, row, "copyright_division_code"),
        raw=row,
    )


def _pet_tour_info(row: Mapping[str, Any]) -> PetTourInfo:
    s = _PET_TOUR_INFO
    return PetTourInfo(
        content_id=_str(s, row, "content_id"),
        content_type_id=_str(s, row, "content_type_id"),
        pet_companion_type=_str(s, row, "pet_companion_type"),
        pet_companion_possible=_str(s, row, "pet_companion_possible"),
        pet_companion_need=_str(s, row, "pet_companion_need"),
        accident_risk=_str(s, row, "accident_risk"),
        related_facility_etc=_str(s, row, "related_facility_etc"),
        related_furnished_items=_str(s, row, "related_furnished_items"),
        related_rental_items=_str(s, row, "related_rental_items"),
        related_purchase_items=_str(s, row, "related_purchase_items"),
        etc_companion_info=_str(s, row, "etc_companion_info"),
        raw=row,
    )


def _validate_page(page_no: int, num_of_rows: int) -> None:
    if page_no < 1:
        raise ValueError("page_no must be >= 1")
    if not 1 <= num_of_rows <= 1000:
        raise ValueError("num_of_rows must be between 1 and 1000")


def _validate_legacy_area(*, area_code: AreaCode | str | None, sigungu_code: str | None) -> None:
    if sigungu_code and not area_code:
        raise TourApiRequestError("sigungu_code requires area_code")


def _validate_category_chain(
    *,
    cat1: str | None,
    cat2: str | None,
    cat3: str | None,
) -> None:
    if cat2 and not cat1:
        raise TourApiRequestError("cat2 requires cat1")
    if cat3 and (not cat1 or not cat2):
        raise TourApiRequestError("cat3 requires cat1 and cat2")


def _validate_ldong_chain(
    *,
    l_dong_regn_cd: str | None,
    l_dong_signgu_cd: str | None,
) -> None:
    if l_dong_signgu_cd and not l_dong_regn_cd:
        raise TourApiRequestError("l_dong_signgu_cd requires l_dong_regn_cd")


def _validate_lcls_chain(
    *,
    lcls_systm1: str | None,
    lcls_systm2: str | None,
    lcls_systm3: str | None,
) -> None:
    if lcls_systm2 and not lcls_systm1:
        raise TourApiRequestError("lcls_systm2 requires lcls_systm1")
    if lcls_systm3 and (not lcls_systm1 or not lcls_systm2):
        raise TourApiRequestError("lcls_systm3 requires lcls_systm1 and lcls_systm2")
