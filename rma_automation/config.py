"""Бизнес-правила процесса. Значения по умолчанию можно переопределить в data/rules.json."""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_RULES: Dict[str, Any] = {
    # --- валидация заявки ---
    "serial_pattern": "^[A-Z0-9]{8,16}$",
    "min_description_length": 10,
    "allowed_reasons": [
        "hardware_failure",
        "dead_on_arrival",
        "power_failure",
        "performance_degradation",
        "physical_damage",
        "liquid_damage",
        "unauthorized_modification",
    ],
    # причины, которые не покрываются гарантией
    "excluded_reasons": ["physical_damage", "liquid_damage", "unauthorized_modification"],
    # --- правила решения ---
    "doa_days": 30,                 # окно Dead-on-Arrival от даты отгрузки
    "repeat_rma_limit": 2,          # столько прошлых RMA на серийник -> ручная проверка
    "repeat_window_days": 365,
    "advance_service_levels": ["NBD", "4H"],   # уровни с предварительной заменой
    # --- SLA ---
    "manual_review_sla_hours": {"4H": 2, "NBD": 8, "BASIC": 24},
    "ship_sla": {
        "4H": {"hours": 4},
        "NBD": {"business_days": 1},
        "BASIC": {"business_days": 5},
    },
    # --- возврат неисправного устройства ---
    "return_deadline_days": 30,
    "return_reminder_days": [14, 25],  # напоминание, финальное предупреждение
}


def load_rules(path: Optional[Path] = None) -> Dict[str, Any]:
    rules = deepcopy(DEFAULT_RULES)
    if path is not None and Path(path).exists():
        rules.update(json.loads(Path(path).read_text(encoding="utf-8")))
    return rules
