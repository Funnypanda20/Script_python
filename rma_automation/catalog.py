"""Справочники: продукты, отгруженные устройства, сервисные контракты (CSV)."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional


@dataclass(frozen=True)
class Product:
    product_id: str
    name: str
    category: str
    base_warranty_months: int
    end_of_support: Optional[date]
    stock_qty: int


@dataclass(frozen=True)
class Device:
    serial: str
    product_id: str
    ship_date: date
    customer_id: str
    customer_name: str


@dataclass(frozen=True)
class Contract:
    contract_id: str
    serial: str
    service_level: str
    start_date: date
    end_date: date


def _read_csv(path: Path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        yield from csv.DictReader(fh)


def _date(value: str) -> Optional[date]:
    value = (value or "").strip()
    return date.fromisoformat(value) if value else None


class Catalog:
    def __init__(self, products: List[Product], devices: List[Device], contracts: List[Contract]):
        self._products: Dict[str, Product] = {p.product_id: p for p in products}
        self._devices: Dict[str, Device] = {d.serial.upper(): d for d in devices}
        self._contracts: Dict[str, List[Contract]] = {}
        for c in contracts:
            self._contracts.setdefault(c.serial.upper(), []).append(c)

    @classmethod
    def from_dir(cls, data_dir: Path) -> "Catalog":
        data_dir = Path(data_dir)
        products = [
            Product(
                r["product_id"].strip(),
                r["name"].strip(),
                r["category"].strip(),
                int(r["base_warranty_months"]),
                _date(r.get("end_of_support", "")),
                int(r["stock_qty"]),
            )
            for r in _read_csv(data_dir / "products.csv")
        ]
        devices = [
            Device(
                r["serial"].strip().upper(),
                r["product_id"].strip(),
                date.fromisoformat(r["ship_date"]),
                r["customer_id"].strip(),
                r["customer_name"].strip(),
            )
            for r in _read_csv(data_dir / "devices.csv")
        ]
        contracts = [
            Contract(
                r["contract_id"].strip(),
                r["serial"].strip().upper(),
                r["service_level"].strip().upper(),
                date.fromisoformat(r["start_date"]),
                date.fromisoformat(r["end_date"]),
            )
            for r in _read_csv(data_dir / "contracts.csv")
        ]
        return cls(products, devices, contracts)

    def device(self, serial: str) -> Optional[Device]:
        return self._devices.get(serial.strip().upper())

    def product(self, product_id: str) -> Optional[Product]:
        return self._products.get(product_id)

    def contracts_for(self, serial: str) -> List[Contract]:
        return self._contracts.get(serial.strip().upper(), [])
