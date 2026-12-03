# Copyright 2026 Альфа π (Sergey Pozdnyak)
# License AGPL-3.
"""Провайдер онлайн-выписки банка Точка для каркаса OCA «Online Bank Statements».

Обмен с банком (Tochka Open Banking API v1.0) идёт в три шага:

1. ``GET  /accounts``                                   — какие счета видит ключ;
2. ``POST /statements``                                 — заказать выписку за период;
3. ``GET  /accounts/{accountId}/statements/{statementId}`` — забрать её, когда банк
   поставит ``status = Ready`` (подготовка асинхронная, ответ приходит не сразу).

Схема ответа сверена с живыми ответами банка (сентябрь 2026), а не только с
документацией: обезличенный образец лежит в ``docs/техническое-описание.md``.
Соответствие полей банка полям строки выписки описано там же.

Сверх обмена модуль меняет каркасу две вещи (обе — только для сервиса ``tochka``):

* **расписание по часам суток.** Каркас умеет лишь «каждые N единиц»; здесь заходы
  задаются списком часов (``tochka_run_hours``, по умолчанию 9, 12, 15, 18, 21) в
  часовом поясе карточки. См. ``_schedule_next_run`` и ``_adjust_schedule``.
* **самозалечивание после сбоя.** Начало периода запланированной загрузки берётся по
  последней строке выписки в журнале, а не по отметке ``last_successful_run``: каркас
  двигает её вперёд даже после ошибки (``_pull``: ошибка гасится, а
  ``_schedule_next_run`` зовётся всё равно), и пропущенный кусок иначе не вернуть.
  См. ``_get_statement_date_since``.
"""

import json
import logging
import os
import re
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timedelta

import requests
from pytz import (
    AmbiguousTimeError,
    NonExistentTimeError,
    UnknownTimeZoneError,
    timezone,
    utc,
)

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Базовый адрес Open Banking API банка Точка.
TOCHKA_ENDPOINT = "https://enter.tochka.com/uapi/open-banking/v1.0"

# БИК банка Точка: подставляется к номеру счёта, если в настройках его нет.
# Не «зашитая единственная правда»: если у банковского счёта журнала заполнен
# банк с БИК, берётся он (см. _tochka_bic).
TOCHKA_DEFAULT_BIC = "044525104"

# Сколько ждём ответа на один HTTP-запрос, секунд.
TOCHKA_TIMEOUT = 60

# Опрос готовности выписки: сколько раз спрашиваем и какая пауза между попытками.
# В замере (сентябрь 2026) хватило одной попытки через 3 секунды; предел 20 × 3 с даёт
# около минуты ожидания, после чего выдаём понятную ошибку, а не висим.
TOCHKA_POLL_ATTEMPTS = 20
TOCHKA_POLL_DELAY = 3

# Промежуточные состояния выписки: их ждём дальше, любое другое (кроме Ready) —
# повод остановиться и показать статус пользователю.
TOCHKA_PENDING_STATUSES = ("Created", "Processing")

# Обрезка полей назначения строки. Лимиты подобраны под формат «#номер: контрагент |
# описание», принятый и при загрузке выписки файлом: строки, пришедшие из API и из
# файла, выглядят одинаково и разбираются одними и теми же правилами.
PAYMENT_REF_PARTNER_LIMIT = 50
PAYMENT_REF_DESCRIPTION_LIMIT = 200
PAYMENT_REF_LIMIT = 300
PARTNER_NAME_LIMIT = 100

# Сколько символов ответа банка показываем в сообщении об ошибке.
ERROR_DETAIL_LIMIT = 300

# Часы запуска по умолчанию: пять заходов в день. Общий планировщик каркаса
# («Pull Online Bank Statements») ходит раз в час, поэтому загрузка начинается в
# пределах часа после наступления очередного часа из списка.
TOCHKA_DEFAULT_RUN_HOURS = "9,12,15,18,21"

# Сколько суток перебираем, разыскивая ближайший (или последний прошедший) час
# запуска. Двух хватает всегда, третьи — запас на перевод часов.
TOCHKA_SLOT_SEARCH_DAYS = 3


class OnlineBankStatementProviderTochka(models.Model):
    _inherit = "online.bank.statement.provider"

    tochka_run_hours = fields.Char(
        string="Часы запуска",
        default=TOCHKA_DEFAULT_RUN_HOURS,
        help=(
            "Часы суток, в которые запускается загрузка выписки, через запятую: "
            "например «9,12,15,18,21».\n"
            "Часы считаются по часовому поясу этой карточки (поле «Часовой пояс»); "
            "если он не заполнен — по поясу пользователя, затем компании, затем UTC.\n"
            "Пока поле заполнено, «Интервал» на провайдера Точки не влияет. "
            "Очистите поле, чтобы вернуться к загрузке по интервалу."
        ),
    )
    tochka_overlap_days = fields.Integer(
        string="Запас перекрытия, дней",
        default=2,
        help=(
            "На сколько дней раньше последней загруженной строки выписки начинать "
            "запланированную загрузку.\n"
            "Нужен, чтобы после сбоя следующая загрузка подтянула пропущенное: "
            "начало периода берётся по факту, а не по отметке последней успешной "
            "загрузки. Повторы безопасны — операции различаются по идентификатору "
            "у банка, уже загруженные строки не создаются заново."
        ),
    )
    tochka_max_backfill_days = fields.Integer(
        string="Предельная глубина догрузки, дней",
        default=30,
        help=(
            "На сколько дней в прошлое запланированная загрузка может уйти за один "
            "заход.\n"
            "Бережёт от заказа выписки за год после долгого простоя: такой запрос "
            "банк, скорее всего, отклонит. 0 — без ограничения.\n"
            "Загрузка по кнопке этим полем не ограничена: там период задаёт человек."
        ),
    )

    @api.model
    def _get_available_services(self):
        """Зарегистрировать сервис в списке провайдеров каркаса."""
        return super()._get_available_services() + [
            ("tochka", "Точка (Tochka)"),
        ]

    # ------------------------------------------------------------------
    # Точка: расписание по часам суток
    # ------------------------------------------------------------------

    def _tochka_hours(self, quiet=False):
        """Разобранные «Часы запуска»: возрастающий список 0–23 или пустой.

        Запись терпимая: разделителем считается что угодно, кроме цифр, повторы
        схлопываются, значения вне 0–23 отбрасываются. Пустой ответ — сигнал
        вернуться к расписанию каркаса по интервалу.
        """
        self.ensure_one()
        raw = (self.tochka_run_hours or "").strip()
        if not raw:
            return []
        found = []
        dropped = []
        for token in re.findall(r"-?\d+", raw):
            # Длинную цифровую простыню даже не переводим в число: разбор строки
            # длиннее 4300 цифр в Python 3.11 падает сам по себе.
            value = int(token) if len(token.lstrip("-")) <= 4 else None
            if value is None or not 0 <= value <= 23:
                dropped.append(token)
                continue
            found.append(value)
        hours = sorted(set(found))
        if dropped and not quiet:
            _logger.warning(
                "Точка: в поле «Часы запуска» («%s») пропущены значения вне 0–23: %s",
                raw,
                ", ".join(dropped),
            )
        if not hours and not quiet:
            _logger.warning(
                "Точка: в поле «Часы запуска» («%s») не нашлось ни одного часа от 0 "
                "до 23 — расписание работает по интервалу, как у каркаса",
                raw,
            )
        return hours

    def _tochka_timezone(self):
        """Часовой пояс расписания: карточка → пользователь → компания → UTC."""
        self.ensure_one()
        candidates = (
            self.tz,
            self.env.user.tz,
            self.company_id.partner_id.tz,
        )
        for name in candidates:
            if not name:
                continue
            try:
                return timezone(name)
            except UnknownTimeZoneError:
                _logger.warning(
                    "Точка: часовой пояс «%s» не опознан, часы запуска считаем по UTC",
                    name,
                )
        return utc

    def _tochka_day_slots(self, local_day):
        """Моменты запуска указанного местного дня — наивным UTC, по возрастанию.

        Каркас хранит «Следующий запуск» наивным датавременем в UTC, поэтому и
        здесь на выходе UTC: в поле уходит то же, что и у остальных провайдеров.
        """
        self.ensure_one()
        tzinfo = self._tochka_timezone()
        slots = []
        for hour in self._tochka_hours(quiet=True):
            naive_local = datetime(
                local_day.year, local_day.month, local_day.day, hour
            )
            try:
                aware = tzinfo.localize(naive_local, is_dst=None)
            except (AmbiguousTimeError, NonExistentTimeError):
                # Перевод часов: местный час в этот день пропал или повторился.
                # Берём первое толкование — расписание сдвинется на час, но не сорвётся.
                aware = tzinfo.localize(naive_local)
            slots.append(aware.astimezone(utc).replace(tzinfo=None))
        return sorted(slots)

    def _tochka_next_run_after(self, moment):
        """Ближайший час запуска строго позже moment (наивный UTC), иначе None.

        None значит «расписание по часам не задано» — зовущий уходит к каркасу.
        """
        self.ensure_one()
        if not self._tochka_hours():
            return None
        local_day = utc.localize(moment).astimezone(self._tochka_timezone()).date()
        for shift in range(TOCHKA_SLOT_SEARCH_DAYS):
            for slot in self._tochka_day_slots(local_day + timedelta(days=shift)):
                if slot > moment:
                    return slot
        return None

    def _tochka_previous_run_before(self, moment):
        """Последний час запуска строго раньше moment (наивный UTC), иначе None."""
        self.ensure_one()
        if not self._tochka_hours(quiet=True):
            return None
        local_day = utc.localize(moment).astimezone(self._tochka_timezone()).date()
        for shift in range(TOCHKA_SLOT_SEARCH_DAYS):
            for slot in reversed(
                self._tochka_day_slots(local_day - timedelta(days=shift))
            ):
                if slot < moment:
                    return slot
        return None

    def _schedule_next_run(self):
        """Следующий запуск — ближайший час из списка (для Точки).

        Каркас на этом месте прибавляет к «Следующему запуску» один период
        интервала; часы суток он не умеет. Для чужих сервисов и для Точки без
        часов поведение каркаса сохраняется полностью.
        """
        self.ensure_one()
        following = (
            self._tochka_next_run_after(self.next_run)
            if self.service == "tochka"
            else None
        )
        if following is None:
            return super()._schedule_next_run()
        self.last_successful_run = self.next_run
        self.next_run = following

    def _adjust_schedule(self):
        """Догнать расписание, если запуски пропущены (для Точки — по часам).

        Смысл тот же, что у каркаса: «Следующий запуск» подтягивается к последнему
        прошедшему часу, чтобы дальше расписание шло от актуального момента.
        Пропущенные данные при этом не теряются — начало периода считается по
        факту (см. ``_get_statement_date_since``).
        """
        self.ensure_one()
        missed = (
            self._tochka_next_run_after(self.next_run)
            if self.service == "tochka"
            else None
        )
        if missed is None:
            return super()._adjust_schedule()
        # Odoo держит процесс в UTC (os.environ["TZ"] = "UTC"), поэтому datetime.now()
        # каркаса и fields.Datetime.now() совпадают; берём второе — оно UTC по смыслу.
        now = fields.Datetime.now()
        if missed >= now:
            return
        self.next_run = self._tochka_previous_run_before(now) or missed

    @api.depends(
        "active",
        "interval_type",
        "interval_number",
        "service",
        "tochka_run_hours",
    )
    def _compute_update_schedule(self):
        """В списке провайдеров показывать часы Точки, а не интервал каркаса."""
        by_hours = self.filtered(
            lambda provider: provider.active
            and provider.service == "tochka"
            and provider._tochka_hours(quiet=True)
        )
        super(
            OnlineBankStatementProviderTochka, self - by_hours
        )._compute_update_schedule()
        for provider in by_hours:
            provider.update_schedule = _("Ежедневно в %s") % ", ".join(
                "%02d:00" % hour for hour in provider._tochka_hours(quiet=True)
            )

    # ------------------------------------------------------------------
    # Точка: начало периода по факту (догрузка пропущенного)
    # ------------------------------------------------------------------

    def _get_statement_date_since(self, date):
        """Начало периода запланированной загрузки — по факту, а не по отметке.

        Каркас начинает период с ``last_successful_run``, но двигает эту отметку
        вперёд даже тогда, когда провайдер упал: в ``_pull`` ошибка запланированной
        загрузки гасится (``_log_provider_exception`` и ``break``), а
        ``_schedule_next_run`` зовётся всё равно. Пропущенный кусок после этого не
        загрузится уже никогда.

        Поэтому для Точки начало берётся наименьшим из двух: что дал каркас и
        «последняя строка выписки журнала минус запас перекрытия». Глубина ухода в
        прошлое ограничена полем «Предельная глубина догрузки».

        Загрузки по кнопке это не касается: там период задаёт человек, и подменять
        его не за что — признак ``scheduled`` ставит только планировщик каркаса.
        """
        self.ensure_one()
        if self.service != "tochka" or not self.env.context.get("scheduled"):
            return super()._get_statement_date_since(date)
        return super()._get_statement_date_since(self._tochka_date_since(date))

    def _tochka_date_since(self, date):
        """Фактическое начало периода до огрубления каркасом до дня/недели/месяца."""
        self.ensure_one()
        start = date
        fact = self._tochka_last_line_start()
        if fact and fact < start:
            _logger.info(
                "Точка: начало периода сдвинуто с %s на %s — по последней строке "
                "выписки журнала и запасу перекрытия (%s дн.)",
                date,
                fact,
                self.tochka_overlap_days,
            )
            start = fact
        floor = self._tochka_backfill_floor()
        if floor and start < floor:
            _logger.warning(
                "Точка: начало периода подрезано с %s до %s предельной глубиной "
                "догрузки (%s дн.) — остальное доберите загрузкой по кнопке",
                start,
                floor,
                self.tochka_max_backfill_days,
            )
            start = floor
        return start

    def _tochka_last_line_start(self):
        """Дата последней строки выписки журнала минус запас перекрытия.

        Пустой журнал (первая загрузка) — None: в прошлое не уходим, период
        целиком остаётся за каркасом.
        """
        self.ensure_one()
        last_line = (
            self.env["account.bank.statement.line"]
            .sudo()
            .search(
                [("journal_id", "=", self.journal_id.id)],
                order="date desc, id desc",
                limit=1,
            )
        )
        if not last_line or not last_line.date:
            return None
        overlap = max(self.tochka_overlap_days or 0, 0)
        # Дата строки хранится в поясе провайдера, а период считается в UTC.
        # Расхождение не больше суток и целиком укрывается запасом перекрытия.
        return datetime.combine(last_line.date, datetime.min.time()) - timedelta(
            days=overlap
        )

    def _tochka_backfill_floor(self):
        """Раньше этого момента запланированная загрузка не заходит (или None)."""
        self.ensure_one()
        days = self.tochka_max_backfill_days or 0
        if days <= 0:
            return None
        return fields.Datetime.now() - timedelta(days=days)

    # ------------------------------------------------------------------
    # Точка: обмен с банком
    # ------------------------------------------------------------------

    def _obtain_statement_data(self, date_since, date_until):
        """Точка входа каркаса: вернуть (строки, значения выписки) за период."""
        self.ensure_one()
        if self.service != "tochka":
            return super()._obtain_statement_data(date_since, date_until)
        return self._tochka_obtain_statement_data(date_since, date_until)

    # ------------------------------------------------------------------
    # Точка: основной сценарий
    # ------------------------------------------------------------------

    def _tochka_obtain_statement_data(self, date_since, date_until):
        self.ensure_one()
        date_from, date_to = self._tochka_period(date_since, date_until)
        if not date_from:
            _logger.info(
                "Точка: период %s — %s целиком в будущем, у банка спрашивать нечего",
                date_since,
                date_until,
            )
            return [], {}
        # Один набор доверенных сертификатов на весь заход: временный файл
        # создаётся один раз и удаляется, как только закончились запросы.
        with self._tochka_ca_bundle() as verify:
            account_id = self._tochka_resolve_account_id(verify)
            statement_id = self._tochka_request_statement(
                account_id, date_from, date_to, verify
            )
            statement = self._tochka_poll_statement(account_id, statement_id, verify)
        transactions = statement.get("Transaction") or []
        lines = [
            self._tochka_prepare_statement_line(transaction, sequence)
            for sequence, transaction in enumerate(
                self._tochka_sorted_transactions(transactions), start=1
            )
        ]
        statement_values = self._tochka_statement_values(statement, date_from, date_to)
        _logger.info(
            "Точка: за %s — %s получено операций: %s",
            date_from,
            date_to,
            len(lines),
        )
        return lines, statement_values

    def _tochka_period(self, date_since, date_until):
        """Границы периода для банка.

        Каркас передаёт верхнюю границу ИСКЛЮЧАЮЩЕЙ (начало следующего периода),
        банк же ждёт последний день периода ВКЛЮЧИТЕЛЬНО — поэтому вычитаем миг.
        Конец, уехавший в будущее (так бывает у запланированной загрузки), режем
        по сегодняшнему дню; если и начало в будущем — возвращаем пустой период.
        """
        self.ensure_one()
        if isinstance(date_since, datetime):
            date_from = date_since.date()
        else:
            date_from = fields.Date.to_date(date_since)
        if isinstance(date_until, datetime):
            date_to = (date_until - timedelta(microseconds=1)).date()
        else:
            date_to = fields.Date.to_date(date_until) - timedelta(days=1)
        today = fields.Date.context_today(self)
        if date_to > today:
            date_to = today
        if date_from > date_to:
            return None, None
        return date_from, date_to

    def _tochka_sorted_transactions(self, transactions):
        """Операции по возрастанию даты.

        Банк отдаёт от новых к старым. Переворачиваем и устойчиво сортируем по
        дате: в выписке строки идут как в файловом импорте (сверху — ранние), а
        внутри одного дня сохраняется исходный порядок банка.
        """
        return sorted(
            reversed(list(transactions)),
            key=lambda transaction: str(transaction.get("documentProcessDate") or ""),
        )

    # ------------------------------------------------------------------
    # Точка: счёт
    # ------------------------------------------------------------------

    def _tochka_bic(self):
        """БИК для сборки accountId: из банка журнала, иначе — БИК Точки."""
        self.ensure_one()
        bank = self.journal_id.bank_account_id.bank_id
        bic = re.sub(r"\D", "", bank.bic or "")
        return bic or TOCHKA_DEFAULT_BIC

    def _tochka_account_id(self):
        """Собрать accountId банка в формате «номер счёта/БИК».

        Источник номера — поле «Номер счёта» провайдера (оно related к банковскому
        счёту журнала). Odoo хранит номер очищенным от разделителей, поэтому
        разбираем три случая:

        * в номере уже есть «/» — значит счёт задан вместе с БИК, берём как есть;
        * 29 цифр — это склеенные 20 цифр счёта и 9 цифр БИК, разрезаем;
        * иначе — подставляем БИК банка (см. _tochka_bic).
        """
        self.ensure_one()
        raw = (self.account_number or "").strip()
        if not raw:
            raise UserError(
                _(
                    "Не заполнен номер счёта.\n\n"
                    "Номер берётся из банковского счёта журнала «%s»: откройте журнал, "
                    "вкладка «Банковские счета» (или поле «Банковский счёт»), и укажите "
                    "расчётный счёт, по которому нужна выписка."
                )
                % (self.journal_id.display_name or "")
            )
        if "/" in raw:
            return raw
        digits = re.sub(r"\D", "", raw)
        if not digits:
            raise UserError(
                _(
                    "Номер счёта «%s» не похож на расчётный счёт: в нём нет цифр. "
                    "Укажите в банковском счёте журнала 20-значный номер счёта в Точке."
                )
                % raw
            )
        if len(digits) == 29:
            return "%s/%s" % (digits[:20], digits[20:])
        return "%s/%s" % (digits, self._tochka_bic())

    def _tochka_resolve_account_id(self, verify):
        """Сверить счёт со списком доступных по ключу и вернуть его accountId."""
        self.ensure_one()
        wanted = self._tochka_account_id()
        data = self._tochka_call("GET", "/accounts", verify)
        accounts = data.get("Account") or []
        available = [
            account for account in accounts if isinstance(account, dict) and account.get("accountId")
        ]
        known = [account["accountId"] for account in available]
        if wanted in known:
            return wanted
        # БИК в настройках мог разойтись с банковским (счёт один и тот же —
        # 20-значный номер уникален). Если по номеру нашлось ровно одно
        # совпадение, берём вариант банка и пишем об этом в журнал сервера.
        number = wanted.split("/")[0]
        same_number = [
            account_id for account_id in known if account_id.split("/")[0] == number
        ]
        if len(same_number) == 1:
            _logger.info(
                "Точка: БИК в настройках разошёлся с банковским, используем %s",
                same_number[0],
            )
            return same_number[0]
        if not known:
            raise UserError(
                _(
                    "По этому JWT-ключу банк не показывает ни одного счёта.\n\n"
                    "Скорее всего, при выпуске ключа не выдано право на просмотр счетов "
                    "и выписок (ReadAccounts / ReadStatements) либо ключ выпущен для "
                    "другой организации. Выпустите ключ заново: интернет-банк Точки → "
                    "Настройки → Интеграции → Сгенерировать JWT-ключ."
                )
            )
        raise UserError(
            _(
                "Счёт %(wanted)s этому JWT-ключу недоступен.\n\n"
                "Доступные счета:\n%(available)s\n\n"
                "Проверьте расчётный счёт в банковском счёте журнала «%(journal)s» "
                "или выпустите ключ с доступом к нужному счёту."
            )
            % {
                "wanted": wanted,
                "available": "\n".join(
                    " - %s (%s, %s)"
                    % (
                        account.get("accountId"),
                        account.get("currency") or "?",
                        account.get("status") or "?",
                    )
                    for account in available
                ),
                "journal": self.journal_id.display_name or "",
            }
        )

    # ------------------------------------------------------------------
    # Точка: заказ и получение выписки
    # ------------------------------------------------------------------

    def _tochka_request_statement(self, account_id, date_from, date_to, verify):
        """Заказать выписку за период, вернуть идентификатор запроса."""
        self.ensure_one()
        payload = {
            "Data": {
                "Statement": {
                    "accountId": account_id,
                    "startDateTime": date_from.isoformat(),
                    "endDateTime": date_to.isoformat(),
                }
            }
        }
        data = self._tochka_call("POST", "/statements", verify, payload=payload)
        statement = self._tochka_statement_node(data)
        statement_id = statement.get("statementId")
        if not statement_id:
            raise UserError(
                _(
                    "Банк принял заказ выписки за %(since)s — %(until)s, но не вернул "
                    "её идентификатор. Повторите загрузку; если повторяется — напишите "
                    "в поддержку банка, назвав счёт и период."
                )
                % {"since": date_from, "until": date_to}
            )
        _logger.info(
            "Точка: заказана выписка %s за %s — %s", statement_id, date_from, date_to
        )
        return statement_id

    def _tochka_poll_statement(self, account_id, statement_id, verify):
        """Дождаться готовности выписки и вернуть её содержимое."""
        self.ensure_one()
        # accountId содержит «/» и подставляется в путь как есть — так проверено
        # живым запросом; экранирование банк не ждёт.
        path = "/accounts/%s/statements/%s" % (account_id, statement_id)
        status = None
        for attempt in range(1, TOCHKA_POLL_ATTEMPTS + 1):
            data = self._tochka_call("GET", path, verify)
            statement = self._tochka_statement_node(data)
            status = statement.get("status")
            if status == "Ready":
                return statement
            if status not in TOCHKA_PENDING_STATUSES:
                raise UserError(
                    _(
                        "Банк вернул выписку в состоянии «%s», а не «Ready». "
                        "Повторите загрузку позже; если состояние не меняется — "
                        "напишите в поддержку банка, назвав счёт и период."
                    )
                    % (status or "—")
                )
            if attempt < TOCHKA_POLL_ATTEMPTS:
                time.sleep(TOCHKA_POLL_DELAY)
        raise UserError(
            _(
                "Банк готовил выписку дольше %(seconds)s секунд и так и не отдал её "
                "(последнее состояние — «%(status)s»).\n\n"
                "Это бывает при больших периодах и при перегрузке банка. Запустите "
                "загрузку ещё раз — заказ выписки повторится, — или разбейте период "
                "на части покороче."
            )
            % {
                "seconds": TOCHKA_POLL_ATTEMPTS * TOCHKA_POLL_DELAY,
                "status": status or "—",
            }
        )

    def _tochka_statement_node(self, data):
        """Достать узел выписки: у POST это объект, у GET — список из одного."""
        node = (data or {}).get("Statement")
        if isinstance(node, list):
            node = node[0] if node else None
        if not isinstance(node, dict):
            raise UserError(
                _(
                    "Банк ответил без данных выписки. Повторите загрузку; если "
                    "повторяется — проверьте на стороне банка, что ключ выпущен с "
                    "правом на выписки (ReadStatements)."
                )
            )
        return node

    def _tochka_statement_values(self, statement, date_from, date_to):
        """Остатки на начало и конец периода.

        Каркас дробит заказанный период на выписки (день / неделя / месяц) и зовёт
        провайдера отдельно на каждый кусок, поэтому у банка мы заказываем выписку
        ровно за тот кусок, который каркас просит, — и остатки банка относятся
        именно к нему. Но если банк вернул период не тот, что просили (например,
        обрезал по дате открытия счёта), остатки уже не про этот кусок: тогда не
        подставляем их вовсе — пустой остаток каркас достроит по предыдущей
        выписке, а неверный испортил бы сверку.
        """
        self.ensure_one()
        returned_from = str(statement.get("startDateTime") or "")[:10]
        returned_to = str(statement.get("endDateTime") or "")[:10]
        if (returned_from, returned_to) != (date_from.isoformat(), date_to.isoformat()):
            _logger.warning(
                "Точка: банк вернул выписку за %s — %s вместо запрошенных %s — %s; "
                "остатки не переносим, чтобы не записать неверные",
                returned_from or "?",
                returned_to or "?",
                date_from,
                date_to,
            )
            return {}
        balance_start = statement.get("startDateBalance")
        balance_end = statement.get("endDateBalance")
        if balance_start is None or balance_end is None:
            _logger.warning(
                "Точка: в ответе нет остатков (начало=%r, конец=%r), "
                "оставляем их каркасу",
                balance_start,
                balance_end,
            )
            return {}
        try:
            return {
                "balance_start": float(balance_start),
                "balance_end_real": float(balance_end),
            }
        except (TypeError, ValueError):
            _logger.warning(
                "Точка: остатки пришли в непонятном виде (начало=%r, конец=%r), "
                "оставляем их каркасу",
                balance_start,
                balance_end,
            )
            return {}

    # ------------------------------------------------------------------
    # Точка: операция → строка выписки
    # ------------------------------------------------------------------

    def _tochka_counterparty(self, transaction):
        """Сторона операции: у расхода — получатель, у прихода — плательщик."""
        is_debit = (transaction.get("creditDebitIndicator") or "") == "Debit"
        primary = ("CreditorParty", "CreditorAccount")
        fallback = ("DebtorParty", "DebtorAccount")
        if not is_debit:
            primary, fallback = fallback, primary
        party = transaction.get(primary[0]) or transaction.get(fallback[0]) or {}
        account = transaction.get(primary[1]) or transaction.get(fallback[1]) or {}
        if not isinstance(party, dict):
            party = {}
        if not isinstance(account, dict):
            account = {}
        return party, account

    def _tochka_payment_ref(self, transaction, party):
        """Назначение строки в том же виде, что и при импорте файла выписки.

        Формат «#<номер документа>: <контрагент> | <описание>» с той же обрезкой —
        строки из API и из файла выглядят одинаково, и правила разбора назначения
        (например, поиск по «#номер») работают для тех и других.
        """
        document_number = str(transaction.get("documentNumber") or "").strip()
        name = str(party.get("name") or "").strip()
        description = str(transaction.get("description") or "").strip()
        payment_ref = "#%s: %s | %s" % (
            document_number,
            name[:PAYMENT_REF_PARTNER_LIMIT],
            description[:PAYMENT_REF_DESCRIPTION_LIMIT],
        )
        return payment_ref[:PAYMENT_REF_LIMIT]

    def _tochka_transaction_date(self, transaction):
        """Дата проведения операции."""
        raw = transaction.get("documentProcessDate") or ""
        try:
            return datetime.strptime(str(raw)[:10], "%Y-%m-%d")
        except (TypeError, ValueError):
            raise UserError(
                _(
                    "У операции %(transaction)s не разобрана дата проведения "
                    "(«%(raw)s»). Такую выписку безопаснее загрузить файлом из "
                    "интернет-банка, а по операции — написать в поддержку банка."
                )
                % {"transaction": transaction.get("transactionId") or "—", "raw": raw}
            ) from None

    def _tochka_amount(self, transaction):
        """Сумма со знаком: Debit — расход (минус), Credit — приход (плюс)."""
        amount = transaction.get("Amount")
        if not isinstance(amount, dict):
            amount = {}
        raw = amount.get("amount")
        if raw is None:
            raw = amount.get("amountNat")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise UserError(
                _(
                    "У операции %(transaction)s не разобрана сумма («%(raw)s»). "
                    "Загрузите выписку за этот день файлом из интернет-банка и "
                    "сообщите об операции в поддержку банка."
                )
                % {"transaction": transaction.get("transactionId") or "—", "raw": raw}
            ) from None
        sign = -1 if (transaction.get("creditDebitIndicator") or "") == "Debit" else 1
        currency = str(amount.get("currency") or "").upper()
        journal_currency = self.currency_id or self.journal_id.company_id.currency_id
        if currency and journal_currency and currency != journal_currency.name:
            # Банк отдаёт сумму в валюте счёта, а журнал ведётся в другой валюте.
            # Пересчёт не выдумываем: переносим как есть и предупреждаем в журнале.
            _logger.warning(
                "Точка: операция %s в валюте %s, журнал ведётся в %s — "
                "сумма перенесена без пересчёта",
                transaction.get("transactionId") or "—",
                currency,
                journal_currency.name,
            )
        return sign * value

    def _tochka_prepare_statement_line(self, transaction, sequence):
        """Одна операция банка → значения строки выписки."""
        self.ensure_one()
        party, account = self._tochka_counterparty(transaction)
        values = {
            "sequence": sequence,
            "date": self._tochka_transaction_date(transaction),
            "amount": self._tochka_amount(transaction),
            "payment_ref": self._tochka_payment_ref(transaction, party),
            "partner_name": str(party.get("name") or "")[:PARTNER_NAME_LIMIT] or False,
            "account_number": str(account.get("identification") or "") or False,
            "transaction_type": str(transaction.get("transactionTypeCode") or "") or False,
            "raw_data": json.dumps(transaction, ensure_ascii=False, sort_keys=True),
        }
        # Ключ повторного импорта — идентификатор операции у банка: надёжнее
        # самодельных ключей, каркас сам отсекает по нему уже загруженные строки.
        unique_import_id = transaction.get("transactionId") or transaction.get("paymentId")
        if unique_import_id:
            values["unique_import_id"] = str(unique_import_id)
        else:
            _logger.warning(
                "Точка: операция без transactionId и paymentId (%s, %s) — "
                "повторную загрузку этой строки каркас не отсечёт",
                values["date"],
                values["amount"],
            )
        return values

    # ------------------------------------------------------------------
    # Точка: HTTP-слой
    # ------------------------------------------------------------------

    @contextmanager
    def _tochka_ca_bundle(self):
        """Чем проверять сертификат банка.

        Точка отдаёт сертификат российского УЦ («Russian Trusted Sub CA» Минцифры);
        на типовом Linux-сервере такого корня нет. Если в поле «Корневой
        сертификат» провайдера (certificate_chain) лежит PEM — кладём его во
        временный файл и отдаём requests, иначе доверяем системному хранилищу.
        Файл удаляется сразу, как закончились запросы.
        """
        self.ensure_one()
        pem = (self.certificate_chain or "").strip()
        if not pem:
            yield True
            return
        handle, path = tempfile.mkstemp(prefix="tochka_ca_", suffix=".pem")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as bundle:
                bundle.write(pem + "\n")
            yield path
        finally:
            try:
                os.unlink(path)
            except OSError:
                _logger.warning(
                    "Точка: не удалось удалить временный файл сертификата %s", path
                )

    def _tochka_headers(self):
        """Заголовки запроса. Ключ читается здесь и никуда больше не попадает."""
        self.ensure_one()
        token = (self.password or "").strip()
        if not token:
            raise UserError(
                _(
                    "Не заполнен JWT-ключ банка Точка.\n\n"
                    "Возьмите его в интернет-банке: Настройки → Интеграции → "
                    "Сгенерировать JWT-ключ (нужно право на выписки, ReadStatements), "
                    "и вставьте в поле «JWT-ключ» карточки провайдера."
                )
            )
        return {
            "Authorization": "Bearer %s" % token,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _tochka_call(self, method, path, verify, payload=None):
        """Один запрос к банку. Возвращает содержимое Data, иначе — UserError."""
        self.ensure_one()
        url = TOCHKA_ENDPOINT + path
        try:
            response = requests.request(
                method,
                url,
                headers=self._tochka_headers(),
                json=payload,
                timeout=TOCHKA_TIMEOUT,
                verify=verify,
            )
        except requests.exceptions.SSLError as error:
            _logger.warning("Точка: не прошла проверка сертификата банка (%s)", error)
            raise UserError(
                _(
                    "Не удалось проверить сертификат банка Точка.\n\n"
                    "Банк работает на сертификате российского удостоверяющего центра "
                    "(«Минцифры России»), а в доверенных сертификатах сервера его нет.\n\n"
                    "Как починить — любой из двух способов:\n"
                    "1) Скачать корневой сертификат Минцифры (Госуслуги, раздел "
                    "«Доверенные сертификаты»), открыть его блокнотом и вставить текст "
                    "целиком (от строки BEGIN CERTIFICATE до END CERTIFICATE) в поле "
                    "«Корневой сертификат» этого провайдера.\n"
                    "2) Попросить администратора установить тот же сертификат в "
                    "доверенные на сервере Odoo."
                )
            ) from None
        except requests.exceptions.Timeout:
            raise UserError(
                _(
                    "Банк Точка не ответил за %s секунд. Это обычно временно: "
                    "повторите загрузку через несколько минут."
                )
                % TOCHKA_TIMEOUT
            ) from None
        except requests.exceptions.RequestException as error:
            _logger.warning("Точка: сеть недоступна (%s)", error)
            raise UserError(
                _(
                    "Не удалось связаться с банком Точка (%s).\n\n"
                    "Проверьте, что с сервера Odoo открыт доступ в интернет к адресу "
                    "enter.tochka.com, и повторите загрузку."
                )
                % type(error).__name__
            ) from None
        self._tochka_check_response(response)
        try:
            body = response.json()
        except ValueError:
            raise UserError(
                _(
                    "Банк Точка ответил не в формате JSON. Повторите загрузку; если "
                    "повторяется — сообщите в поддержку банка (адрес запроса: %s)."
                )
                % path
            ) from None
        data = body.get("Data") if isinstance(body, dict) else None
        if data is None:
            raise UserError(
                _(
                    "Банк Точка ответил без блока данных. Повторите загрузку; если "
                    "повторяется — сообщите в поддержку банка (адрес запроса: %s)."
                )
                % path
            )
        return data

    def _tochka_check_response(self, response):
        """Перевести код ответа в понятную ошибку. Ключ в текст не попадает."""
        status_code = response.status_code
        if 200 <= status_code < 300:
            return
        detail = self._tochka_error_detail(response)
        _logger.warning("Точка: банк ответил %s (%s)", status_code, detail or "без пояснения")
        if status_code in (401, 403):
            raise UserError(
                _(
                    "Банк Точка не принял JWT-ключ (код %s).\n\n"
                    "Обычные причины: ключ просрочен или отозван, скопирован не "
                    "целиком, либо выпущен без права на выписки (ReadStatements). "
                    "Выпустите ключ заново: интернет-банк → Настройки → Интеграции → "
                    "Сгенерировать JWT-ключ — и вставьте его в поле «JWT-ключ»."
                )
                % status_code
            )
        if status_code == 404:
            raise UserError(
                _(
                    "Банк Точка не нашёл счёт или выписку (код 404).\n\n"
                    "Проверьте номер расчётного счёта в банковском счёте журнала. "
                    "Ещё одна причина: готовая выписка хранится у банка сутки — если "
                    "загрузка идёт дольше, запустите её заново."
                )
            )
        if status_code == 429:
            raise UserError(
                _(
                    "Банк Точка временно ограничил число запросов (код 429).\n\n"
                    "Подождите несколько минут и повторите загрузку. Если это "
                    "повторяется каждый раз, увеличьте интервал запланированной "
                    "загрузки или укрупните период выписки."
                )
            )
        if status_code >= 500:
            raise UserError(
                _(
                    "Банк Точка отвечает ошибкой на своей стороне (код %s).\n\n"
                    "Данные не потеряны: повторите загрузку позже, уже загруженные "
                    "строки повторно не создадутся."
                )
                % status_code
            )
        raise UserError(
            _(
                "Банк Точка отклонил запрос (код %(code)s).\n\n%(detail)s\n\n"
                "Проверьте настройки провайдера и повторите загрузку."
            )
            % {"code": status_code, "detail": detail or _("Пояснения банк не дал.")}
        )

    def _tochka_error_detail(self, response):
        """Короткое пояснение банка из тела ответа, без служебных данных."""
        try:
            body = response.json()
        except ValueError:
            return (response.text or "").strip()[:ERROR_DETAIL_LIMIT]
        errors = []
        if isinstance(body, dict):
            raw_errors = body.get("Errors") or body.get("errors") or []
            if isinstance(raw_errors, dict):
                raw_errors = [raw_errors]
            for error in raw_errors:
                if isinstance(error, dict):
                    message = error.get("message") or error.get("detail") or error.get("code")
                    if message:
                        errors.append(str(message))
                elif error:
                    errors.append(str(error))
            if not errors:
                message = body.get("message") or body.get("detail")
                if message:
                    errors.append(str(message))
        return "; ".join(errors)[:ERROR_DETAIL_LIMIT]
