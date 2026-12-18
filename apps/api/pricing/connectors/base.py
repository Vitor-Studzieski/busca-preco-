from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol


class ConnectorError(Exception):
    code = "connector_error"
    http_status = None
    retryable = False


class ConnectorUnverified(ConnectorError):
    code = "connector_unverified"


class AccessLimited(ConnectorError):
    code = "access_limited"
    retryable = False

    def __init__(self, http_status: int, message: str):
        super().__init__(message)
        self.http_status = http_status


class FormatChanged(ConnectorError):
    code = "format_changed"


class IdentityMismatch(ConnectorError):
    code = "identity_mismatch"


class RequestTimeout(ConnectorError):
    code = "timeout"
    retryable = True


class NetworkUnavailable(ConnectorError):
    code = "network_unavailable"
    retryable = True


class NotFound(ConnectorError):
    code = "not_found"


class InvalidContext(ConnectorError):
    code = "invalid_context"


@dataclass(frozen=True)
class Candidate:
    external_id: str
    external_sku: str
    external_gtin: str
    name: str
    brand: str
    measure: str
    product_url: str
    observed_price: Decimal | None = None
    evidence: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class PriceQuote:
    external_id: str
    external_sku: str
    external_gtin: str
    name: str
    brand: str
    measure: str
    regular_price: Decimal
    promotional_price: Decimal | None
    club_price: Decimal | None
    sale_unit: str
    availability: str
    product_url: str
    quantity_offer: tuple[dict[str, object], ...] = ()
    evidence: dict[str, object] = field(default_factory=dict)


class Connector(Protocol):
    key: str
    allowed_hosts: frozenset[str]

    def search_candidates(self, retailer, term: str, limit: int = 20) -> list[Candidate]: ...

    def collect_by_key(self, retailer, mapping) -> PriceQuote: ...
