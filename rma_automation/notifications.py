"""Уведомления клиенту. По умолчанию письма складываются в папку outbox/ как .txt-файлы."""
from __future__ import annotations

from pathlib import Path
from typing import List, Tuple

from .models import RmaRequest, RmaType

SIGNATURE = "\n\nС уважением,\nТехническая поддержка"


def _lines(items: List[str]) -> str:
    return "\n".join(f"  - {i}" for i in items)


def render(event: str, rma: RmaRequest) -> Tuple[str, str]:
    """Возвращает (тема, текст письма) для события."""
    head = f"Здравствуйте!\n\nПо запросу {rma.rma_id} ({rma.product_name or 'устройство'}, S/N {rma.serial}):\n"
    subject = f"[{rma.rma_id}] "

    if event == "rma_approved":
        subject += "RMA одобрен"
        if rma.rma_type == RmaType.ADVANCE:
            body = (
                "замена одобрена по схеме Advance Replacement: мы отправим новое устройство заранее, "
                f"а неисправное нужно вернуть в течение срока, указанного в инструкции.\nПлановая отправка до: {rma.ship_due}"
            )
        else:
            body = (
                "замена одобрена по стандартной схеме: пожалуйста, отправьте неисправное устройство "
                "на наш склад, после получения мы отправим замену."
            )
    elif event == "rma_backorder":
        subject += "RMA одобрен, замена в ожидании поступления"
        body = "замена одобрена, но на складе нет подходящего устройства. Мы уведомим вас сразу после поступления."
    elif event == "rma_manual_review":
        subject += "Запрос передан на проверку"
        body = f"запрос передан на дополнительную проверку. Ответ будет до: {rma.review_due}\nПричины:\n{_lines(rma.decision_reasons)}"
    elif event == "rma_rejected":
        subject += "RMA отклонён"
        body = f"в замене отказано.\nПричины:\n{_lines(rma.decision_reasons)}\nВозможные варианты:\n{_lines(rma.next_steps)}"
    elif event == "replacement_shipped":
        subject += "Замена отправлена"
        body = f"замена отправлена. Номер отслеживания: {rma.replacement_tracking}."
        if rma.rma_type == RmaType.ADVANCE:
            body += "\nНеисправное устройство необходимо вернуть, указав номер RMA на упаковке."
    elif event == "return_received":
        subject += "Возврат получен"
        body = "мы получили возвращённое устройство и передали его на входной контроль."
    elif event == "return_reminder":
        subject += "Напоминание о возврате устройства"
        body = "мы пока не получили неисправное устройство. Пожалуйста, отправьте его, указав номер RMA на упаковке."
    elif event == "return_final_notice":
        subject += "Последнее предупреждение: возврат устройства"
        body = (
            "срок возврата истекает. Если устройство не будет получено в срок, "
            "стоимость отправленной замены будет выставлена к оплате."
        )
    elif event == "return_billing":
        subject += "Выставлен счёт за невозвращённое устройство"
        body = "срок возврата истёк, устройство не получено. Передаём данные в отдел продаж для выставления счёта."
    elif event == "return_expired":
        subject += "RMA аннулирован: устройство не отправлено"
        body = "срок отправки неисправного устройства истёк, RMA аннулирован, резерв замены снят. Для нового обращения свяжитесь с поддержкой."
    elif event == "rma_closed":
        subject += "RMA закрыт"
        body = "обращение закрыто."
        if rma.billing_required:
            body += "\nПри входном контроле выявлено повреждение, не покрываемое гарантией: с вами свяжется отдел продаж."
    elif event == "rma_cancelled":
        subject += "RMA отменён"
        body = "запрос отменён."
    else:
        subject += event
        body = ""
    return subject, head + body + SIGNATURE


class NullNotifier:
    """Не отправляет, но запоминает события — удобно для тестов."""

    def __init__(self) -> None:
        self.sent: List[Tuple[str, str]] = []

    def send(self, event: str, rma: RmaRequest) -> None:
        self.sent.append((event, rma.rma_id))


class FileNotifier:
    """Складывает письма в outbox/<RMA>_<событие>.txt (замените на SMTP при внедрении)."""

    def __init__(self, outbox: Path) -> None:
        self.outbox = Path(outbox)

    def send(self, event: str, rma: RmaRequest) -> None:
        subject, body = render(event, rma)
        self.outbox.mkdir(parents=True, exist_ok=True)
        path = self.outbox / f"{rma.rma_id}_{event}.txt"
        path.write_text(f"To: {rma.contact_email}\nSubject: {subject}\n\n{body}\n", encoding="utf-8")
