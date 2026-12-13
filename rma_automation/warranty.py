"""Проверка гарантийного статуса устройства."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import List, Optional

from .catalog import Catalog
from .errors import NotFoundError
from .utils import add_months

SERVICE_LEVEL_RANK = {"BASIC": 0, "NBD": 1, "4H": 2}


@dataclass
class WarrantyResult:
    serial: str
    product_id: str
    covered: bool
    basis: str                       # base_warranty | service_contract | none
    service_level: str               # BASIC | NBD | 4H
    base_warranty_expires: date
    expires: Optional[date]          # до какой даты действует покрытие
    contract_id: Optional[str] = None
    reasons: List[str] = field(default_factory=list)


def check_warranty(catalog: Catalog, serial: str, today: date) -> WarrantyResult:
    """Определяет, покрывается ли устройство гарантией / контрактом на дату `today`."""
    device = catalog.device(serial)
    if device is None:
        raise NotFoundError(f"Серийный номер {serial} не найден в базе отгрузок")
    product = catalog.product(device.product_id)
    if product is None:
        raise NotFoundError(f"Продукт {device.product_id} не найден в каталоге")

    base_end = add_months(device.ship_date, product.base_warranty_months)
    base_ok = today <= base_end

    active = [c for c in catalog.contracts_for(serial) if c.start_date <= today <= c.end_date]
    best = max(active, key=lambda c: SERVICE_LEVEL_RANK.get(c.service_level, 0)) if active else None

    reasons: List[str] = []
    if base_ok:
        reasons.append(f"Базовая гарантия {product.base_warranty_months} мес. действует до {base_end}")
    else:
        reasons.append(f"Базовая гарантия истекла {base_end}")
    if best:
        reasons.append(f"Активный контракт {best.contract_id} ({best.service_level}) до {best.end_date}")
    elif catalog.contracts_for(serial):
        reasons.append("Сервисные контракты на устройство есть, но ни один не действует на текущую дату")

    ends = []
    if base_ok:
        ends.append(base_end)
    if best:
        ends.append(best.end_date)

    return WarrantyResult(
        serial=device.serial,
        product_id=device.product_id,
        covered=base_ok or best is not None,
        basis="service_contract" if best else ("base_warranty" if base_ok else "none"),
        service_level=best.service_level if best else "BASIC",
        base_warranty_expires=base_end,
        expires=max(ends) if ends else None,
        contract_id=best.contract_id if best else None,
        reasons=reasons,
    )
