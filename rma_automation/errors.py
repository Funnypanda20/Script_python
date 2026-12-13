"""Исключения бизнес-логики."""
from __future__ import annotations

from typing import List


class RmaError(Exception):
    """Базовая ошибка процесса RMA."""


class ValidationError(RmaError):
    """Входные данные заявки некорректны — RMA не создаётся."""

    def __init__(self, errors: List[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


class NotFoundError(RmaError):
    """RMA / серийный номер / продукт не найден."""


class InvalidTransition(RmaError):
    """Действие недопустимо в текущем статусе RMA."""
