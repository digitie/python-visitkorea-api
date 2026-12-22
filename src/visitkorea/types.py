"""Public type aliases for application integrations."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime

from kraddr.base import PlaceCoordinate

from .enums import AreaCode, Arrange, ContentType, Language, MobileOS

ServiceKey = str
AreaCodeValue = str
SigunguCodeValue = str
CategoryCodeValue = str
LegalDongCodeValue = str
ClassificationCodeValue = str
ContentId = str
DateInput = str | date | datetime
YnInput = bool | str | None
CoordinateInput = PlaceCoordinate | tuple[float, float] | Mapping[str, object]
AreaCodeInput = AreaCode | str | None
ContentTypeInput = ContentType | str | None
ArrangeInput = Arrange | str | None
MobileOSInput = MobileOS | str
LanguageInput = Language | str
