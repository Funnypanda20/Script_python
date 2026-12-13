"""Командная строка: python -m rma_automation <команда>."""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from .catalog import Catalog
from .config import load_rules
from .errors import RmaError, ValidationError
from .models import Inspection, RmaRequest
from .notifications import FileNotifier
from .service import RmaService
from .storage import JsonStore
from .utils import parse_dt

STATUS_RU = {
    "MANUAL_REVIEW": "Ручная проверка",
    "BACKORDER": "Ожидает поставки",
    "APPROVED": "Одобрен",
    "REPLACEMENT_SHIPPED": "Замена отгружена",
    "RETURN_RECEIVED": "Возврат получен",
    "CLOSED": "Закрыт",
    "REJECTED": "Отклонён",
    "CANCELLED": "Отменён",
}
TYPE_RU = {"ADVANCE": "Advance (замена заранее)", "STANDARD": "Standard (сначала возврат)"}


def _fmt_dt(value: Optional[str]) -> str:
    return value.replace("T", " ")[:16] if value else "—"


def build_service(args: argparse.Namespace) -> RmaService:
    data_dir = Path(args.data_dir)
    clock = (lambda: parse_dt(args.now)) if args.now else datetime.now
    return RmaService(
        catalog=Catalog.from_dir(data_dir),
        store=JsonStore(Path(args.db)),
        rules=load_rules(data_dir / "rules.json"),
        notifier=FileNotifier(Path(args.outbox)),
        clock=clock,
    )


def print_rma(rma: RmaRequest, brief: bool = False) -> None:
    print(f"{rma.rma_id}  [{STATUS_RU.get(rma.status, rma.status)}]")
    if brief:
        return
    print(f"  Устройство : {rma.product_name or '—'} (S/N {rma.serial}), клиент {rma.customer_id or '—'}")
    print(f"  Причина    : {rma.reason} — {rma.description}")
    if rma.rma_type:
        print(f"  Тип замены : {TYPE_RU[rma.rma_type]}{'  (DOA)' if rma.is_doa else ''}")
    if rma.warranty_basis:
        print(f"  Покрытие   : {rma.warranty_basis}, уровень {rma.service_level}, до {rma.warranty_expires or '—'}")
    for reason in rma.decision_reasons:
        print(f"  Основание  : {reason}")
    if rma.review_due:
        print(f"  Решить до  : {_fmt_dt(rma.review_due)}")
    if rma.ship_due:
        print(f"  Отгрузить до: {_fmt_dt(rma.ship_due)}")
    if rma.replacement_shipped_at:
        print(f"  Отгружено  : {_fmt_dt(rma.replacement_shipped_at)}, трекинг {rma.replacement_tracking}")
    if rma.return_received_at:
        print(f"  Возврат    : получен {_fmt_dt(rma.return_received_at)}")
    if rma.inspection_result:
        print(f"  Контроль   : {rma.inspection_result} {rma.inspection_notes or ''}")
    if rma.billing_required:
        print("  ! Требуется выставление счёта")
    for step in rma.next_steps:
        print(f"  → Далее    : {step}")


def _table(rmas: List[RmaRequest]) -> None:
    if not rmas:
        print("Нет записей")
        return
    print(f"{'RMA':<15} {'Статус':<18} {'Тип':<9} {'S/N':<15} Отгрузить до")
    for r in rmas:
        print(f"{r.rma_id:<15} {STATUS_RU.get(r.status, r.status):<18} {r.rma_type or '—':<9} {r.serial:<15} {_fmt_dt(r.ship_due)}")


# ----------------------------------------------------------------- commands
def cmd_check(svc: RmaService, args) -> int:
    w = svc.check_warranty(args.serial)
    if args.json:
        print(json.dumps({**w.__dict__, "base_warranty_expires": str(w.base_warranty_expires),
                          "expires": str(w.expires) if w.expires else None}, ensure_ascii=False, indent=2))
    else:
        print(f"S/N {w.serial} ({w.product_id}): {'ПОКРЫТО' if w.covered else 'НЕ ПОКРЫТО'}")
        print(f"  Основание: {w.basis}, уровень сервиса {w.service_level}, до {w.expires or '—'}")
        for r in w.reasons:
            print(f"  - {r}")
    return 0 if w.covered else 1


def cmd_create(svc: RmaService, args) -> int:
    rma = svc.create_rma(args.serial, args.reason, args.description, args.email, args.ship_to)
    print_rma(rma, args.brief)
    return 0


def cmd_batch(svc: RmaService, args) -> int:
    created: List[RmaRequest] = []
    invalid = 0
    with open(args.file, newline="", encoding="utf-8-sig") as fh:
        for line_no, row in enumerate(csv.DictReader(fh), start=2):
            try:
                created.append(svc.create_rma(row.get("serial", ""), row.get("reason", ""), row.get("description", ""),
                                              row.get("contact_email", ""), row.get("ship_to", "")))
            except ValidationError as exc:
                invalid += 1
                print(f"Строка {line_no}: заявка не принята — {'; '.join(exc.errors)}")
    print()
    _table(created)
    print(f"\nОбработано: {len(created)}, не принято из-за ошибок данных: {invalid}")
    return 2 if invalid else 0


def cmd_show(svc: RmaService, args) -> int:
    rma = svc.get(args.rma_id)
    if args.json:
        print(json.dumps(rma.to_dict(), ensure_ascii=False, indent=2))
    else:
        print_rma(rma, args.brief)
        if args.history:
            print("  История:")
            for h in rma.history:
                print(f"    {_fmt_dt(h['ts'])}  {h['event']}  {h['details']}")
    return 0


def cmd_list(svc: RmaService, args) -> int:
    _table(svc.list_rmas(args.status))
    return 0


def cmd_review(svc: RmaService, args) -> int:
    print_rma(svc.resolve_review(args.rma_id, approve=args.approve, comment=args.comment), args.brief)
    return 0


def cmd_ship(svc: RmaService, args) -> int:
    print_rma(svc.ship(args.rma_id, args.tracking), args.brief)
    return 0


def cmd_receive(svc: RmaService, args) -> int:
    print_rma(svc.receive(args.rma_id, args.tracking), args.brief)
    return 0


def cmd_inspect(svc: RmaService, args) -> int:
    print_rma(svc.inspect(args.rma_id, args.result, args.notes), args.brief)
    return 0


def cmd_close(svc: RmaService, args) -> int:
    print_rma(svc.close(args.rma_id), args.brief)
    return 0


def cmd_cancel(svc: RmaService, args) -> int:
    print_rma(svc.cancel(args.rma_id, args.reason), args.brief)
    return 0


def cmd_restock(svc: RmaService, args) -> int:
    res = svc.restock(args.product, args.qty)
    print(f"Поступление {args.qty} шт. {res['product_id']}. Backorder закрыт для: {', '.join(res['fulfilled']) or 'нет'}")
    print(f"Доступно на складе: {res['available_now']}")
    return 0


def cmd_stock(svc: RmaService, args) -> int:
    for pid, qty in svc.stock().items():
        print(f"{pid:<10} {qty}")
    return 0


def cmd_overdue(svc: RmaService, args) -> int:
    items = svc.process_overdue() if args.notify else svc.overdue_returns()
    if not items:
        print("Просроченных возвратов нет")
        return 0
    for i in items:
        print(f"{i['rma'].rma_id}  ждём возврат {i['days_waiting']} дн.  уровень: {i['level']}")
    if args.notify:
        print(f"Уведомлений создано: {len(items)}")
    return 0


def cmd_sla(svc: RmaService, args) -> int:
    breaches = svc.sla_breaches()
    if not breaches:
        print("Нарушений SLA нет")
        return 0
    for b in breaches:
        kind = "решение по проверке" if b["kind"] == "review" else "отгрузка замены"
        print(f"{b['rma'].rma_id}  просрочено: {kind} на {b['late_hours']} ч  ({STATUS_RU[b['rma'].status]})")
    return 1


def cmd_report(svc: RmaService, args) -> int:
    rep = svc.report()
    if args.json:
        slim = dict(rep)
        slim["sla_breaches"] = [{"rma_id": b["rma"].rma_id, "kind": b["kind"], "late_hours": b["late_hours"]} for b in rep["sla_breaches"]]
        slim["overdue_returns"] = [{"rma_id": o["rma"].rma_id, "days": o["days_waiting"], "level": o["level"]} for o in rep["overdue_returns"]]
        print(json.dumps(slim, ensure_ascii=False, indent=2))
        return 0
    print(f"Всего RMA: {rep['total']}")
    for status, n in sorted(rep["by_status"].items()):
        print(f"  {STATUS_RU.get(status, status):<20} {n}")
    print(f"Типы замены: {rep['by_type'] or '—'}")
    print(f"Авто-решений (без ручной проверки): {rep['auto_decision_rate']}%")
    print(f"Отклонено: {rep['rejected_rate']}%")
    print(f"Отгрузка в срок SLA: {rep['ship_sla_rate'] if rep['ship_sla_rate'] is not None else '—'}%")
    print(f"NFF (неисправность не найдена): {rep['nff_rate'] if rep['nff_rate'] is not None else '—'}%")
    print(f"Нарушения SLA сейчас: {len(rep['sla_breaches'])}; просроченные возвраты: {len(rep['overdue_returns'])}")
    return 0


# ------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="rma-tool", description="Автоматизация процесса RMA техподдержки вендора")
    p.add_argument("--data-dir", default="data", help="каталог со справочниками CSV и rules.json (по умолчанию: data)")
    p.add_argument("--db", default="var/rma_db.json", help="файл состояния (по умолчанию: var/rma_db.json)")
    p.add_argument("--outbox", default="var/outbox", help="каталог для писем клиентам (по умолчанию: var/outbox)")
    p.add_argument("--brief", action="store_true", help="выводить только заголовок карточки RMA")
    p.add_argument("--now", help="зафиксировать текущее время (ISO, напр. 2026-12-13T10:00) — для демо и тестов")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("check", help="проверить гарантию по серийному номеру")
    s.add_argument("--serial", required=True)
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("create", help="создать RMA и получить автоматическое решение")
    s.add_argument("--serial", required=True)
    s.add_argument("--reason", required=True)
    s.add_argument("--description", required=True)
    s.add_argument("--email", required=True, help="контактный e-mail клиента")
    s.add_argument("--ship-to", required=True, help="адрес доставки замены")
    s.set_defaults(func=cmd_create)

    s = sub.add_parser("batch", help="создать RMA пакетом из CSV")
    s.add_argument("file")
    s.set_defaults(func=cmd_batch)

    s = sub.add_parser("show", help="карточка RMA")
    s.add_argument("rma_id")
    s.add_argument("--history", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("list", help="список RMA")
    s.add_argument("--status", choices=sorted(STATUS_RU))
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("review", help="решение по RMA на ручной проверке")
    s.add_argument("rma_id")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--approve", action="store_true")
    g.add_argument("--reject", action="store_true")
    s.add_argument("--comment", required=True)
    s.set_defaults(func=cmd_review)

    s = sub.add_parser("ship", help="отгрузить замену")
    s.add_argument("rma_id")
    s.add_argument("--tracking", required=True)
    s.set_defaults(func=cmd_ship)

    s = sub.add_parser("receive", help="принять возврат неисправного устройства")
    s.add_argument("rma_id")
    s.add_argument("--tracking", default="")
    s.set_defaults(func=cmd_receive)

    s = sub.add_parser("inspect", help="результат входного контроля")
    s.add_argument("rma_id")
    s.add_argument("--result", required=True, choices=Inspection.ALL)
    s.add_argument("--notes", default="")
    s.set_defaults(func=cmd_inspect)

    s = sub.add_parser("close", help="закрыть RMA")
    s.add_argument("rma_id")
    s.set_defaults(func=cmd_close)

    s = sub.add_parser("cancel", help="отменить RMA (до начала движения устройств)")
    s.add_argument("rma_id")
    s.add_argument("--reason", required=True)
    s.set_defaults(func=cmd_cancel)

    s = sub.add_parser("restock", help="поступление на склад; закрывает backorder")
    s.add_argument("--product", required=True)
    s.add_argument("--qty", type=int, required=True)
    s.set_defaults(func=cmd_restock)

    s = sub.add_parser("stock", help="остатки склада замен")
    s.set_defaults(func=cmd_stock)

    s = sub.add_parser("overdue", help="просроченные возвраты (--notify — отправить напоминания)")
    s.add_argument("--notify", action="store_true")
    s.set_defaults(func=cmd_overdue)

    s = sub.add_parser("sla", help="нарушения SLA (код возврата 1, если есть)")
    s.set_defaults(func=cmd_sla)

    s = sub.add_parser("report", help="сводный отчёт и KPI")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_report)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(build_service(args), args)
    except ValidationError as exc:
        print("Ошибка данных:", file=sys.stderr)
        for e in exc.errors:
            print(f"  - {e}", file=sys.stderr)
        return 2
    except RmaError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
