"""Exception hierarchy for visitkorea."""

from __future__ import annotations

from typing import Literal

FailureKind = Literal["auth", "rate_limit", "server", "parse", "request", "no_data"]


class TourApiError(Exception):
    """Base exception for all visitkorea errors."""

    def __init__(
        self,
        message: str = "",
        *,
        result_code: str | None = None,
        status_code: int | None = None,
        endpoint: str | None = None,
        service_name: str | None = None,
        failure_kind: FailureKind | None = None,
    ) -> None:
        super().__init__(message)
        self.result_code = result_code
        self.status_code = status_code
        self.endpoint = endpoint
        self.service_name = service_name
        self.failure_kind = failure_kind

    @property
    def metadata(self) -> dict[str, str | int | None]:
        """Structured metadata safe for logs and user-facing error routing."""

        return {
            "result_code": self.result_code,
            "status_code": self.status_code,
            "endpoint": self.endpoint,
            "service_name": self.service_name,
            "failure_kind": self.failure_kind,
        }


class TourApiAuthError(TourApiError):
    """Authentication or service-key failure."""


class TourApiRateLimitError(TourApiError):
    """API quota or traffic limit failure."""


class TourApiRequestError(TourApiError):
    """Invalid request, unsupported parameter, or non-retryable 4xx failure."""


class TourApiNoDataError(TourApiError):
    """A detail endpoint returned no item where one item was expected."""


class TourApiServerError(TourApiError):
    """TourAPI server-side failure."""


class TourApiParseError(TourApiError):
    """Response shape or type conversion failure."""


class TourApiSchemaDriftError(TourApiParseError):
    """The source renamed or dropped a field: no row in the page has any known key for it.

    Raised when a page has at least one row and, for a field the typed model reads from the
    source, none of its known source keys (aliases) appears in **any** row. A key that is
    present with an empty value (``""``/null) is a normal missing value, and a key missing from
    only some rows is a sparse field — neither raises.

    Subclass of :class:`TourApiParseError` (``failure_kind="parse"``), so existing
    ``except TourApiParseError`` handlers still catch it. Re-requesting returns the same shape,
    so it is not a retry signal. Only key names are carried, never values.

    Attributes:
        missing_fields: ``{model field: (known source keys, ...)}`` absent from every row.
        unknown_keys: keys seen in the rows that no alias table knows (sorted, capped at
            :attr:`MAX_UNKNOWN_KEYS`).
        unverified_fields: fields in ``missing_fields`` never confirmed against a live sample
            (marked ``[미검증]`` in the message). If only these vanish, a warning is issued
            instead of this error.
        retryable: always ``False`` — a deterministic shape change, not a transient failure.
    """

    MAX_UNKNOWN_KEYS = 20
    retryable = False

    def __init__(
        self,
        message: str,
        *,
        missing_fields: dict[str, tuple[str, ...]],
        unknown_keys: tuple[str, ...] = (),
        unverified_fields: tuple[str, ...] = (),
        endpoint: str | None = None,
        service_name: str | None = None,
    ) -> None:
        super().__init__(
            message,
            result_code="SCHEMA_DRIFT",
            endpoint=endpoint,
            service_name=service_name,
            failure_kind="parse",
        )
        self.missing_fields = missing_fields
        self.unknown_keys = unknown_keys
        self.unverified_fields = unverified_fields


class TourApiSchemaDriftWarning(UserWarning):
    """Emitted instead of :class:`TourApiSchemaDriftError` when ``schema_drift="warn"``."""
