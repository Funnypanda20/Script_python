"""Простое JSON-хранилище состояния (RMA, счётчик, движения склада)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict


class JsonStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> Dict[str, Any]:
        if not self.path.exists():
            return {"counter": 0, "rmas": [], "inventory": {}}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def save(self, db: Dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(db, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)  # атомарная запись
