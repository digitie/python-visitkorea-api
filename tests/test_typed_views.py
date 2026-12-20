from __future__ import annotations

import asyncio

import pytest

from visitkorea import (
    DataLabVisitorItem,
    DurunubiCourseItem,
    DurunubiRouteItem,
    GoCampingItem,
    MedicalTourItem,
    TourApiHubClient,
)
from visitkorea._service_views import SERVICE_ROW_SCHEMAS
from visitkorea.exceptions import TourApiRequestError

from .conftest import FakeAsyncSession, FakeResponse, FakeSession, tour_payload
from .drift_rows import DURUNUBI_COURSE, GOCAMPING, complete


async def test_typed_service_view_parses_known_services():
    session = FakeSession(
        [
            FakeResponse(
                tour_payload(
                    complete({}, GOCAMPING) | {
                        "contentId": "100",
                        "facltNm": "숲속야영장",
                        "doNm": "강원특별자치도",
                        "intro": "숲속 캠핑장 소개",
                        "mapX": "128.39",
                        "mapY": "37.55",
                        "unmodeled": "원문보존",
                    }
                )
            ),
            FakeResponse(tour_payload(complete(
                {"baseYmd": "20260501", "touNum": "1234", "areaNm": "서울"},
                SERVICE_ROW_SCHEMAS["datalab"]["metcoRegnVisitrDDList"],
            ))),
            FakeResponse(tour_payload(complete(
                {"contentid": "9", "title": "의료기관", "mapx": "127.0"},
                SERVICE_ROW_SCHEMAS["medical"]["areaBasedList"],
            ))),
        ]
    )
    hub = TourApiHubClient("KEY", session=session)

    camping = await hub.gocamping.typed.based_list(facltNm="숲")
    visitors = await hub.datalab.typed.call("metcoRegnVisitrDDList", baseYm="202605")
    medical = await hub.medical.typed.area_based_list()

    item = camping.items[0]
    assert isinstance(item, GoCampingItem)
    assert item.facility_name == "숲속야영장"
    assert item.do_name == "강원특별자치도"
    # GoCamping returns intro text under `intro` (not `lineIntro`).
    assert item.line_intro == "숲속 캠핑장 소개"
    assert item.coordinate is not None
    assert item.raw["unmodeled"] == "원문보존"
    assert session.calls[0]["url"].endswith("/GoCamping/basedList")
    assert isinstance(visitors.items[0], DataLabVisitorItem)
    assert visitors.items[0].visitor_count == "1234"
    assert isinstance(medical.items[0], MedicalTourItem)
    assert medical.items[0].title == "의료기관"


async def test_typed_service_view_iter_pages_and_unregistered_service():
    session = FakeSession(
        [
            FakeResponse(
                tour_payload(
                    [
                        complete({"crsIdx": "1", "crsKorNm": "둘레길A"}, DURUNUBI_COURSE),
                        complete({"crsIdx": "2", "crsKorNm": "둘레길B"}, DURUNUBI_COURSE),
                    ],
                    page_no=1,
                    num_of_rows=2,
                    total_count=3,
                )
            ),
            FakeResponse(
                tour_payload(
                    complete({"crsIdx": "3", "crsKorNm": "둘레길C"}, DURUNUBI_COURSE),
                    page_no=2,
                    num_of_rows=2,
                    total_count=3,
                )
            ),
        ]
    )
    hub = TourApiHubClient("KEY", session=session)

    pages = [item async for item in hub.durunubi.typed.iter_pages("courseList", num_of_rows=2)]

    names = [item.name for page in pages for item in page.items]
    assert names == ["둘레길A", "둘레길B", "둘레길C"]
    assert all(isinstance(item, DurunubiCourseItem) for page in pages for item in page.items)
    assert [call["params"]["pageNo"] for call in session.calls] == [1, 2]

    with pytest.raises(TourApiRequestError, match="no typed model"):
        _ = hub.kor.typed


async def test_typed_service_view_generic_call_stays_raw():
    row = complete({"contentId": "1", "facltNm": "캠핑"}, GOCAMPING)
    session = FakeSession([FakeResponse(tour_payload(row))])
    hub = TourApiHubClient("KEY", session=session)

    page = await hub.gocamping.based_list(facltNm="숲")

    assert not isinstance(page.items[0], GoCampingItem)
    assert page.items[0]["facltNm"] == "캠핑"


def test_async_typed_service_view():
    async def run() -> None:
        session = FakeAsyncSession(
            [
                FakeResponse(
                    tour_payload(complete({"contentId": "1", "facltNm": "캠핑장"}, GOCAMPING))
                ),
                FakeResponse(
                    tour_payload(
                        [complete({"contentId": "2", "facltNm": "A"}, GOCAMPING)],
                        page_no=1,
                        num_of_rows=1,
                        total_count=1,
                    )
                ),
            ]
        )
        hub = TourApiHubClient("KEY", session=session)

        page = await hub.gocamping.typed.based_list(facltNm="숲")
        pages = [p async for p in hub.gocamping.typed.iter_pages("basedList", num_of_rows=1)]

        assert isinstance(page.items[0], GoCampingItem)
        assert page.items[0].facility_name == "캠핑장"
        assert pages[0].items[0].facility_name == "A"

    asyncio.run(run())


async def test_durunubi_route_course_join():
    route = {
        "routeIdx": "01", "themeNm": "남파랑길", "linemsg": "한줄소개",
        "themedescs": "상세", "brdDiv": "W", "createdtime": "", "modifiedtime": "",
        "extra": "원문",
    }
    course = complete({"routeIdx": "01", "crsIdx": "C1"}, DURUNUBI_COURSE)
    session = FakeSession([FakeResponse(tour_payload(row)) for row in (route, course)])
    async with TourApiHubClient("KEY", session=session) as hub:
        view = hub.service("durunubi").typed
        pages = [p async for p in view.iter_pages("routeList", theme_name="남파랑길")]
        parent = pages[0].items[0]
        child = (await view.course_list(route_idx=parent.route_idx)).items[0]
    assert isinstance(parent, DurunubiRouteItem)
    assert (parent.name, parent.summary, parent.description) == ("남파랑길", "한줄소개", "상세")
    assert parent.raw["extra"] == "원문"
    assert isinstance(child, DurunubiCourseItem)
    assert child.route_idx == parent.route_idx == "01"
    assert session.calls[0]["params"]["themeNm"] == "남파랑길"
    assert session.calls[1]["params"]["routeIdx"] == "01"


@pytest.mark.parametrize("bad", [{}, ["01"], True, False, 1.2, " "])
async def test_durunubi_invalid_join_key(bad):
    route = complete(
        {"routeIdx": bad, "themeNm": "길"}, SERVICE_ROW_SCHEMAS["durunubi"]["routeList"]
    )
    course = complete({"routeIdx": bad, "crsIdx": bad}, DURUNUBI_COURSE)
    session = FakeSession([FakeResponse(tour_payload(row)) for row in (route, course)])
    async with TourApiHubClient("KEY", session=session) as hub:
        view = hub.durunubi.typed
        parent = (await view.route_list()).items[0]
        child = (await view.course_list()).items[0]
    assert parent.route_idx is child.route_idx is child.course_idx is None
    assert child.raw["crsIdx"] == bad
    assert parent.raw["routeIdx"] == child.raw["routeIdx"] == bad


async def test_durunubi_parent_on_second_page_and_filtered_children():
    def response(row, number=1, total=2):
        return FakeResponse(tour_payload(row, page_no=number, num_of_rows=1, total_count=total))

    schema = SERVICE_ROW_SCHEMAS["durunubi"]["routeList"]
    child = complete({"routeIdx": 7, "crsIdx": "A"}, DURUNUBI_COURSE)
    session = FakeSession([
        response(child, total=1),
        response(complete({"routeIdx": "07", "themeNm": "다른 길"}, schema)),
        response(complete({"routeIdx": "7", "themeNm": "연결할 길"}, schema), 2),
        response(child),
        response(dict(child, crsIdx="B"), 2),
    ])
    async with TourApiHubClient("KEY", session=session) as hub:
        view = hub.durunubi.typed
        key = (await view.course_list(num_of_rows=1)).items[0].route_idx
        parents = {
            row.route_idx: row.name async for page in view.iter_pages("routeList", num_of_rows=1)
            for row in page.items
        }
        children = [
            row async for page in view.iter_pages("courseList", route_idx=key, num_of_rows=1)
            for row in page.items
        ]
    assert parents[key] == "연결할 길"
    assert [(row.route_idx, row.course_idx) for row in children] == [("7", "A"), ("7", "B")]
    assert [call["params"]["routeIdx"] for call in session.calls[3:]] == ["7", "7"]
