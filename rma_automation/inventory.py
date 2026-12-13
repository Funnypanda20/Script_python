"""Учёт остатков склада замен. Начальный остаток — из products.csv, движения — в JSON-базе."""
from __future__ import annotations

from typing import Any, Dict

from .catalog import Catalog
from .errors import NotFoundError


class Inventory:
    def __init__(self, catalog: Catalog, state: Dict[str, Any]):
        self._catalog = catalog
        self._state = state  # ссылка на db["inventory"], изменяется на месте

    def _entry(self, product_id: str) -> Dict[str, int]:
        if self._catalog.product(product_id) is None:
            raise NotFoundError(f"Продукт {product_id} не найден")
        return self._state.setdefault(product_id, {"adjust": 0, "consumed": 0})

    def available(self, product_id: str) -> int:
        entry = self._entry(product_id)
        return self._catalog.product(product_id).stock_qty + entry["adjust"] - entry["consumed"]

    def reserve(self, product_id: str) -> bool:
        if self.available(product_id) <= 0:
            return False
        self._entry(product_id)["consumed"] += 1
        return True

    def release(self, product_id: str) -> None:
        entry = self._entry(product_id)
        entry["consumed"] = max(0, entry["consumed"] - 1)

    def restock(self, product_id: str, qty: int) -> int:
        if qty <= 0:
            raise ValueError("Количество должно быть положительным")
        self._entry(product_id)["adjust"] += qty
        return self.available(product_id)
