# О бизнес процессе и скрипте

Автоматизация бизнес-процесса **RMA** (гарантийная замена оборудования) для инженера технической поддержки вендора.

Скрипт принимает заявки, проверяет гарантию и сервисные контракты, принимает решение по понятным правилам, резервирует замену на складе, контролирует SLA и сроки возврата неисправных устройств, рассылает письма клиентам и считает KPI. Без внешних зависимостей: только стандартная библиотека Python.

📄 Описание процесса, схемы, SLA, RACI и KPI: **[docs/business_process.md](docs/business_process.md)**

## Быстрый старт

Нужен Python 3.10+.

```bash
git clone https://github.com/<your-user>/rma-automation.git
cd rma-automation
./examples/demo.sh          # полный сценарий на тестовых данных
python3 -m pytest           # тесты (pip install pytest)
```

Либо установить как команду:

```bash
pip install -e ".[dev]"
rma-tool --help
```

## Пример работы

```console
$ python3 -m rma_automation --now 2026-12-14T10:00 check --serial SW48A0001235
S/N SW48A0001235 (P-SW48): ПОКРЫТО
  Основание: service_contract, уровень сервиса NBD, до 2027-01-14
  - Базовая гарантия истекла 2025-01-15
  - Активный контракт K-1001 (NBD) до 2027-01-14

$ python3 -m rma_automation --now 2026-12-14T10:00 batch data/sample_requests.csv
RMA             Статус             Тип       S/N             Отгрузить до
RMA-2026-00001  Одобрен            STANDARD  SW48A0001234    —
RMA-2026-00002  Одобрен            ADVANCE   SW48A0001235    2026-12-15 10:00
RMA-2026-00003  Отклонён           —         SW48A0001236    —
RMA-2026-00004  Ручная проверка    —         RT10B0002001    —
RMA-2026-00005  Одобрен            STANDARD  SRV2U0003001    —
RMA-2026-00006  Ожидает поставки   ADVANCE   SRV2U0003002    2026-12-14 14:00
...
```

## Команды

| Команда | Что делает |
|---|---|
| `check --serial S/N` | Проверка гарантии (код возврата 1, если не покрыто) |
| `create --serial … --reason … --description … --email … --ship-to …` | Создать RMA и получить автоматическое решение |
| `batch файл.csv` | Пакетное создание RMA из CSV |
| `show RMA-ID [--history] [--json]` | Карточка RMA |
| `list [--status …]` | Список RMA |
| `review RMA-ID --approve\|--reject --comment …` | Решение по RMA на ручной проверке |
| `ship RMA-ID --tracking …` | Отгрузка замены |
| `receive RMA-ID [--tracking …]` | Приём возврата |
| `inspect RMA-ID --result confirmed\|nff\|customer_damage` | Входной контроль |
| `close RMA-ID` | Закрытие RMA |
| `cancel RMA-ID --reason …` | Отмена до начала движения устройств |
| `restock --product ID --qty N` | Поступление на склад и автоматическое закрытие backorder |
| `stock` | Остатки склада замен |
| `overdue [--notify]` | Просроченные возвраты; `--notify` создаёт письма и применяет эскалацию |
| `sla` | Нарушения SLA (код возврата 1, если есть) |
| `report [--json]` | Сводка и KPI |

Глобальные опции: `--data-dir` (по умолчанию `data`), `--db` (`var/rma_db.json`), `--outbox` (`var/outbox`), `--now` (зафиксировать время для демо и тестов), `--brief`.

Допустимые причины RMA: `hardware_failure`, `dead_on_arrival`, `power_failure`, `performance_degradation`, `physical_damage`, `liquid_damage`, `unauthorized_modification`.

## Данные и правила

| Файл | Содержимое |
|---|---|
| `data/products.csv` | Каталог: срок гарантии, дата End-of-Support, начальный остаток замен |
| `data/devices.csv` | Отгруженные устройства: S/N, продукт, дата отгрузки, клиент |
| `data/contracts.csv` | Сервисные контракты: уровень BASIC / NBD / 4H и срок действия |
| `data/rules.json` | Бизнес-правила: причины-исключения, окно DOA, лимит повторных RMA, SLA, сроки возврата |
| `data/sample_requests.csv` | Пример пакета заявок (включая заявку с ошибкой данных) |

Состояние (RMA, остатки) хранится в `var/rma_db.json`, письма клиентам складываются в `var/outbox/*.txt`. Эта папка в `.gitignore`.

## Структура

```
rma_automation/
  cli.py            командная строка
  service.py        ядро процесса: решения, статусы, SLA, склад, отчёты
  warranty.py       проверка гарантии и контрактов
  inventory.py      остатки склада замен
  catalog.py        загрузка справочников CSV
  notifications.py  шаблоны писем клиенту
  storage.py        JSON-хранилище
  models.py, config.py, errors.py, utils.py
tests/              pytest (41 тест)
docs/               описание бизнес-процесса
examples/demo.sh    сквозной демо-сценарий
```

## Публикация на GitHub

```bash
cd rma-automation
git init -b main
git add .
git commit -m "Initial commit: RMA automation for vendor tech support"

# вариант 1: GitHub CLI
gh repo create rma-automation --public --source=. --remote=origin --push

# вариант 2: вручную (создайте пустой репозиторий на github.com)
git remote add origin https://github.com/<your-user>/rma-automation.git
git push -u origin main
```

После пуша GitHub Actions автоматически запустит тесты (`.github/workflows/ci.yml`), а схемы в `docs/business_process.md` отрисуются как диаграммы.

## Ограничения и дальнейшее развитие

- Письма пишутся в файлы: для реальной рассылки замените `FileNotifier` на SMTP-отправку.
- Хранилище JSON подходит для одного пользователя; для команды перейдите на SQLite/PostgreSQL (интерфейс `JsonStore` изолирован).
- Справочники читаются из CSV: подключите ERP/CRM/склад через API по тому же интерфейсу `Catalog`.
- Праздничные календари в SLA не учитываются.
- Интеграция с тикет-системой (Jira, ServiceNow, Zendesk): создание RMA из тикета и обратная запись статуса.

## Лицензия

MIT, см. [LICENSE](LICENSE).
