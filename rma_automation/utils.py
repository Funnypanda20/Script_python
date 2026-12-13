"""Вспомогательные функции для работы с датами."""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from typing import Dict


def add_months(d: date, months: int) -> date:
    """Прибавляет месяцы к дате, обрезая день до конца месяца (31 янв + 1 мес = 28/29 фев)."""
    year = d.year + (d.month - 1 + months) // 12
    month = (d.month - 1 + months) % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def add_business_days(dt: datetime, days: int) -> datetime:
    """Прибавляет рабочие дни (пн–пт), время суток сохраняется. Праздники не учитываются."""
    current = dt
    added = 0
    while added < days:
        current += timedelta(days=1)
        if current.weekday() < 5:
            added += 1
    return current


def compute_due(start: datetime, spec: Dict[str, int]) -> datetime:
    """Считает срок SLA по описанию вида {"hours": 4} или {"business_days": 1}."""
    if "hours" in spec:
        return start + timedelta(hours=spec["hours"])
    if "business_days" in spec:
        return add_business_days(start, spec["business_days"])
    raise ValueError(f"Неизвестный формат SLA: {spec!r}")


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def parse_dt(value: str) -> datetime:
    return datetime.fromisoformat(value)
