# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak)
# License: LGPL-3
"""Реквизиты кассового чека на расходе сотрудника и методы для сканирования QR.

QR кассового чека (приказ ФНС ЕД-7-20/662@): ``t=ГГГГММДДTЧЧММ[СС]&s=руб.коп&fn=ФН&
i=ФД&fp=ФП&n=признак``, порядок полей любой; n: 1 приход, 2 возврат прихода, 3 расход,
4 возврат расхода. t — местное время места расчёта: в UTC не переводим, храним строкой.
Продавца, ИНН и позиций в QR нет — ФНС/ОФД на этом этапе не подключены.

Методы для JS возвращают простые словари: status ``ok`` / ``mismatch`` / ``duplicate`` /
``occupied`` / ``candidates``; настоящие ошибки (не чек, чек возврата, нет прав, нет
сотрудника) — UserError с текстом «что случилось / зачем / что сделать».

Права. Своя запись (или любая, которую пользователь вправе менять обычными правами:
утверждающий, бухгалтер) — пишем без sudo. Чужая — только черновик по карте компании,
заведённый автоматом разноса выписки (reference ``bsl<id>``, оплата компанией,
статус «К отправке»), и только после этой проверки — через sudo. Остальное — отказ.
"""
import re
from datetime import datetime, timedelta
from urllib.parse import unquote

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_is_zero
from odoo.tools.misc import format_date, formatLang

RECEIPT_KEYS = ("t", "s", "fn", "i", "fp", "n")
RECEIPT_FIELDS = (
    "alphapi_receipt_qr",
    "alphapi_receipt_fn",
    "alphapi_receipt_fd",
    "alphapi_receipt_fp",
    "alphapi_receipt_local_dt",
    "alphapi_receipt_amount",
    "alphapi_receipt_op",
)
RE_T = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})?$")
RE_S = re.compile(r"^\d{1,12}(?:[.,]\d{1,2})?$")
RE_DIGITS = re.compile(r"^\d{1,20}$")
# Черновик автомата разноса: ссылка строго «bsl» + id строки выписки.
RE_BSL = re.compile(r"^bsl\d+$")
# «дата операции:14/03/2026 10:21(МСК)» в назначении карточной строки Точки.
RE_CARD_OP_DT = re.compile(
    r"дата операции:\s*(\d{2})/(\d{2})/(\d{4})(?:\s+(\d{1,2}):(\d{2}))?", re.IGNORECASE)
# Допуск сравнения сумм — как у дедупа автомата разноса: до копейки.
AMOUNT_TOLERANCE = 0.005
# Окно поиска расхода под чек, дней в обе стороны от даты чека.
CANDIDATE_DAYS = 3
QR_MAX_LEN = 1000
LOCAL_DT_FORMAT = "%d.%m.%Y %H:%M"
PAYMENT_MODES = ("own_account", "company_account")

OPERATION_SELECTION = [
    ("1", "Приход (покупка)"),
    ("2", "Возврат прихода"),
    ("3", "Расход"),
    ("4", "Возврат расхода"),
]

MSG_NOT_RECEIPT = (
    "Это не QR-код кассового чека.\n\n"
    "В QR кассового чека зашиты дата и время покупки, сумма, номер фискального "
    "накопителя (ФН), номер документа (ФД) и фискальный признак (ФП) — по ним чек "
    "подтверждает расход. В отсканированном коде этого нет: возможно, это QR ссылки, "
    "оплаты по реквизитам или маркировки товара.\n\n"
    "Что сделать: наведите камеру на QR-код кассового чека — обычно он внизу чека, "
    "рядом напечатаны ФН, ФД и ФП. Чек самозанятого («Мой налог») устроен иначе — "
    "его прикрепите кнопкой «Прикрепить квитанцию» и заполните сумму и дату вручную.")
MSG_REFUND = (
    "Это чек возврата (признак расчёта «%s»), а не чек покупки.\n\n"
    "К расходу прикладывается чек покупки: он подтверждает, что деньги потрачены. "
    "Чек возврата расход уменьшает — его учитывает бухгалтер.\n\n"
    "Что сделать: отсканируйте чек покупки, а чек возврата передайте бухгалтеру.")
MSG_NOT_PURCHASE = (
    "Это чек с признаком расчёта «Расход»: так касса оформляет выплату покупателю "
    "(например, при скупке), а не покупку.\n\n"
    "К расходу сотрудника прикладывается чек покупки — с признаком «Приход».\n\n"
    "Что сделать: отсканируйте чек покупки; если уверены, что это он, передайте чек "
    "бухгалтеру.")
MSG_DUPLICATE = (
    "Этот чек уже прикреплён к расходу «%(name)s» (сотрудник %(employee)s, от %(date)s).\n\n"
    "Один кассовый чек подтверждает только один расход — иначе покупка задвоится в "
    "авансовых отчётах.\n\n"
    "Что сделать: если сканируете повторно — ничего делать не нужно. Если чек попал не "
    "в тот расход — откройте расход «%(name)s» и нажмите «Открепить чек».")
MSG_OCCUPIED = (
    "К расходу «%(name)s» уже прикреплён другой чек (%(receipt)s).\n\n"
    "Один расход — один чек: так расход и чек однозначно сверяются.\n\n"
    "Что сделать: если прикреплён не тот чек — нажмите «Открепить чек» на карточке "
    "расхода и отсканируйте заново; если это отдельная покупка — заведите для неё новый "
    "расход (кнопка «Сканировать чек» в «Моих расходах» сделает это сама).")
MSG_MISMATCH = (
    "Чек не совпадает с расходом «%(name)s»:\n%(diffs)s\n\n"
    "Если это тот самый чек — прикрепите его: сумма и дата расхода не изменятся, при "
    "необходимости поправьте их на карточке. Если чек от другой покупки — отмените и "
    "заведите для неё отдельный расход.")
MSG_FOREIGN = (
    "Прикрепить чек к расходу «%(name)s» нельзя: это расход другого сотрудника "
    "(%(employee)s).\n\n"
    "К чужим расходам чек можно прикрепить только в одном случае — к черновику по карте "
    "компании, который завёл автомат разноса выписки.\n\n"
    "Что сделать: откройте «Расходы → Мои расходы» и нажмите «Сканировать чек» — "
    "система сама предложит подходящий расход или заведёт новый.")
# Тот же отказ без названия и сотрудника — для расхода, который пользователю не виден:
# отказ не должен раскрывать чужие данные.
MSG_FOREIGN_HIDDEN = (
    "Прикрепить чек к этому расходу нельзя: это расход другого сотрудника, и он вам "
    "недоступен.\n\n"
    "К чужим расходам чек можно прикрепить только в одном случае — к черновику по карте "
    "компании, который завёл автомат разноса выписки.\n\n"
    "Что сделать: откройте «Расходы → Мои расходы» и нажмите «Сканировать чек» — "
    "система сама предложит подходящий расход или заведёт новый.")
MSG_NOT_INTERNAL = (
    "Сканировать чеки в расходы могут только сотрудники компании.\n\n"
    "Вы вошли под внешней учётной записью (портал): расходы сотрудников ей недоступны.\n\n"
    "Что сделать: войдите под своей рабочей учётной записью или обратитесь к "
    "администратору.")
MSG_LOCKED = (
    "Прикрепить чек к расходу «%(name)s» нельзя: расход уже в статусе «%(state)s», а "
    "после отправки на утверждение его меняют только утверждающий или бухгалтер.\n\n"
    "Так содержимое расхода не меняется, пока его проверяют.\n\n"
    "Что сделать: передайте фото чека утверждающему — он прикрепит его кнопкой "
    "«Сканировать чек» на карточке расхода, — или попросите вернуть отчёт в черновик.")
MSG_NO_EMPLOYEE = (
    "Завести расход не на кого: к вашему пользователю «%(user)s» не привязана карточка "
    "сотрудника в компании «%(company)s».\n\n"
    "Расход всегда заводится на сотрудника — по нему потом возмещают деньги и собирают "
    "авансовый отчёт.\n\n"
    "Что сделать: попросите администратора открыть «Сотрудники», вашу карточку, вкладку "
    "«Настройки HR» и указать вас в поле «Связанный пользователь».")
MSG_BAD_MODE = (
    "Не выбран способ оплаты расхода.\n\n"
    "От него зависит, возмещать ли деньги сотруднику: «Личной картой или наличными» — "
    "возмещать, «Картой компании» — нет.\n\n"
    "Что сделать: отсканируйте чек ещё раз и выберите один из двух вариантов.")
MSG_NO_PHOTO = (
    "Фото чека не загрузилось.\n\n"
    "Фото с читаемым QR — само подтверждение расхода, без него расход останется в "
    "фильтре «Без чека».\n\n"
    "Что сделать: сфотографируйте чек ещё раз кнопкой «Сканировать чек» или загрузите "
    "фото кнопкой «Прикрепить квитанцию» на карточке расхода.")
MSG_BAD_PHOTO = (
    "Фото нельзя привязать к расходу: файл загружен не вами или уже прикреплён к "
    "другому документу.\n\n"
    "Так чужие вложения не переезжают в ваш расход.\n\n"
    "Что сделать: сфотографируйте чек заново кнопкой «Сканировать чек» или загрузите "
    "фото кнопкой «Прикрепить квитанцию» на карточке расхода.")
MSG_DETACH_LOCKED = (
    "Открепить чек от расхода «%(name)s» нельзя: расход уже в статусе «%(state)s».\n\n"
    "После отправки на утверждение реквизиты чека меняет только менеджер расходов — "
    "так чек не теряется на проверке.\n\n"
    "Что сделать: обратитесь к менеджеру расходов или попросите вернуть отчёт в черновик.")
MSG_DETACH_HIDDEN = (
    "Открепить чек от этого расхода нельзя: расход вам недоступен и уже отправлен на "
    "утверждение.\n\n"
    "После отправки реквизиты чека меняет только менеджер расходов — так чек не теряется "
    "на проверке.\n\n"
    "Что сделать: обратитесь к менеджеру расходов.")
MSG_GONE = (
    "Расход не найден — возможно, его только что удалили.\n\n"
    "Что сделать: обновите страницу и отсканируйте чек ещё раз.")


class HrExpense(models.Model):
    _inherit = "hr.expense"

    alphapi_receipt_qr = fields.Char(
        "Строка QR чека", copy=False, readonly=True,
        help="Строка из QR-кода кассового чека как есть — для разбора спорных случаев.")
    alphapi_receipt_fn = fields.Char(
        "ФН", copy=False, readonly=True, index=True,
        help="Номер фискального накопителя кассы (fn из QR чека).")
    alphapi_receipt_fd = fields.Char(
        "ФД", copy=False, readonly=True,
        help="Номер фискального документа (i из QR чека).")
    alphapi_receipt_fp = fields.Char(
        "ФП", copy=False, readonly=True,
        help="Фискальный признак документа (fp из QR чека).")
    alphapi_receipt_local_dt = fields.Char(
        "Время кассы", copy=False, readonly=True,
        help="Дата и время покупки по часам кассы — местное время места расчёта, "
             "в UTC не переводится.")
    alphapi_receipt_amount = fields.Monetary(
        "Сумма по чеку", currency_field="company_currency_id", copy=False, readonly=True)
    alphapi_receipt_op = fields.Selection(
        OPERATION_SELECTION, "Признак расчёта", copy=False, readonly=True)
    alphapi_has_attachment = fields.Boolean(
        "Есть вложения", compute="_compute_alphapi_has_attachment",
        search="_search_alphapi_has_attachment",
        help="У расхода есть хотя бы одно вложение (фото или PDF чека). "
             "Фильтр «Без чека» показывает расходы без вложений.")
    alphapi_receipt_can_detach = fields.Boolean(
        compute="_compute_alphapi_receipt_can_detach")

    _sql_constraints = [
        ("alphapi_receipt_uniq",
         "unique(alphapi_receipt_fn, alphapi_receipt_fd, alphapi_receipt_fp)",
         "Этот кассовый чек уже прикреплён к другому расходу: один чек подтверждает только "
         "один расход. Найдите расход с тем же ФН через поиск и открепите чек от лишнего "
         "кнопкой «Открепить чек»."),
    ]

    # ------------------------------------------------------------------
    # Вычисляемые поля
    # ------------------------------------------------------------------
    def _compute_alphapi_has_attachment(self):
        for expense in self:
            expense.alphapi_has_attachment = bool(expense.attachment_number)

    def _search_alphapi_has_attachment(self, operator, value):
        """Расходы с вложениями — одним запросом по ir.attachment.

        Вложения полей-бинарников (res_field) не считаются — как в attachment_number.
        Загрузки «ни к чему» (res_id = 0) — тоже.
        """
        if operator not in ("=", "!="):
            raise UserError(
                "Отбор «Есть вложения» понимает только «равно» и «не равно».\n\n"
                "Что сделать: используйте фильтр «Без чека» в поиске расходов.")
        positive = (operator == "=") == bool(value)
        self.env["ir.attachment"].flush_model(["res_model", "res_id", "res_field"])
        self.env.cr.execute("""
            SELECT DISTINCT res_id
              FROM ir_attachment
             WHERE res_model = 'hr.expense'
               AND res_id IS NOT NULL
               AND res_id <> 0
               AND res_field IS NULL
        """)
        ids = [row[0] for row in self.env.cr.fetchall()]
        return [("id", "in" if positive else "not in", ids)]

    @api.depends_context("uid")
    @api.depends("state", "alphapi_receipt_fn")
    def _compute_alphapi_receipt_can_detach(self):
        is_manager = self.env.user.has_group("hr_expense.group_hr_expense_manager")
        for expense in self:
            expense.alphapi_receipt_can_detach = bool(expense.alphapi_receipt_fn) and (
                is_manager or expense.state == "draft")

    # ------------------------------------------------------------------
    # Разбор QR
    # ------------------------------------------------------------------
    @api.model
    def _alphapi_receipt_parse(self, qr):
        """Строка QR → словарь реквизитов или UserError.

        Пробелы и переводы строк по краям, порядок полей, URL-вид (…?t=…&s=…)
        допускаются. ФН, ФД, ФП приводятся к числу без ведущих нулей — один и тот же
        чек не должен проходить проверку дубля в двух написаниях.
        """
        raw = qr.strip() if isinstance(qr, str) else ""
        if not raw or len(raw) > QR_MAX_LEN:
            raise UserError(MSG_NOT_RECEIPT)
        text = raw.split("?", 1)[1] if "?" in raw else raw
        text = text.split("#", 1)[0]
        params = {}
        for chunk in re.split(r"[&;\s]+", text):
            key, sep, value = chunk.partition("=")
            if not sep:
                continue
            key = unquote(key).strip().lower()
            if key in RECEIPT_KEYS and key not in params:
                params[key] = unquote(value).strip()
        if any(not params.get(key) for key in RECEIPT_KEYS):
            raise UserError(MSG_NOT_RECEIPT)

        op = params["n"]
        if op in ("2", "4"):
            raise UserError(MSG_REFUND % dict(OPERATION_SELECTION)[op])
        if op == "3":
            raise UserError(MSG_NOT_PURCHASE)
        if op != "1":
            raise UserError(MSG_NOT_RECEIPT)

        match = RE_T.match(params["t"].upper())
        if not match:
            raise UserError(MSG_NOT_RECEIPT)
        year, month, day, hour, minute, second = match.groups()
        try:
            moment = datetime(int(year), int(month), int(day),
                              int(hour), int(minute), int(second or 0))
        except ValueError:
            raise UserError(MSG_NOT_RECEIPT) from None

        if not RE_S.match(params["s"]):
            raise UserError(MSG_NOT_RECEIPT)
        amount = round(float(params["s"].replace(",", ".")), 2)
        if amount <= 0:
            raise UserError(MSG_NOT_RECEIPT)

        numbers = (params["fn"], params["i"], params["fp"])
        if not all(RE_DIGITS.match(value) for value in numbers):
            raise UserError(MSG_NOT_RECEIPT)
        fn, fd, fp = (str(int(value)) for value in numbers)

        currency = self.env.company.currency_id
        return {
            "raw": raw,
            "dt": moment,
            "date": moment.date(),
            "local_dt": moment.strftime(LOCAL_DT_FORMAT),
            "amount": amount,
            "amount_label": formatLang(self.env, amount, currency_obj=currency),
            "fn": fn,
            "fd": fd,
            "fp": fp,
            "op": op,
        }

    @api.model
    def _alphapi_receipt_vals(self, data):
        return {
            "alphapi_receipt_qr": data["raw"],
            "alphapi_receipt_fn": data["fn"],
            "alphapi_receipt_fd": data["fd"],
            "alphapi_receipt_fp": data["fp"],
            "alphapi_receipt_local_dt": data["local_dt"],
            "alphapi_receipt_amount": data["amount"],
            "alphapi_receipt_op": data["op"],
        }

    @api.model
    def _alphapi_receipt_summary(self, data):
        """Короткое описание чека для диалогов на телефоне."""
        return {
            "amount": data["amount"],
            "amount_label": data["amount_label"],
            "local_dt": data["local_dt"],
            "fn": data["fn"],
            "fd": data["fd"],
            "fp": data["fp"],
            "label": "%s от %s" % (data["amount_label"], data["local_dt"]),
        }

    # ------------------------------------------------------------------
    # Дубль, права, сведения о расходе
    # ------------------------------------------------------------------
    def _alphapi_receipt_duplicate(self, fn, fd, fp):
        """Другой расход с тем же чеком (любой сотрудник, любая компания) или пусто.

        Под sudo: дубль ищется по всей базе, иначе сотрудник не увидел бы, что чек уже
        у коллеги. Наружу уходят только имя расхода, сотрудник и дата.
        """
        return self.env["hr.expense"].sudo().search([
            ("alphapi_receipt_fn", "=", fn),
            ("alphapi_receipt_fd", "=", fd),
            ("alphapi_receipt_fp", "=", fp),
            ("id", "not in", self.ids),
        ], limit=1)

    def _alphapi_receipt_duplicate_message(self):
        """Текст «чек уже прикреплён к …» про этот (найденный) расход."""
        self.ensure_one()
        record = self.sudo()
        return MSG_DUPLICATE % {
            "name": record.name,
            "employee": record.employee_id.name or "не указан",
            "date": format_date(self.env, record.date) if record.date else "без даты",
        }

    def _alphapi_receipt_duplicate_result(self, summary):
        self.ensure_one()
        return {
            "status": "duplicate",
            "message": self._alphapi_receipt_duplicate_message(),
            "expense_id": self.id,
            "expense_name": self.sudo().name,
            "can_open": self._alphapi_receipt_can_open(),
            "receipt": summary,
        }

    def _alphapi_receipt_can_open(self):
        """Может ли текущий пользователь открыть карточку расхода своими правами."""
        self.ensure_one()
        record = self.sudo(False)
        if not record.check_access_rights("read", raise_exception=False):
            return False
        try:
            record.check_access_rule("read")
        except AccessError:
            return False
        return True

    def _alphapi_receipt_user_can_write(self):
        self.ensure_one()
        try:
            self.check_access_rights("write")
            self.check_access_rule("write")
        except AccessError:
            return False
        return True

    def _alphapi_receipt_is_card_draft(self, companies):
        """Черновик по карте компании, заведённый автоматом разноса выписки."""
        self.ensure_one()
        return bool(
            RE_BSL.match(self.reference or "")
            and self.payment_mode == "company_account"
            and self.state == "draft"
            and self.company_id in companies)

    def _alphapi_receipt_target(self):
        """Запись, через которую пишем реквизиты и фото, — или UserError.

        Обычные права на запись есть — сама запись, без sudo. Нет — допускается только
        черновик по карте компании из выписки (тогда sudo); остальное — отказ с
        объяснением, почему и что делать.
        """
        self.ensure_one()
        record = self.sudo().exists()
        if not record:
            raise UserError(MSG_GONE)
        if self._alphapi_receipt_user_can_write():
            return self
        if record._alphapi_receipt_is_card_draft(self.env.companies):
            return record
        if record.employee_id.user_id.id == self.env.uid:
            raise UserError(MSG_LOCKED % {
                "name": record.name, "state": record._alphapi_receipt_state_label()})
        if not self._alphapi_receipt_can_open():
            raise UserError(MSG_FOREIGN_HIDDEN)
        raise UserError(MSG_FOREIGN % {
            "name": record.name, "employee": record.employee_id.name or "не указан"})

    def _alphapi_receipt_check_internal(self):
        """Только внутренние пользователи: портал и публичный пользователь — отказ.

        Методы открыты для RPC и местами работают под sudo (черновики по карте, поиск
        дубля), поэтому граница проверяется явно, до любого чтения.
        """
        if self.env.su or self.env.user.has_group("base.group_user"):
            return
        raise AccessError(MSG_NOT_INTERNAL)

    def _alphapi_receipt_state_label(self):
        self.ensure_one()
        return dict(self._fields["state"]._description_selection(self.env)).get(
            self.state, self.state or "")

    def _alphapi_receipt_receipt_label(self):
        """«1234,50 ₽ от 14.03.2026 10:21, ФН …, ФД …, ФП …» по сохранённым реквизитам."""
        self.ensure_one()
        return "%s от %s, ФН %s, ФД %s, ФП %s" % (
            formatLang(self.env, self.alphapi_receipt_amount,
                       currency_obj=self.company_currency_id),
            self.alphapi_receipt_local_dt or "?",
            self.alphapi_receipt_fn, self.alphapi_receipt_fd, self.alphapi_receipt_fp)

    def _alphapi_receipt_diffs(self, data):
        """Расхождения чека с расходом: сумма (до копейки) и дата."""
        self.ensure_one()
        diffs = []
        amount = self.total_amount_company
        if abs(amount - data["amount"]) >= AMOUNT_TOLERANCE:
            diffs.append("• сумма расхода %s, в чеке %s" % (
                formatLang(self.env, amount, currency_obj=self.company_currency_id),
                data["amount_label"]))
        if self.date != data["date"]:
            diffs.append("• дата расхода %s, в чеке %s" % (
                format_date(self.env, self.date) if self.date else "не указана",
                format_date(self.env, data["date"])))
        return diffs

    def _alphapi_receipt_moment(self, receipt_dt):
        """Когда совершена покупка по данным расхода — для сортировки кандидатов.

        Черновик из выписки — «дата операции» из назначения (время МСК); остальные —
        дата расхода со временем кассы (сама дата времени не несёт).
        """
        self.ensure_one()
        if RE_BSL.match(self.reference or ""):
            match = RE_CARD_OP_DT.search(self.description or "")
            if match:
                day, month, year, hour, minute = match.groups()
                try:
                    return datetime(int(year), int(month), int(day),
                                    int(hour or 0), int(minute or 0))
                except ValueError:
                    pass
        if not self.date:
            return None
        return datetime.combine(self.date, receipt_dt.time())

    def _alphapi_receipt_candidate_info(self, data):
        self.ensure_one()
        record = self.sudo()
        is_card = bool(RE_BSL.match(record.reference or ""))
        modes = dict(record._fields["payment_mode"]._description_selection(self.env))
        parts = [
            format_date(self.env, record.date) if record.date else "без даты",
            formatLang(self.env, record.total_amount_company,
                       currency_obj=record.company_currency_id),
            record.employee_id.name or "",
            modes.get(record.payment_mode, ""),
            record._alphapi_receipt_state_label(),
        ]
        if is_card:
            match = RE_CARD_OP_DT.search(record.description or "")
            parts.append("черновик из выписки по карте%s" % (
                ", операция %s" % match.group(0).split(":", 1)[1].strip() if match else ""))
        writable = (self._alphapi_receipt_user_can_write()
                    or record._alphapi_receipt_is_card_draft(self.env.companies))
        if not writable:
            parts.append("уже отправлен — прикрепить чек может утверждающий")
        return {
            "id": record.id,
            "label": record.name,
            "hint": " · ".join(part for part in parts if part),
            "can_open": self._alphapi_receipt_can_open(),
            "is_card_draft": is_card,
            "writable": writable,
        }

    @api.model
    def _alphapi_receipt_candidates(self, data):
        """Расходы без чека под этот чек, ближайшие по времени — первыми.

        (а) Свои расходы сотрудника текущего пользователя — любой способ оплаты,
            обычными правами. (б) Черновики по карте компании из выписки любого
            сотрудника — под sudo, компании ограничены разрешёнными пользователю.
        Сумма — до копейки по total_amount_company, дата — ±3 дня, без чека, не
        отклонённые.
        """
        amount = data["amount"]
        common = [
            ("alphapi_receipt_fn", "=", False),
            ("state", "!=", "refused"),
            ("date", ">=", data["date"] - timedelta(days=CANDIDATE_DAYS)),
            ("date", "<=", data["date"] + timedelta(days=CANDIDATE_DAYS)),
            ("total_amount_company", ">", amount - AMOUNT_TOLERANCE),
            ("total_amount_company", "<", amount + AMOUNT_TOLERANCE),
        ]
        Expense = self.env["hr.expense"]
        own = Expense.search(common + [("employee_id.user_id", "=", self.env.uid)])
        cards = Expense.sudo().search(common + [
            ("reference", "=like", "bsl%"),
            ("payment_mode", "=", "company_account"),
            ("state", "=", "draft"),
            ("company_id", "in", self.env.companies.ids),
        ]).filtered(lambda expense: RE_BSL.match(expense.reference or ""))
        own_ids = set(own.ids)
        result = list(own) + [Expense.browse(card.id) for card in cards if card.id not in own_ids]

        def gap(expense):
            moment = expense.sudo()._alphapi_receipt_moment(data["dt"])
            return abs((moment - data["dt"]).total_seconds()) if moment else float("inf")

        result.sort(key=lambda expense: (gap(expense), -expense.id))
        return result

    # ------------------------------------------------------------------
    # Лента
    # ------------------------------------------------------------------
    def _alphapi_receipt_post(self, lines, attachment_ids=None):
        """Служебная запись в ленте расхода; строки экранируются по одной.

        _message_log, а не message_post: не требует адреса почты у автора (без него
        message_post падает «настройте адрес электронной почты отправителя» и
        откатывает всю транзакцию — поймано на стенде 29.09), никого не подписывает
        на расход и никому не пишет. Права проверены до вызова (_alphapi_receipt_target).
        """
        self.ensure_one()
        kwargs = {"body": Markup("<br/>").join(lines)}
        if attachment_ids:
            kwargs["attachment_ids"] = [(4, attachment_id) for attachment_id in attachment_ids]
        self._message_log(**kwargs)

    def _alphapi_receipt_details(self, data):
        return [
            "Сумма по чеку: %s." % data["amount_label"],
            "Время кассы: %s (местное время места покупки)." % data["local_dt"],
            "ФН %s, ФД %s, ФП %s." % (data["fn"], data["fd"], data["fp"]),
        ]

    # ------------------------------------------------------------------
    # Методы для JS
    # ------------------------------------------------------------------
    def alphapi_receipt_apply(self, qr, force=False):
        """Записать чек в этот расход.

        Порядок проверок: чек разобран → право писать → этот же чек уже здесь (ok) →
        у расхода другой чек (occupied) → чек у другого расхода (duplicate) → сумма
        или дата не совпадают и не force (mismatch). Черновик с нулевой суммой не
        сравнивается, а заполняется суммой и датой чека (total_amount — отдельной
        записью после остальных полей, как делает автомат разноса: у поля обратная
        запись в unit_amount).
        """
        self._alphapi_receipt_check_internal()
        self.ensure_one()
        data = self._alphapi_receipt_parse(qr)
        target = self._alphapi_receipt_target()
        summary = self._alphapi_receipt_summary(data)
        base = {
            "expense_id": target.id,
            "expense_name": target.name,
            "can_open": target._alphapi_receipt_can_open(),
            "receipt": summary,
        }
        current = (target.alphapi_receipt_fn, target.alphapi_receipt_fd,
                   target.alphapi_receipt_fp)
        if current == (data["fn"], data["fd"], data["fp"]):
            return dict(base, status="ok", already=True, filled=False,
                        attachment_count=target.attachment_number,
                        message="Этот чек уже прикреплён к расходу «%s»." % target.name)
        if target.alphapi_receipt_fn:
            return dict(base, status="occupied", message=MSG_OCCUPIED % {
                "name": target.name, "receipt": target._alphapi_receipt_receipt_label()})
        other = target._alphapi_receipt_duplicate(data["fn"], data["fd"], data["fp"])
        if other:
            return other._alphapi_receipt_duplicate_result(summary)

        fill = target.state == "draft" and float_is_zero(
            target.total_amount_company, precision_digits=2)
        diffs = [] if fill else target._alphapi_receipt_diffs(data)
        if diffs and not force:
            return dict(base, status="mismatch", diffs=diffs, message=MSG_MISMATCH % {
                "name": target.name, "diffs": "\n".join(diffs)})

        vals = self._alphapi_receipt_vals(data)
        if fill:
            vals["date"] = data["date"]
            if target.currency_id != target.company_currency_id:
                vals["currency_id"] = target.company_currency_id.id
        target.write(vals)
        if fill:
            target.write({"total_amount": data["amount"]})

        lines = ["Чек прикреплён (сканировал(а) %s)." % self.env.user.name]
        lines += self._alphapi_receipt_details(data)
        if fill:
            lines.append("Сумма и дата расхода заполнены из чека.")
        if diffs:
            lines.append("Расхождение с расходом подтверждено при сканировании:")
            lines += diffs
        target._alphapi_receipt_post(lines)

        message = "Чек %s прикреплён к расходу «%s»." % (summary["label"], target.name)
        if fill:
            message += " Сумма и дата расхода заполнены из чека."
        return dict(base, status="ok", already=False, filled=fill,
                    attachment_count=target.attachment_number, message=message)

    @api.model
    def alphapi_receipt_find(self, qr):
        """Поток из «Моих расходов»: чек уже где-то прикреплён или кандидаты под него."""
        self._alphapi_receipt_check_internal()
        data = self._alphapi_receipt_parse(qr)
        summary = self._alphapi_receipt_summary(data)
        other = self._alphapi_receipt_duplicate(data["fn"], data["fd"], data["fp"])
        if other:
            return other._alphapi_receipt_duplicate_result(summary)
        candidates = self._alphapi_receipt_candidates(data)
        return {
            "status": "candidates",
            "receipt": summary,
            "candidates": [
                expense._alphapi_receipt_candidate_info(data) for expense in candidates],
        }

    @api.model
    def alphapi_receipt_create(self, qr, payment_mode):
        """Новый черновик расхода по чеку на сотрудника текущего пользователя.

        Категория пустая — сотрудник выбирает её на форме (там она обязательна).
        """
        self._alphapi_receipt_check_internal()
        if payment_mode not in PAYMENT_MODES:
            raise UserError(MSG_BAD_MODE)
        data = self._alphapi_receipt_parse(qr)
        other = self._alphapi_receipt_duplicate(data["fn"], data["fd"], data["fp"])
        if other:
            raise UserError(other._alphapi_receipt_duplicate_message())
        company = self.env.company
        employee = self.env.user.with_company(company).employee_id
        if not employee:
            raise UserError(MSG_NO_EMPLOYEE % {
                "user": self.env.user.name, "company": company.name})
        vals = {
            "name": "Чек от %s" % data["local_dt"],
            "employee_id": employee.id,
            "date": data["date"],
            "payment_mode": payment_mode,
            "quantity": 1.0,
            "total_amount": data["amount"],
            "company_id": company.id,
            "currency_id": company.currency_id.id,
        }
        vals.update(self._alphapi_receipt_vals(data))
        expense = self.with_company(company).create(vals)
        expense.write({"total_amount": data["amount"]})
        modes = dict(self._fields["payment_mode"]._description_selection(self.env))
        lines = ["Расход заведён по чеку (сканировал(а) %s), способ оплаты: %s." % (
            self.env.user.name, modes.get(payment_mode, payment_mode))]
        lines += self._alphapi_receipt_details(data)
        lines.append("Категорию расхода выберите на карточке.")
        expense._alphapi_receipt_post(lines)
        return {
            "status": "ok",
            "expense_id": expense.id,
            "expense_name": expense.name,
            "can_open": True,
            "attachment_count": 0,
            "receipt": self._alphapi_receipt_summary(data),
            "message": "Заведён расход «%s». Выберите категорию на карточке." % expense.name,
        }

    def alphapi_receipt_link_photo(self, attachment_ids):
        """Привязать к расходу фото чека, загруженные «ни к чему» (res_id = 0).

        Только вложения, созданные текущим пользователем, с res_model hr.expense и
        без res_id — так чужой файл в расход не переедет. Запись вложений — sudo
        после этих проверок; первое фото становится главным вложением.
        """
        self._alphapi_receipt_check_internal()
        self.ensure_one()
        target = self._alphapi_receipt_target()
        try:
            ids = sorted({int(attachment_id) for attachment_id in (attachment_ids or [])})
        except (TypeError, ValueError):
            raise UserError(MSG_BAD_PHOTO) from None
        if not ids:
            raise UserError(MSG_NO_PHOTO)
        attachments = self.env["ir.attachment"].sudo().browse(ids).exists()
        if len(attachments) != len(ids) or any(
                attachment.create_uid.id != self.env.uid
                or attachment.res_model != "hr.expense"
                or attachment.res_id
                or attachment.res_field
                for attachment in attachments):
            raise UserError(MSG_BAD_PHOTO)
        attachments.write({"res_model": "hr.expense", "res_id": target.id})
        target._alphapi_receipt_copy_to_sheet(attachments)
        attachments[0].register_as_main_attachment(force=True)
        target._alphapi_receipt_post(
            ["Фото чека прикреплено (загрузил(а) %s): %s." % (
                self.env.user.name, ", ".join(attachments.mapped("name")))],
            attachment_ids=attachments.ids)
        return {
            "status": "ok",
            "count": len(attachments),
            "message": "Фото чека прикреплено к расходу «%s»." % target.name,
        }

    def _alphapi_receipt_copy_to_sheet(self, attachments):
        """Копия фото в отчёт расхода — как делает hr_expense при создании вложения.

        Штатная синхронизация срабатывает только на создание вложения, а мы
        перепривязываем уже созданное — без этого фото не было бы видно в отчёте.
        """
        self.ensure_one()
        sheet = self.sudo().sheet_id
        if not sheet:
            return
        checksums = set(sheet.attachment_ids.mapped("checksum"))
        for attachment in attachments.sudo():
            if attachment.checksum in checksums:
                continue
            attachment.with_context(sync_attachment=False).copy({
                "res_model": "hr.expense.sheet",
                "res_id": sheet.id,
            })

    def alphapi_receipt_detach(self):
        """«Открепить чек»: очистить реквизиты. Черновик — владелец (или тот, кто
        вправе его менять); после отправки — только менеджер расходов. Фото и прочие
        вложения остаются."""
        self._alphapi_receipt_check_internal()
        is_manager = self.env.user.has_group("hr_expense.group_hr_expense_manager")
        for expense in self:
            record = expense.sudo()
            if not record.alphapi_receipt_fn:
                continue
            if not is_manager and record.state != "draft":
                if not expense._alphapi_receipt_can_open():
                    raise UserError(MSG_DETACH_HIDDEN)
                raise UserError(MSG_DETACH_LOCKED % {
                    "name": record.name, "state": record._alphapi_receipt_state_label()})
            target = expense if is_manager else expense._alphapi_receipt_target()
            label = target._alphapi_receipt_receipt_label()
            target.write({name: False for name in RECEIPT_FIELDS})
            target._alphapi_receipt_post([
                "Чек откреплён (%s): %s." % (self.env.user.name, label),
                "Фото и другие вложения остались на расходе.",
            ])
        return True
