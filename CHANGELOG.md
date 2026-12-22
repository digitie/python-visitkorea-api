# 변경 기록

## Unreleased

- Python 기준을 3.12로 올렸다(`requires-python >=3.12`). 쓰는 앱이 모두 3.12다. CI도 3.12 하나로 돌린다. 공개 API와 해석 결과는 그대로다.
- 두루누비 길과 코스의 잘못된 연결 키는 `None`으로 처리한다.

### 호환 깨짐
- 두루누비 `typed.route_list()`는 이제 `DurunubiRouteItem`을 반환한다. [길과 코스 연결](docs/map-1691.md)을 참고한다.

- `KrTourApiClient.detail_images()`의 `sub_image_yn` 인자를 **제거**했다 — 넘기면 `TypeError`다. TourAPI 4.0 v2
  `detailImage2`(국문·다국어·무장애·반려동물)와 웰니스 `detailImage`(매뉴얼 v4.1) 모두 `subImageYN`을 받지 않고
  게이트웨이가 `resultCode=10`으로 거절하므로, 이 인자를 쓰던 호출은 원래도 매번 실패했다. 호출부에서 인자를 지우면 된다.
- `TourApiHubClient`/서비스 client의 범용 호출도 위 오퍼레이션에 `sub_image_yn`/`subImageYN`을 넘기면 게이트웨이에
  보내기 전에 `TourApiRequestError`(`failure_kind="request"`)로 거절한다(`services.REMOVED_REQUEST_PARAMS` 표).

### 추가

- **`http_transport=` 주입**: `KrTourApiClient`·`TourApiHubClient`(그가 내주는 서비스 client 포함)와
  `fetch_durunubi_gpx()`가 `http_transport: httpx.AsyncBaseTransport | None = None`을 받는다. 주면 라이브러리가
  만드는 세션의 모든 요청이 그 transport로 나간다(호출 로그 래퍼 등) — 헤더(User-Agent)·timeout·redirect
  정책은 라이브러리 것을 그대로 쓴다. transport는 **빌린 것**이라 client를 닫아도 닫지 않는다(호출자 소유).
  기본 세션의 `AsyncHTTPTransport(retries=0)`·연결 한도 같은 transport 옵션은 그때 호출자 몫이다.
  `session=`(`fetch_durunubi_gpx`는 `client=`)과 함께 주면 `ValueError`. 생략하면 종전과 같다.
- **원천 형식 변경 감지**: typed 응답 행이 1개 이상인데, 모델이 원천에서 읽는 필드의 알려진 키가 **모든 행에서
  하나도 없으면** `TourApiSchemaDriftError`(`TourApiParseError` 하위, `result_code="SCHEMA_DRIFT"`)를 낸다.
  키가 있고 값이 빈 것·희소 필드·0행은 정상이고, 새 키는 실패 사유가 아니라 메시지(`unknown_keys`)에만 실린다.
  파서마다 "모델 필드 → 원천 키" 표(`RowSchema`)를 두고 파서와 검사가 같은 표를 쓴다.
  `KrTourApiClient`/`TourApiHubClient(schema_drift="raise"|"warn")`, 기본 `"raise"`. 원문 `call()`은 검사하지 않는다.
  2026-12-02 실응답 표본(`tests/data/schema-drift/`)으로 현재 표가 원천 키와 맞는지 오프라인 검사한다.
- 형식 변경 오류는 `retryable=False`다(결정적 오류 — 재시도하지 않는다).
- **미검증 표**: 실응답 표본을 뜨지 못한 표·오퍼레이션은 미검증(`RowSchema.verified=False`)이다 — `detailPetTour2`
  (2026-12-02 0행), 웰니스 전부(키 미등록 403, 의료관광 표 복사), 표본을 뜨지 않은 같은 모양 오퍼레이션(고캠핑
  location/search/sync, 관광사진 검색, Odii 나머지 6종, 의료 위치·동기화, 연관관광지 `searchKeyword1`). 미검증
  필드만 사라지면 모드와 무관하게 경고만 내고, 검증 필드와 함께 사라지면 메시지에 `[미검증]`, 예외의
  `unverified_fields`에 실린다. 승격 절차는 `src/visitkorea/_drift.py` 머리말.
- 모든 형식 변경을 logger `visitkorea`에 매번 WARNING으로 남긴다(키 이름만). `warnings` 기본 필터는 같은 위치
  반복을 한 번만 보이기 때문이다.
- **envelope 검사**: 양수 `totalCount`인데 선언 범위 안의 페이지(`(pageNo-1)*numOfRows < totalCount`)가 비었으면 —
  `items`가 없거나 `""`·`[]`·`{"item": ""}`로 와도 — 빈 페이지 대신 `TourApiSchemaDriftError`다(원문 `call()` 포함,
  모드와 무관). 마지막 페이지 너머의 빈 페이지만 정상 빈 결과다.
- **소개(detailIntro2) 타입별 표**: kor-travel-map이 원문 행에서 읽는 소개 키(이용시간·휴무·주차·주차요금·이용요금·
  할인·예약·문의·반려동물)를 관광지(12)·문화시설(14)·레포츠(28)별로 검사한다(2026-12-02 실응답 대조). 다른 타입은
  공통 키만 본다.
- `schema_drift=` 값이 틀리면 `TourApiRequestError`(`failure_kind="request"`)다.
- Odii: 이야기 행과 테마 행의 표를 나눴다 — 이야기 제목(`audioTitle`)이 비어도 소속 관광지 `title`을 가져오지 않는다.
- 반려동물(`detailPetTour2`, 미검증): 구비 시설을 옛 KorPetTourService 이름 `relaPosesFclty`로도 읽는다.

- 두루누비 코스 GPX(`gpxpath`)를 받아 파싱하는 `fetch_durunubi_gpx`/`parse_durunubi_gpx`와 frozen 모델 `DurunubiGpxTrack`·`DurunubiGpxPoint`를 추가했습니다. https·허용 호스트(`durunubi.kr`)만, redirect 거부, 크기 상한, DOCTYPE/ENTITY 거부.
- 관광사진(`photo_gallery`) typed 행 `PhotoGalleryItem`을 등록했습니다(`galContentId`는 갤러리 자체 id — 장소 `contentid`와 잇는 필드가 응답에 없음).

### 수정

- **의료관광 typed 행이 거의 전부 None이던 문제**: `MedicalTourItem`이 KorService2 이름(`contentid`·`addr1`·
  `addr2`·`firstimage`·`mapx`·`mapy`)만 읽었는데 `MdclTursmService` 실응답(2026-12-02)은 `contentId`·`baseAddr`·
  `detailAddr`·`orgImage`·`mapX`·`mapY`를 준다. 새 이름을 읽는다(옛 이름도 유지). 응답에 콘텐츠 타입 키가 없어
  `content_type_id`는 늘 None이다. 웰니스(`WellnessTursmService`)도 같은 표를 쓴다(키 미등록으로 실응답 미검증).
  참고: 의료관광 목록은 `langDivCd=KOR`을 보내도 영문(`langDivCd=ENG`) 행을 준다 — `ENG`와 같은 273건, `JPN`은
  일본어 269건. 라이브러리는 파라미터를 그대로 보낸다(원천 동작, 2026-12-02 실측). 국문 데이터가 없는 것으로 보인다.
- **Odii typed 행**: 이야기 음성 `audioUrl`(→ `mp3_path`), 관광지 id `tid`(→ `theme_id`), 테마 행 이름 `title`
  (→ `title`)을 읽는다. 지금까지 셋 다 늘 None이었다. `theme_name`(`themaName`)은 현행 응답에 없어 늘 None이다.
- `DurunubiCourseItem.required_time`이 매뉴얼·실응답 필드 `crsTotlRqrmHour`(분)를 읽도록 고쳤습니다(종전 `crsTotlRti`는 응답에 없어 늘 None — 2026-11-29 실호출 확인). `cycle`·`tour_info`·`traveler_info`·`brd_div`·`created_time`·`modified_time`을 더했습니다.
- `detail_images()`(`detailImage2`)가 TourAPI 4.0 v2에서 제거된 `subImageYN`을 보내 게이트웨이가
  HTTP 200 + `{"resultCode":"10","resultMsg":"INVALID_REQUEST_PARAMETER_ERROR(subImageYN)"}`로 모든
  호출을 거절하던 문제를 고쳤다. `sub_image_yn` 인자를 없애고 `imageYN`만 보낸다. 운영 스키마
  (`get_operation_schema`)도 v2 `detailImage2`에서는 `sub_image_yn`을 노출하지 않는다.
- v2 게이트웨이의 평면 오류 봉투(`response.header` 없이 최상위 `resultCode`/`resultMsg`)를
  `TourApiParseError`("did not contain response.header")로 뭉개지 않고 결과 코드 표대로
  `TourApiRequestError`/`TourApiAuthError`/`TourApiRateLimitError`/`TourApiServerError`로 분류한다.
  평면 `03`은 빈 페이지, 평면 성공 코드는 여전히 파싱 오류다. data.go.kr 공통 코드 `01`·`02`·`05`도
  (봉투·평면·XML 모두) 서버 오류로, `33`(UNSIGNED_CALL_ERROR)은 인증 오류로 분류한다. 정수로 온 결과 코드는
  두 자리 문자열로 정규화한다(`3` → `"03"`).

### 변경

- 공개 클라이언트를 비동기 전용으로 통합하고 별도 Async 접두사 클래스/aio/동기 토큰 버킷을 제거했습니다. 네트워크 메서드는 await, 반복은 async for, 종료는 async with/aclose를 사용합니다.
- 모든 실제 HTTP 송신(재시도·리디렉션 포함)에 공통 AsyncTokenBucket을 적용했습니다. 기본 5 TPS이며 Hub 전체가 같은 버킷과 세션을 공유합니다.
- 코드 캐시 실패·취소 시 잠금 누수, 독립 서비스 세션 종료 누락, 응답 숫자 파싱 및 인증값 마스킹 경계를 보강했습니다. CLI·디버그 UI·문서·테스트를 비동기 호출로 전환했습니다.


- asyncio 전환 재검증을 위한 2인 적대적 리뷰어 서브에이전트(동시성/자원관리 관점, 보안/데이터
  무결성 관점) 감사에서 발견·검증된 버그 수정: `AsyncKrTourApiClient._cached_code_page()`의
  코드 조회 stampede 방지용 `asyncio.Lock`이 캐시가 채워진 뒤에도 `_code_cache_locks` 딕셔너리에
  계속 남아, 서로 다른 파라미터 조합으로 코드 조회 API(`area_codes`/`category_codes`/
  `legal_dong_codes`/`classification_system_codes`)를 호출할 때마다 프로세스 수명 동안 무한정
  누적되던 메모리 누수 수정 — 캐시에 값을 채운 직후 해당 키의 lock을 제거하도록 변경. 두 리뷰어
  모두 다른 관점(레이트리미터 async-safety, pagination 절단 신호 대칭성, 자격증명 마스킹,
  result-code 처리)에서는 실제 버그를 찾지 못함(레이트리미터의 `threading.Lock`은 임계 구역에
  `await`가 없어 단일 이벤트 루프에서 실질적으로 원자적임을 확인; 이 저장소에는
  `PaginationLimitWarning` 개념 자체가 없어 sibling 저장소(kma)에서 발견된 절단-경고 누락 버그
  유형이 재현되지 않음을 확인).
- 4인 전문 리뷰어 서브에이전트의 적대적 코드 리뷰로 발견·검증된 버그 수정: 페이지네이션이 서버가
  echo하는 `pageNo`를 신뢰해 다음 페이지를 계산하다가(`client.py`/`hub.py` 6개 호출부) 값이
  틀리게 오면 같은 페이지를 반복 재요청하거나 조기 종료해 조용히 데이터가 유실되던 문제(로컬에서
  추적한 요청 페이지 번호를 우선하도록 수정), TourAPI 결과 코드 `21`(서비스키 일시 비활성화)이
  `TourApiAuthError`로 분류되지 않던 문제, 기본 base URL이 `http://`(평문)였던 문제를 `https://`로
  전환, CLI가 클라이언트 HTTP 세션을 닫지 않던 문제(`with` 컨텍스트 매니저로 전환) 등. GitHub
  Actions CI(`lint`/`typecheck`/`test`) 추가.
- `GoCampingItem.line_intro`가 실제 응답 필드 `intro`를 읽도록 수정했다(기존 `lineIntro`는 응답에 없어 항상 None이었다). 실 API 응답으로 검증.
- 디버그 UI에 typed 모델 등록 서비스용 'typed 모델로 파싱' 옵션을 추가했다(`.typed` 뷰 호출).

## 0.2.0 - 2026-05-31

- HTTP 재시도/지수 백오프(jitter)와 `Retry-After` 지원을 추가했다(동기·비동기). `max_retries`로 opt-in이며 기본값 0이라 기존 오류 동작은 유지된다.
- 클라이언트 측 요청 제한 `TokenBucketRateLimiter`/`RateLimiter`(`rate_limiter=`), 코드 조회 캐시(`code_cache=`), `httpx.Timeout` 세분화 타임아웃, `visitkorea.http` DEBUG 로깅을 추가했다.
- `detail_pet_tour()` typed method와 `PetTourInfo` model(`detailPetTour2`), `IntroInfo`의 콘텐츠타입 공통 intro 접근자를 추가했다.
- CLI에 `pet-detail`/`festival`/`stay`/`area-based`/`catalog` 명령을 추가했다.
- Hub 서비스 클라이언트의 `.typed` 뷰와 서비스별 typed model(`GoCampingItem`, `DurunubiCourseItem`, `DataLabVisitorItem`, `OdiiItem`, `MedicalTourItem`, `WellnessTourItem`)을 추가했다.
- 내부 HTTP layer를 `httpx`로 교체하고 asyncio application용 `AsyncKrTourApiClient`/`AsyncTourApiHubClient`를 추가했다.
- 설치, 인증, typed client 사용, Hub 사용, Pydantic model, coordinate normalization, exception, CLI, test 문서를 확장했다.
- 기본 사용 guide로 `docs/user-guide.md`를 추가했다.
- Pydantic v2 serialization, JSON schema, frozen model, `raw` 보존 설명을 담은 `docs/pydantic-models.md`를 추가했다.
- Local Markdown link와 public model 사용에 대한 문서 guardrail을 추가했다.
- Legacy coordinate dependency를 local `python-kraddr-base`와 `kraddr.base.PlaceCoordinate`로 교체했다.
- Distribution 이름을 `python-visitkorea-api`로 바꾸고 code를 `src/visitkorea`로 이동했으며 public import/CLI default를 `visitkorea`로 전환했다.

## 0.1.0

- 초기 `visitkorea` package scaffold.
- Korea Tourism Organization TourAPI `KorService2`용 `KrTourApiClient` 추가.
- List/search/detail/image/sync/code lookup method 추가.
- Typed response model과 exception hierarchy 추가.
- Request shape, response parsing, error mapping, validation, CLI output에 대한 offline test 추가.
- README, API note, testing guide, troubleshooting guide, repeated mistake guardrail 추가.
- `api.visitkorea.or.kr/#/useUtilExercises`의 27개 OpenAPI service를 위한 `TourApiHubClient`와 `SERVICE_DEFINITIONS` 추가.
- Official ZIP/DOCX review 재현을 위한 `docs/openapi-catalog.md`와 manual download script 추가.
- Hub service routing, operation alias, environment fallback, Pythonic parameter alias에 대한 offline test 추가.
- Local `.env.local`에서 읽는 live server test 추가.
- Real TourAPI response 기반 browser-compatible User-Agent와 `resultCode=0000` success handling 추가.
- 공개 `Language`, `AreaCode` enum, integration-facing type alias, `PlaceCoordinate`/`Wgs84Coordinate` coordinate export 추가.
- `location_based_list()`의 coordinate normalization 추가와 `map_x`/`map_y` compatibility 보존.
- 공개 response model을 frozen Pydantic v2 model로 migration하고 `model_dump()`와 JSON schema를 지원.
