"""Модели данных RMA."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from typing import Any, Dict, List, Optional


class Status:
    NEW = "NEW"
    MANUAL_REVIEW = "MANUAL_REVIEW"
    BACKORDER = "BACKORDER"
    APPROVED = "APPROVED"
    REPLACEMENT_SHIPPED = "REPLACEMENT_SHIPPED"
    RETURN_RECEIVED = "RETURN_RECEIVED"
    CLOSED = "CLOSED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


OPEN_STATUSES = frozenset(
    {
        Status.MANUAL_REVIEW,
        Status.BACKORDER,
        Status.APPROVED,
        Status.REPLACEMENT_SHIPPED,
        Status.RETURN_RECEIVED,
    }
)


class RmaType:
    ADVANCE = "ADVANCE"    # сначала отправляем замену, потом клиент возвращает старое
    STANDARD = "STANDARD"  # клиент возвращает старое, затем отправляем замену


class Inspection:
    CONFIRMED = "confirmed"                # неисправность подтверждена
    NFF = "nff"                            # No Fault Found — неисправность не найдена
    CUSTOMER_DAMAGE = "customer_damage"    # повреждение по вине клиента (не гарантия)

    ALL = (CONFIRMED, NFF, CUSTOMER_DAMAGE)


@dataclass
class RmaRequest:
    rma_id: str
    created_at: str
    serial: str
    reason: str
    description: str
    contact_email: str
    ship_to: str
    status: str = Status.NEW

    product_id: Optional[str] = None
    product_name: Optional[str] = None
    customer_id: Optional[str] = None

    service_level: Optional[str] = None      # уровень по контракту (BASIC/NBD/4H)
    sla_level: Optional[str] = None          # уровень, по которому считается SLA
    warranty_basis: Optional[str] = None     # base_warranty | service_contract | none
    warranty_expires: Optional[str] = None
    is_doa: bool = False
    rma_type: Optional[str] = None
    went_manual: bool = False

    decision_reasons: List[str] = field(default_factory=list)
    next_steps: List[str] = field(default_factory=list)

    stock_reserved: bool = False
    approved_at: Optional[str] = None
    review_due: Optional[str] = None
    ship_due: Optional[str] = None
    return_clock_start: Optional[str] = None
    replacement_shipped_at: Optional[str] = None
    replacement_tracking: Optional[str] = None
    ship_sla_met: Optional[bool] = None
    return_received_at: Optional[str] = None
    return_tracking: Optional[str] = None
    inspection_result: Optional[str] = None
    inspection_notes: Optional[str] = None
    billing_required: bool = False
    last_notice_level: Optional[str] = None
    closed_at: Optional[str] = None

    history: List[Dict[str, str]] = field(default_factory=list)

    def log(self, ts: datetime, event: str, details: str = "") -> None:
        self.history.append({"ts": ts.isoformat(timespec="seconds"), "event": event, "details": details})

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RmaRequest":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names})
