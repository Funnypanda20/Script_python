"""Ядро бизнес-процесса RMA: решения, переходы между статусами, SLA, склад, отчёты."""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional

from .catalog import Catalog
from .config import load_rules
from .errors import InvalidTransition, NotFoundError, ValidationError
from .inventory import Inventory
from .models import OPEN_STATUSES, Inspection, RmaRequest, RmaType, Status
from .notifications import NullNotifier
from .storage import JsonStore
from .utils import compute_due, iso, parse_dt
from .warranty import SERVICE_LEVEL_RANK, check_warranty

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RmaService:
    def __init__(
        self,
        catalog: Catalog,
        store: JsonStore,
        rules: Optional[Dict[str, Any]] = None,
        notifier: Any = None,
        clock: Optional[Callable[[], datetime]] = None,
    ):
        self.catalog = catalog
        self.store = store
        self.rules = rules or load_rules()
        self.notifier = notifier or NullNotifier()
        self.clock = clock or datetime.now

    # ------------------------------------------------------------------ helpers
    def _find(self, db: Dict[str, Any], rma_id: str) -> RmaRequest:
        rma_id = rma_id.strip().upper()
        for item in db["rmas"]:
            if item["rma_id"] == rma_id:
                return RmaRequest.from_dict(item)
        raise NotFoundError(f"RMA {rma_id} не найден")

    @staticmethod
    def _put(db: Dict[str, Any], rma: RmaRequest) -> None:
        for i, item in enumerate(db["rmas"]):
            if item["rma_id"] == rma.rma_id:
                db["rmas"][i] = rma.to_dict()
                return
        db["rmas"].append(rma.to_dict())

    def _inventory(self, db: Dict[str, Any]) -> Inventory:
        return Inventory(self.catalog, db.setdefault("inventory", {}))

    def _notify(self, event: str, rma: RmaRequest) -> None:
        self.notifier.send(event, rma)

    def _require(self, rma: RmaRequest, allowed: List[str], action: str) -> None:
        if rma.status not in allowed:
            raise InvalidTransition(
                f"{rma.rma_id}: действие «{action}» недопустимо в статусе {rma.status} "
                f"(допустимо: {', '.join(allowed)})"
            )

    # --------------------------------------------------------------- validation
    def _validate(self, serial: str, reason: str, description: str, email: str, ship_to: str) -> List[str]:
        errors: List[str] = []
        serial = (serial or "").strip().upper()
        if not serial:
            errors.append("Не указан серийный номер")
        elif not re.match(self.rules["serial_pattern"], serial):
            errors.append(f"Серийный номер «{serial}» не соответствует формату {self.rules['serial_pattern']}")
        if reason not in self.rules["allowed_reasons"]:
            errors.append(f"Неизвестная причина «{reason}». Допустимо: {', '.join(self.rules['allowed_reasons'])}")
        if len((description or "").strip()) < self.rules["min_description_length"]:
            errors.append(
                f"Описание неисправности слишком короткое (минимум {self.rules['min_description_length']} символов): "
                "укажите симптомы и выполненную диагностику"
            )
        if not EMAIL_RE.match((email or "").strip()):
            errors.append("Некорректный e-mail контактного лица")
        if not (ship_to or "").strip():
            errors.append("Не указан адрес доставки замены")
        return errors

    # ---------------------------------------------------------- decision engine
    def check_warranty(self, serial: str):
        return check_warranty(self.catalog, serial, self.clock().date())

    def create_rma(self, serial: str, reason: str, description: str, contact_email: str, ship_to: str) -> RmaRequest:
        """Шаги 1–5 процесса: регистрация, валидация, проверка гарантии, решение, резервирование."""
        now = self.clock()
        errors = self._validate(serial, reason, description, contact_email, ship_to)
        if errors:
            raise ValidationError(errors)

        db = self.store.load()
        db["counter"] += 1
        rma = RmaRequest(
            rma_id=f"RMA-{now.year}-{db['counter']:05d}",
            created_at=iso(now),
            serial=serial.strip().upper(),
            reason=reason,
            description=description.strip(),
            contact_email=contact_email.strip(),
            ship_to=ship_to.strip(),
        )
        rma.log(now, "created", f"Причина: {reason}")
        self._decide(db, rma, now)
        self._put(db, rma)
        self.store.save(db)
        return rma

    def _reject(self, rma: RmaRequest, now: datetime, reasons: List[str], next_steps: List[str]) -> None:
        rma.status = Status.REJECTED
        rma.decision_reasons = reasons
        rma.next_steps = next_steps
        rma.closed_at = iso(now)
        rma.log(now, "rejected", "; ".join(reasons))
        self._notify("rma_rejected", rma)

    def _decide(self, db: Dict[str, Any], rma: RmaRequest, now: datetime) -> None:
        today = now.date()
        rules = self.rules

        device = self.catalog.device(rma.serial)
        if device is None:
            self._reject(
                rma, now,
                ["Серийный номер не найден в базе отгрузок"],
                ["Проверить серийный номер на шильдике устройства",
                 "Если номер верный — возможна серая поставка: передать в отдел комплаенса"],
            )
            return
        product = self.catalog.product(device.product_id)
        rma.product_id, rma.product_name, rma.customer_id = product.product_id, product.name, device.customer_id

        # дубликаты
        for item in db["rmas"]:
            if item["serial"] == rma.serial and item["status"] in OPEN_STATUSES:
                self._reject(
                    rma, now,
                    [f"По устройству уже есть открытый RMA {item['rma_id']}"],
                    [f"Продолжить работу в {item['rma_id']}"],
                )
                return

        warranty = check_warranty(self.catalog, rma.serial, today)
        rma.service_level = warranty.service_level
        rma.warranty_basis = warranty.basis
        rma.warranty_expires = str(warranty.expires) if warranty.expires else None

        if rma.reason in rules["excluded_reasons"]:
            self._reject(
                rma, now,
                [f"Причина «{rma.reason}» не покрывается гарантией"],
                ["Предложить платный ремонт (передать запрос в отдел продаж)"],
            )
            return

        if not warranty.covered:
            steps = ["Предложить платный ремонт или замену по прайсу"]
            if not (product.end_of_support and product.end_of_support < today):
                steps.append("Предложить продление сервисного контракта")
            self._reject(rma, now, warranty.reasons, steps)
            return

        notes = list(warranty.reasons)
        rma.is_doa = rma.reason == "dead_on_arrival" and (today - device.ship_date).days <= rules["doa_days"]
        if rma.is_doa:
            notes.append(f"Dead-on-Arrival: устройство отгружено менее {rules['doa_days']} дней назад — приоритетная замена")
        elif rma.reason == "dead_on_arrival":
            notes.append("Причина DOA заявлена, но окно DOA истекло — обработка как обычная неисправность")

        # условия, требующие решения человека
        review: List[str] = []
        if product.end_of_support and product.end_of_support < today:
            review.append(f"Продукт снят с поддержки ({product.end_of_support}): проверить наличие запчастей / предложить преемника")
        window_start = today - timedelta(days=rules["repeat_window_days"])
        previous = [
            i for i in db["rmas"]
            if i["serial"] == rma.serial
            and i["status"] not in (Status.REJECTED, Status.CANCELLED)
            and datetime.fromisoformat(i["created_at"]).date() >= window_start
        ]
        if len(previous) >= rules["repeat_rma_limit"]:
            review.append(
                f"Повторные отказы: {len(previous)} RMA по устройству за {rules['repeat_window_days']} дн. — "
                "возможна системная проблема, нужен анализ отдела качества"
            )

        if review:
            sla_hours = rules["manual_review_sla_hours"][warranty.service_level]
            rma.status = Status.MANUAL_REVIEW
            rma.went_manual = True
            rma.decision_reasons = notes + review
            rma.review_due = iso(now + timedelta(hours=sla_hours))
            rma.next_steps = ["Инженер/руководитель ТП принимает решение: команда `review --approve|--reject`"]
            rma.log(now, "manual_review", "; ".join(review))
            self._notify("rma_manual_review", rma)
            return

        self._approve(db, rma, now, notes)

    def _approve(self, db: Dict[str, Any], rma: RmaRequest, now: datetime, notes: List[str]) -> None:
        """Определяет тип замены, резервирует склад, ставит SLA."""
        sla_level = rma.service_level or "BASIC"
        if rma.is_doa and SERVICE_LEVEL_RANK[sla_level] < SERVICE_LEVEL_RANK["NBD"]:
            sla_level = "NBD"  # DOA обслуживаем минимум по NBD
        rma.sla_level = sla_level
        advance = rma.is_doa or (rma.service_level in self.rules["advance_service_levels"])
        rma.rma_type = RmaType.ADVANCE if advance else RmaType.STANDARD
        rma.approved_at = iso(now)
        rma.decision_reasons = list(dict.fromkeys(rma.decision_reasons + notes))
        if advance:
            rma.ship_due = iso(compute_due(now, self.rules["ship_sla"][sla_level]))

        if self._inventory(db).reserve(rma.product_id):
            rma.stock_reserved = True
            self._set_approved(rma, now)
        else:
            rma.status = Status.BACKORDER
            rma.next_steps = ["Нет замены на складе: запросить срочную поставку у логистики"]
            if advance:
                rma.next_steps.append("Advance-замена просрочит SLA — эскалировать руководителю ТП")
            rma.log(now, "backorder", f"Нет остатка {rma.product_id}")
            self._notify("rma_backorder", rma)

    def _set_approved(self, rma: RmaRequest, now: datetime) -> None:
        rma.status = Status.APPROVED
        if rma.rma_type == RmaType.ADVANCE:
            rma.next_steps = ["Склад: отгрузить замену и ввести трекинг (`ship`)"]
        else:
            rma.return_clock_start = iso(now)
            rma.next_steps = ["Клиент отправляет неисправное устройство; после получения (`receive`) отгружаем замену"]
        rma.log(now, "approved", f"Тип: {rma.rma_type}, SLA-уровень: {rma.sla_level}")
        self._notify("rma_approved", rma)

    # ----------------------------------------------------------- manual review
    def resolve_review(self, rma_id: str, approve: bool, comment: str) -> RmaRequest:
        now = self.clock()
        db = self.store.load()
        rma = self._find(db, rma_id)
        self._require(rma, [Status.MANUAL_REVIEW], "решение по проверке")
        rma.log(now, "review_resolved", f"{'одобрено' if approve else 'отклонено'}: {comment}")
        if approve:
            self._approve(db, rma, now, [f"Одобрено вручную: {comment}"])
        else:
            self._reject(rma, now, rma.decision_reasons + [f"Отклонено вручную: {comment}"],
                         ["Предложить платный ремонт или альтернативу"])
        self._put(db, rma)
        self.store.save(db)
        return rma

    # --------------------------------------------------------------- logistics
    def ship(self, rma_id: str, tracking: str) -> RmaRequest:
        """Отгрузка замены."""
        now = self.clock()
        if not tracking.strip():
            raise ValidationError(["Не указан номер отслеживания"])
        db = self.store.load()
        rma = self._find(db, rma_id)
        if rma.rma_type == RmaType.STANDARD:
            if rma.status == Status.APPROVED:
                raise InvalidTransition(f"{rma.rma_id}: стандартный RMA — сначала нужно получить возврат (`receive`)")
            self._require(rma, [Status.RETURN_RECEIVED], "отгрузка замены")
        else:
            self._require(rma, [Status.APPROVED], "отгрузка замены")
        if rma.replacement_shipped_at:
            raise InvalidTransition(f"{rma.rma_id}: замена уже отгружена")

        rma.replacement_shipped_at = iso(now)
        rma.replacement_tracking = tracking.strip()
        if rma.ship_due:
            rma.ship_sla_met = now <= parse_dt(rma.ship_due)
        rma.status = Status.REPLACEMENT_SHIPPED
        if rma.rma_type == RmaType.ADVANCE:
            rma.return_clock_start = iso(now)
            rma.next_steps = ["Ожидаем возврат неисправного устройства"]
        else:
            rma.next_steps = ["Провести входной контроль (`inspect`) и закрыть RMA"]
        rma.log(now, "replacement_shipped", f"Трекинг: {tracking}; SLA {'выполнен' if rma.ship_sla_met in (True, None) else 'НАРУШЕН'}")
        self._notify("replacement_shipped", rma)
        self._put(db, rma)
        self.store.save(db)
        return rma

    def receive(self, rma_id: str, tracking: str = "") -> RmaRequest:
        """Получение возвращённого устройства на склад."""
        now = self.clock()
        db = self.store.load()
        rma = self._find(db, rma_id)
        if rma.rma_type == RmaType.STANDARD:
            self._require(rma, [Status.APPROVED], "приём возврата")
        else:
            self._require(rma, [Status.REPLACEMENT_SHIPPED], "приём возврата")

        rma.return_received_at = iso(now)
        rma.return_tracking = tracking.strip() or None
        rma.status = Status.RETURN_RECEIVED
        if rma.rma_type == RmaType.STANDARD:
            rma.ship_due = iso(compute_due(now, self.rules["ship_sla"][rma.sla_level]))
            rma.next_steps = ["Отгрузить замену (`ship`) и провести входной контроль (`inspect`)"]
        else:
            rma.next_steps = ["Провести входной контроль (`inspect`)"]
        rma.log(now, "return_received", rma.return_tracking or "")
        self._notify("return_received", rma)
        self._put(db, rma)
        self.store.save(db)
        return rma

    def inspect(self, rma_id: str, result: str, notes: str = "") -> RmaRequest:
        """Входной контроль / анализ отказа."""
        now = self.clock()
        if result not in Inspection.ALL:
            raise ValidationError([f"Результат контроля должен быть одним из: {', '.join(Inspection.ALL)}"])
        db = self.store.load()
        rma = self._find(db, rma_id)
        self._require(rma, [Status.RETURN_RECEIVED, Status.REPLACEMENT_SHIPPED], "входной контроль")
        if not rma.return_received_at:
            raise InvalidTransition(f"{rma.rma_id}: устройство ещё не получено")

        rma.inspection_result = result
        rma.inspection_notes = notes.strip() or None
        if result == Inspection.CUSTOMER_DAMAGE:
            rma.billing_required = True
            rma.next_steps = ["Передать в отдел продаж для выставления счёта за замену"]
        elif result == Inspection.NFF:
            rma.next_steps = ["NFF: передать разбор диагностики на обучение L1/L2"]
        else:
            rma.next_steps = ["Передать статистику отказа в отдел качества"]
        rma.log(now, "inspected", f"{result}: {notes}")
        self._put(db, rma)
        self.store.save(db)
        return rma

    def close(self, rma_id: str) -> RmaRequest:
        now = self.clock()
        db = self.store.load()
        rma = self._find(db, rma_id)
        self._require(rma, [Status.REPLACEMENT_SHIPPED, Status.RETURN_RECEIVED], "закрытие")
        missing = []
        if not rma.replacement_shipped_at:
            missing.append("замена не отгружена")
        if not rma.return_received_at:
            missing.append("возврат не получен")
        if not rma.inspection_result:
            missing.append("нет результата входного контроля")
        if missing:
            raise InvalidTransition(f"{rma.rma_id}: закрытие невозможно — {', '.join(missing)}")

        rma.status = Status.CLOSED
        rma.closed_at = iso(now)
        rma.next_steps = []
        rma.log(now, "closed", "")
        self._notify("rma_closed", rma)
        self._put(db, rma)
        self.store.save(db)
        return rma

    def cancel(self, rma_id: str, reason: str) -> RmaRequest:
        now = self.clock()
        db = self.store.load()
        rma = self._find(db, rma_id)
        self._require(rma, [Status.MANUAL_REVIEW, Status.BACKORDER, Status.APPROVED], "отмена")
        if rma.replacement_shipped_at or rma.return_received_at:
            raise InvalidTransition(f"{rma.rma_id}: отмена невозможна — движение устройств уже началось")
        if rma.stock_reserved:
            self._inventory(db).release(rma.product_id)
            rma.stock_reserved = False
        rma.status = Status.CANCELLED
        rma.closed_at = iso(now)
        rma.next_steps = []
        rma.log(now, "cancelled", reason)
        self._notify("rma_cancelled", rma)
        self._put(db, rma)
        self.store.save(db)
        return rma

    # ---------------------------------------------------------------- inventory
    def restock(self, product_id: str, qty: int) -> Dict[str, Any]:
        """Поступление на склад + автоматическая обработка backorder (сначала Advance, по срокам SLA)."""
        now = self.clock()
        db = self.store.load()
        inv = self._inventory(db)
        available = inv.restock(product_id, qty)

        waiting = [
            RmaRequest.from_dict(i) for i in db["rmas"]
            if i["status"] == Status.BACKORDER and i["product_id"] == product_id
        ]
        waiting.sort(key=lambda r: (0 if r.rma_type == RmaType.ADVANCE else 1, r.ship_due or "9999", r.created_at))
        fulfilled: List[str] = []
        for rma in waiting:
            if not inv.reserve(product_id):
                break
            rma.stock_reserved = True
            self._set_approved(rma, now)
            self._put(db, rma)
            fulfilled.append(rma.rma_id)
        self.store.save(db)
        return {"product_id": product_id, "available_before_backorders": available, "fulfilled": fulfilled,
                "available_now": inv.available(product_id)}

    def stock(self) -> Dict[str, int]:
        db = self.store.load()
        inv = self._inventory(db)
        return {pid: inv.available(pid) for pid in sorted(self.catalog._products)}

    # ------------------------------------------------------------- monitoring
    def get(self, rma_id: str) -> RmaRequest:
        return self._find(self.store.load(), rma_id)

    def list_rmas(self, status: Optional[str] = None) -> List[RmaRequest]:
        items = [RmaRequest.from_dict(i) for i in self.store.load()["rmas"]]
        return [r for r in items if status is None or r.status == status]

    def sla_breaches(self) -> List[Dict[str, Any]]:
        now = self.clock()
        result = []
        for rma in self.list_rmas():
            if rma.status == Status.MANUAL_REVIEW and rma.review_due and parse_dt(rma.review_due) < now:
                late = now - parse_dt(rma.review_due)
                result.append({"rma": rma, "kind": "review", "late_hours": round(late.total_seconds() / 3600, 1)})
            elif (
                rma.status in (Status.APPROVED, Status.BACKORDER, Status.RETURN_RECEIVED)
                and rma.ship_due and not rma.replacement_shipped_at and parse_dt(rma.ship_due) < now
            ):
                late = now - parse_dt(rma.ship_due)
                result.append({"rma": rma, "kind": "shipping", "late_hours": round(late.total_seconds() / 3600, 1)})
        return result

    def _notice_level(self, days: int, rma_type: Optional[str]) -> Optional[str]:
        reminder, final = self.rules["return_reminder_days"]
        if days >= self.rules["return_deadline_days"]:
            # Advance: замена уже у клиента -> счёт; Standard: замену не отправляли -> аннулируем RMA
            return "BILLING" if rma_type == RmaType.ADVANCE else "EXPIRED"
        if days >= final:
            return "FINAL_NOTICE"
        if days >= reminder:
            return "REMINDER"
        return None

    def overdue_returns(self) -> List[Dict[str, Any]]:
        now = self.clock()
        result = []
        for rma in self.list_rmas():
            if rma.status in OPEN_STATUSES and rma.return_clock_start and not rma.return_received_at:
                days = (now - parse_dt(rma.return_clock_start)).days
                level = self._notice_level(days, rma.rma_type)
                if level:
                    result.append({"rma": rma, "days_waiting": days, "level": level})
        return result

    def process_overdue(self) -> List[Dict[str, Any]]:
        """Рассылает напоминания о возврате (один раз на каждый уровень); по истечении срока — счёт (Advance) или аннулирование (Standard)."""
        events = {
            "REMINDER": "return_reminder",
            "FINAL_NOTICE": "return_final_notice",
            "BILLING": "return_billing",
            "EXPIRED": "return_expired",
        }
        now = self.clock()
        db = self.store.load()
        sent = []
        for item in self.overdue_returns():
            rma = self._find(db, item["rma"].rma_id)
            if rma.last_notice_level == item["level"]:
                continue
            rma.last_notice_level = item["level"]
            if item["level"] == "EXPIRED":
                if rma.stock_reserved:
                    self._inventory(db).release(rma.product_id)
                    rma.stock_reserved = False
                rma.status = Status.CANCELLED
                rma.closed_at = iso(now)
                rma.next_steps = []
            elif item["level"] == "BILLING":
                rma.billing_required = True
                rma.next_steps = ["Срок возврата истёк: передать в отдел продаж для выставления счёта"]
            rma.log(now, "return_notice", item["level"])
            self._notify(events[item["level"]], rma)
            self._put(db, rma)
            sent.append(item)
        self.store.save(db)
        return sent

    def report(self) -> Dict[str, Any]:
        rmas = self.list_rmas()
        total = len(rmas)
        inspected = [r for r in rmas if r.inspection_result]
        with_sla = [r for r in rmas if r.ship_sla_met is not None]
        return {
            "total": total,
            "by_status": dict(Counter(r.status for r in rmas)),
            "by_type": dict(Counter(r.rma_type for r in rmas if r.rma_type)),
            "auto_decision_rate": round(100 * sum(1 for r in rmas if not r.went_manual) / total, 1) if total else None,
            "rejected_rate": round(100 * sum(1 for r in rmas if r.status == Status.REJECTED) / total, 1) if total else None,
            "ship_sla_rate": round(100 * sum(1 for r in with_sla if r.ship_sla_met) / len(with_sla), 1) if with_sla else None,
            "nff_rate": round(100 * sum(1 for r in inspected if r.inspection_result == Inspection.NFF) / len(inspected), 1) if inspected else None,
            "sla_breaches": self.sla_breaches(),
            "overdue_returns": self.overdue_returns(),
        }
