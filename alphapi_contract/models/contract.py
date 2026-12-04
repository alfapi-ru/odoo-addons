# -*- coding: utf-8 -*-
"""Договор — реестр исходящих и входящих договоров.

Нумерация: сквозной годовой счётчик ir.sequence на направление
(alphapi.contract.out / alphapi.contract.in), отображаемый номер собирается
по маске вида договора ({n}-{code}-{mm}-{yyyy} → «110-П-08-2026»).
Номер присваивается при создании, но редактируем; ручной номер подтягивает
счётчик года вверх, повтор номера внутри направления запрещён, пропуски
допустимы. Съехавший счётчик (пересозданный годовой диапазон) самолечится
продолжением от наибольшего номера года в реестре.

Суммы: договор и его допсоглашения (child_ids) считаются «семьёй»; выставлено и
оплачено собираются по проведённым счетам семьи, оплаченная часть счёта =
amount_total − amount_residual; авансы = проведённые платежи с contract_id,
не имеющие сверки со счетами семьи. reconciled_invoice_ids сознательно
не используется — поле историко-накопительное и возвращает лишнее.

Контрагент — юрлицо, бренд — отдельным полем brand_id (та же модель, что на
счетах и заказах в модуле мультибрендов). Договор действует с подписания и
пролонгируется автоматически, пока не расторгнут: полей срока действия и
статуса «истёк» нет. Цветная точка (progress_status) — про документ: действует /
нет оригинала / не подписан / не действует / в работе; считается из статуса и
скана, но правится вручную. Ключи — словарь платформы, иначе штатный виджет
не красит. Деньги показывает отдельный бейдж оплаты.
"""
from collections import defaultdict
import re
from datetime import date

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

DEFAULT_MASK = "{n}-{code}-{mm}-{yyyy}"

# Строка 8 счёта-фактуры / атрибут ИдГосКон формата ФНС 5.03: идентификатор
# длиной от 20 до 25 символов (ИГК). Та же граница стоит в сборщике XML
# (alphapi_edi_diadoc); здесь она ловит ошибку при вводе договора.
GOV_IDENT_MIN_LEN = 20
GOV_IDENT_MAX_LEN = 25

INVOICE_TYPES = {
    "out": ("out_invoice", "out_refund"),
    "in": ("in_invoice", "in_refund"),
}


def _brand_members(partner):
    """Юрлица-участники группы, если partner — бренд-карточка.

    Поле company_group_member_ids приходит из OCA base_partner_company_group;
    если модуль недоступен — тихо считаем, что брендов нет.
    """
    if not partner or "company_group_member_ids" not in partner._fields:
        return partner.browse() if partner is not None else partner
    return partner.company_group_member_ids


def _brand_payers(brand):
    """Юрлица, которые платят под этим брендом (обратная сторона к брендам).

    Из необязательного модуля мультибрендов — brand_payer_ids, из OCA —
    company_group_member_ids.
    """
    if not brand:
        return brand
    payers = brand.browse()
    if "brand_payer_ids" in brand._fields:
        payers |= brand.brand_payer_ids
    if "company_group_member_ids" in brand._fields:
        payers |= brand.company_group_member_ids
    return payers


def _effective_brands(partner):
    """Бренды юрлица — тем же правилом, что на счетах и заказах.

    Метод _alphapi_effective_brands даёт необязательный модуль мультибрендов
    (brand_ids, при пустом — company_group_id); без него откатываемся на OCA
    company_group_id.
    """
    if not partner:
        return partner
    if hasattr(partner, "_alphapi_effective_brands"):
        return partner._alphapi_effective_brands()
    if "company_group_id" in partner._fields and partner.company_group_id:
        return partner.company_group_id
    return partner.browse()


class AlphapiContract(models.Model):
    _name = "alphapi.contract"
    _description = "Договор"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "number_period desc, number_seq desc, id desc"

    active = fields.Boolean(default=True)
    name = fields.Char(
        string="Номер",
        copy=False,
        default="Новый",
        tracking=True,
        help="Присваивается автоматически при создании по маске вида договора, "
        "но номер можно поправить вручную. Счётчик продолжит с наибольшего "
        "номера года. Пропуски в нумерации допустимы, повторы — нет.",
    )
    number_seq = fields.Integer(
        string="№",
        compute="_compute_number_seq",
        store=True,
        index=True,
        help="Числовая часть номера — для правильной сортировки "
        "(строковый номер сортируется по алфавиту: 1, 10, 100, 11…).",
    )
    number_period = fields.Char(
        string="Месяц номера",
        compute="_compute_number_period",
        store=True,
        index=True,
        help="Период «ГГГГ-ММ» из самого номера («122-П-08-2026» → 2026-08); "
        "если месяца в номере нет — из даты подписания. По нему идут порядок "
        "реестра и колонки канбана.",
    )
    direction = fields.Selection(
        [("out", "Исходящий"), ("in", "Входящий")],
        string="Направление",
        required=True,
        default="out",
        index=True,
        tracking=True,
    )
    type_id = fields.Many2one(
        "alphapi.contract.type",
        string="Вид договора",
        tracking=True,
    )
    type_code = fields.Char(related="type_id.code", string="Код вида")
    # Ключи — словарь платформы (project.update.STATUS_COLOR), потому что
    # штатные виджеты status_with_color / project_state_selection красят точку
    # ПО ЗНАЧЕНИЮ ключа; свои ключи оставляют её бесцветной. Подписи наши.
    progress_status = fields.Selection(
        [
            ("on_track", "Действует"),
            ("at_risk", "Нет оригинала"),
            ("off_track", "Не подписан"),
            ("on_hold", "Не действует"),
            ("to_define", "В работе"),
        ],
        string="Состояние",
        default="to_define",
        compute="_compute_progress_status",
        store=True,
        readonly=False,
        required=True,
        index=True,
        tracking=True,
        help="Цветная точка на карточке — про документ, а не про деньги "
        "(деньги показывает бейдж оплаты). Ставится сама по статусу и "
        "наличию скана, но её можно перебить вручную — например, когда "
        "договор подписан в ЭДО и скана не будет. Названия настраиваются: "
        "Договоры → Настройка → Значения цветов.",
    )
    progress_color = fields.Integer(compute="_compute_progress_color")
    priority = fields.Selection(
        [("0", "Обычный"), ("1", "Низкий"), ("2", "Средний"), ("3", "Высокий")],
        string="Приоритет",
        default="0",
        index=True,
        help="Три звезды на карточке.",
    )
    partner_id = fields.Many2one(
        "res.partner",
        string="Контрагент",
        index=True,
        tracking=True,
        help="Только юридическое лицо (карточка с ИНН). При выборе бренд-карточки "
        "подставляется юрлицо бренда, а бренд запоминается в поле «Бренд». "
        "В черновике можно оставить пустым, для остальных статусов "
        "контрагент обязателен.",
    )
    brand_id = fields.Many2one(
        "res.partner",
        string="Бренд",
        index=True,
        copy=False,
        compute="_compute_brand_id",
        store=True,
        readonly=False,
        tracking=True,
        domain="[('id', 'in', brand_allowed_ids)]",
        help="Под каким брендом заключён договор — как на счетах и заказах. "
        "Подставляется автоматически, если у юрлица один бренд; при "
        "нескольких выбирается вручную.",
    )
    brand_allowed_ids = fields.Many2many(
        "res.partner",
        compute="_compute_brand_allowed_ids",
        string="Доступные бренды",
        help="Служебное поле: ограничивает выбор бренда брендами контрагента.",
    )
    brand_enabled = fields.Boolean(
        string="Бренды включены",
        compute="_compute_brand_enabled",
        help="Служебное поле: в базе есть механизм брендов (группы компаний OCA "
        "или модуль мультибрендов). Без него поле «Бренд» не показывается.",
    )
    partner_allowed_ids = fields.Many2many(
        "res.partner",
        compute="_compute_partner_allowed_ids",
        string="Юрлица бренда",
        help="Служебное поле: когда бренд выбран, список контрагентов сужается "
        "до его юридических лиц.",
    )
    counterparty_number = fields.Char(
        string="№ контрагента",
        help="Номер договора в нумерации контрагента (актуально входящим).",
    )
    counterparty_date = fields.Date(string="Дата контрагента")
    is_gov_contract = fields.Boolean(
        string="Госконтракт",
        tracking=True,
        help="Договор с идентификатором государственного контракта. Номер и "
        "дата контрагента печатаются в строке 8 счёта-фактуры и УПД и уходят "
        "в ЭДО (ИдГосКон). Ставить, когда заказчик требует заполнить строку 8 — "
        "например, госкорпорации. Нужен номер контрагента; если нет даты "
        "контрагента — берётся дата подписания. Формат ФНС принимает "
        "идентификатор длиной от 20 до 25 символов, карточка это проверяет.",
    )
    parent_id = fields.Many2one(
        "alphapi.contract",
        string="Основной договор",
        index=True,
        ondelete="restrict",
        domain=[("parent_id", "=", False)],
        help="Заполнено — значит эта запись является допсоглашением/приложением.",
    )
    child_ids = fields.One2many("alphapi.contract", "parent_id", string="Допсоглашения")
    is_addendum = fields.Boolean(
        string="Допсоглашение", compute="_compute_is_addendum", store=True
    )
    state = fields.Selection(
        [
            ("draft", "Черновик"),
            ("negotiation", "На согласовании"),
            ("signed", "Подписан"),
            ("terminated", "Расторгнут"),
        ],
        string="Статус",
        default="draft",
        required=True,
        index=True,
        tracking=True,
        help="Договор действует с подписания и пролонгируется автоматически, "
        "пока не расторгнут — отдельного статуса «истёк» нет.",
    )
    date_signed = fields.Date(string="Дата подписания", tracking=True)
    date_terminated = fields.Date(string="Дата расторжения", tracking=True)
    draft_file = fields.Binary(string="Проект договора", attachment=True)
    draft_filename = fields.Char(string="Имя файла проекта")
    scan_file = fields.Binary(string="Скан подписанного", attachment=True)
    scan_filename = fields.Char(string="Имя файла скана")
    has_scan = fields.Boolean(
        string="Скан загружен", compute="_compute_has_scan", store=True
    )
    event_id = fields.Many2one(
        "event.event",
        string="Событие",
        index=True,
        tracking=True,
        help="Основное событие, к которому относится договор (спонсорство/участие "
        "в конференции). У события может быть много договоров. Смарткнопка "
        "«События» показывает также события привязанных заказов.",
    )
    user_id = fields.Many2one(
        "res.users",
        string="Ответственный",
        default=lambda self: self.env.user,
        tracking=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Компания", default=lambda self: self.env.company
    )
    currency_id = fields.Many2one(
        "res.currency",
        string="Валюта",
        default=lambda self: self.env.company.currency_id,
    )
    amount_own = fields.Monetary(
        string="Сумма договора",
        currency_field="currency_id",
        tracking=True,
        help="Сумма самого документа (без допсоглашений).",
    )
    is_frame = fields.Boolean(
        string="Рамочный (сумма не фиксирована)",
        help="Статус оплаты считается от выставленного, а не от суммы договора.",
    )
    description = fields.Text(string="Предмет договора")

    amount_agreed = fields.Monetary(
        string="Сумма с допсоглашениями",
        compute="_compute_amounts",
        currency_field="currency_id",
    )
    amount_invoiced = fields.Monetary(
        string="Выставлено",
        compute="_compute_amounts",
        currency_field="currency_id",
    )
    amount_paid = fields.Monetary(
        string="Оплачено",
        compute="_compute_amounts",
        currency_field="currency_id",
    )
    amount_residual = fields.Monetary(
        string="Остаток",
        compute="_compute_amounts",
        currency_field="currency_id",
    )
    payment_status = fields.Selection(
        [
            ("unpaid", "Не оплачен"),
            ("partial", "Частично"),
            ("paid", "Оплачен"),
            ("overpaid", "Переплата"),
        ],
        string="Оплата",
        compute="_compute_amounts",
        search="_search_payment_status",
    )

    sale_order_count = fields.Integer(compute="_compute_doc_counts")
    purchase_order_count = fields.Integer(compute="_compute_doc_counts")
    invoice_count = fields.Integer(compute="_compute_doc_counts")
    payment_count = fields.Integer(compute="_compute_doc_counts")
    event_count = fields.Integer(compute="_compute_doc_counts")
    addendum_count = fields.Integer(compute="_compute_doc_counts")

    # ------------------------------------------------------------------
    # Интеграция со сторонней темой интерфейса
    # ------------------------------------------------------------------
    @api.model
    def _setup_sidebar_icon(self):
        """Иконка пункта «Договоры» в сайдбаре сторонней темы интерфейса.

        Глиф и цвет тема берёт из ir.module.module.icon_class/icon_color
        (заполняются из ключей манифеста при update_list), но ТОЛЬКО когда
        icon_class на самом ir.ui.menu пуст: заполненное меню-поле
        перекрывает модульную ветку и рисует глиф без цвета (белым).
        Поэтому чистим своё раннее значение 16.0.1.0.5 и следим, чтобы
        меню-поле оставалось пустым. Вызывается из data/theme_icon.xml.
        """
        menu = self.env.ref(
            "alphapi_contract.menu_contract_root", raise_if_not_found=False
        )
        Menu = self.env["ir.ui.menu"]
        if menu and "icon_class" in Menu._fields and menu.icon_class == "ri-draft-line":
            menu.icon_class = False

    # ------------------------------------------------------------------
    # Нумерация
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("name") or vals["name"] in ("/", "Новый"):
                vals["name"] = self._generate_number(vals)
        records = super().create(vals_list)
        for rec in records:
            rec._pull_counter_up()
        return records

    def write(self, vals):
        res = super().write(vals)
        if vals.get("name"):
            for rec in self:
                rec._pull_counter_up()
        return res

    @api.model
    def _generate_number(self, vals):
        direction = vals.get("direction") or self.env.context.get(
            "default_direction", "out"
        )
        number = self.env["ir.sequence"].next_by_code(
            "alphapi.contract.%s" % direction
        )
        if not number:
            raise UserError(
                _(
                    "Не найден счётчик номеров договоров (%s). "
                    "Переустановите модуль договоров (alphapi_contract) или заведите "
                    "последовательность с кодом alphapi.contract.%s в "
                    "Настройки → Технические → Последовательности."
                )
                % (direction, direction)
            )
        ctype = (
            self.env["alphapi.contract.type"].browse(vals["type_id"])
            if vals.get("type_id")
            else self.env["alphapi.contract.type"]
        )
        mask = (ctype and ctype.number_mask) or DEFAULT_MASK
        today = fields.Date.context_today(self)
        try:
            name = mask.format(
                n=number,
                code=ctype.code or "",
                mm="%02d" % today.month,
                yyyy="%d" % today.year,
                yy="%02d" % (today.year % 100),
            )
        except (KeyError, IndexError, ValueError):
            raise UserError(
                _(
                    "Маска номера «%s» у вида «%s» содержит неизвестный плейсхолдер. "
                    "Допустимы: {n}, {code}, {mm}, {yyyy}, {yy}. "
                    "Поправьте маску в Договоры → Настройка → Виды договоров."
                )
                % (mask, ctype.display_name)
            )
        # вид без кода: «110--08-2026» → «110-08-2026»
        name = name.replace("--", "-")
        # счётчик мог съехать (пересозданный годовой диапазон стартует с 1) —
        # тогда продолжаем от наибольшего номера года в реестре
        if self.search_count([("direction", "=", direction), ("name", "=", name)]):
            top = self.search(
                [("direction", "=", direction),
                 ("name", "like", "-%d" % today.year)],
                order="number_seq desc", limit=1)
            next_n = (top.number_seq or 0) + 1
            name = mask.format(
                n=next_n,
                code=ctype.code or "",
                mm="%02d" % today.month,
                yyyy="%d" % today.year,
                yy="%02d" % (today.year % 100),
            ).replace("--", "-")
        return name

    def _pull_counter_up(self):
        """Подтянуть годовой счётчик, если номер записи опережает его.

        Ручной номер (или самолечение выше) не двигает ir.sequence сам по
        себе — без подтяжки следующий автономер повторил бы занятый.
        Пропуски в нумерации допустимы: счётчик только растёт, дыры не
        заполняются.
        """
        self.ensure_one()
        m = re.match(r"\s*(\d+)", self.name or "")
        y = re.search(r"(\d{4})\s*$", self.name or "")
        if not m or not y:
            return
        n, year = int(m.group(1)), int(y.group(1))
        seq = self.env["ir.sequence"].sudo().search(
            [("code", "=", "alphapi.contract.%s" % self.direction)], limit=1)
        if not seq:
            return
        if seq.use_date_range:
            rng = self.env["ir.sequence.date_range"].sudo().search(
                [("sequence_id", "=", seq.id),
                 ("date_from", "<=", "%d-12-31" % year),
                 ("date_to", ">=", "%d-01-01" % year)], limit=1)
            if not rng:
                self.env["ir.sequence.date_range"].sudo().create({
                    "sequence_id": seq.id,
                    "date_from": "%d-01-01" % year,
                    "date_to": "%d-12-31" % year,
                    "number_next": n + 1,
                })
            elif rng.number_next_actual <= n:
                rng.number_next_actual = n + 1
        elif seq.number_next_actual <= n:
            seq.number_next_actual = n + 1

    @api.constrains("name", "direction")
    def _check_number_unique(self):
        for rec in self:
            if not rec.name or rec.name in ("/", "Новый"):
                continue
            clash = self.with_context(active_test=False).search(
                [("direction", "=", rec.direction),
                 ("name", "=", rec.name), ("id", "!=", rec.id)], limit=1)
            if clash:
                raise ValidationError(
                    _(
                        "Номер «%s» уже занят договором с контрагентом «%s». "
                        "Пропуски в нумерации допустимы, повторы — нет: "
                        "укажите другой номер."
                    )
                    % (rec.name, clash.partner_id.display_name or _("без контрагента"))
                )

    # ------------------------------------------------------------------
    # Вычисления
    # ------------------------------------------------------------------
    @api.depends("name")
    def _compute_number_seq(self):
        for rec in self:
            m = re.match(r"\s*(\d+)", rec.name or "")
            rec.number_seq = int(m.group(1)) if m else 0

    @api.depends("name", "date_signed")
    def _compute_number_period(self):
        for rec in self:
            m = re.search(r"(\d{2})-(\d{4})\s*$", rec.name or "")
            if m:
                rec.number_period = "%s-%s" % (m.group(2), m.group(1))
            elif rec.date_signed:
                rec.number_period = rec.date_signed.strftime("%Y-%m")
            else:
                rec.number_period = False

    @api.depends("parent_id")
    def _compute_is_addendum(self):
        for rec in self:
            rec.is_addendum = bool(rec.parent_id)

    @api.depends()
    def _compute_brand_enabled(self):
        """Есть ли в базе механизм брендов — зависит только от состава полей
        модели res.partner, поэтому без @api.depends-аргументов."""
        Partner = self.env["res.partner"]
        enabled = (
            "company_group_id" in Partner._fields
            or hasattr(Partner, "_alphapi_effective_brands")
        )
        for rec in self:
            rec.brand_enabled = enabled

    @api.model
    def _all_brands(self):
        """Все бренд-карточки: у которых есть участники группы компаний.

        Список для поля «Бренд», пока контрагент не выбран. Без поля
        company_group_member_ids (нет модуля OCA) брендов нет.
        """
        Partner = self.env["res.partner"]
        if "company_group_member_ids" not in Partner._fields:
            return Partner.browse()
        return Partner.search([("company_group_member_ids", "!=", False)])

    @api.depends("partner_id")
    def _compute_brand_allowed_ids(self):
        all_brands = None
        for rec in self:
            if rec.partner_id:
                rec.brand_allowed_ids = _effective_brands(rec.partner_id)
                continue
            # контрагента нет — можно взять любой бренд (поиск один на набор)
            if all_brands is None:
                all_brands = self._all_brands()
            rec.brand_allowed_ids = all_brands

    @api.depends("brand_id")
    def _compute_partner_allowed_ids(self):
        for rec in self:
            rec.partner_allowed_ids = _brand_payers(rec.brand_id) \
                if rec.brand_id else rec.env["res.partner"]

    @api.depends("partner_id")
    def _compute_brand_id(self):
        """Пересчитывается только при смене контрагента — ручной выбор сохраняется."""
        for rec in self:
            if not rec.partner_id:
                # контрагент ещё не выбран: бренд мог быть задан вручную
                # (или подставлен из бренд-карточки) — не затираем
                rec.brand_id = rec.brand_id
                continue
            brands = _effective_brands(rec.partner_id)
            if len(brands) == 1:
                rec.brand_id = brands
            elif rec.brand_id not in brands:
                rec.brand_id = False

    @api.depends("scan_file")
    def _compute_has_scan(self):
        for rec in self:
            rec.has_scan = bool(rec.scan_file)

    def _gov_contract_ident_text(self):
        """Идентификатор госконтракта для строки 8 счёта-фактуры и УПД.

        «00/12345-Д от 15.04.2026»: номер — только в нумерации контрагента,
        дата — контрагента (пусто — дата подписания; нет и её — только номер).
        Наш номер реестра («145-К-10-2026») подстановкой не служит: вместе с
        датой он даёт 27–28 символов, а формат ФНС 5.03 (атрибут ИдГосКон)
        принимает 20–25 — выгрузка в Диадок остановилась бы на каждом таком
        договоре. Без «№» в начале: ярлык строки 8 в бланке уже заканчивается
        двоеточием, а в XML идёт голый идентификатор. Пробелы внутри схлопнуты
        так же, как в сборщике XML, чтобы бумага и ЭДО не разошлись. Признак
        «Госконтракт» не стоит, номера контрагента нет или договора нет —
        пустая строка: шаблоны и сборщик XML проверяют именно на пустоту.
        """
        if not self:
            return ""
        self.ensure_one()
        if not self.is_gov_contract:
            return ""
        number = " ".join((self.counterparty_number or "").split())
        if not number:
            return ""
        day = self.counterparty_date or self.date_signed
        if day:
            return "%s от %s" % (number, day.strftime("%d.%m.%Y"))
        return number

    @api.constrains("is_gov_contract", "counterparty_number",
                    "counterparty_date", "date_signed")
    def _check_gov_contract_ident(self):
        """Признак «Госконтракт» ставится только с годным идентификатором.

        Ошибка всплывает при вводе договора, а не в момент отправки документа
        заказчику: сборщик XML УПД (alphapi_edi_diadoc) с тем же ограничением
        длины останавливает выгрузку, и бухгалтер узнал бы о проблеме позже всех.
        """
        for rec in self:
            if not rec.is_gov_contract:
                continue
            ident = rec._gov_contract_ident_text()
            if not ident:
                raise ValidationError(_(
                    "Признак «Госконтракт» на договоре «%s» требует заполненного "
                    "поля «№ контрагента»: именно он печатается в строке 8 "
                    "счёта-фактуры и УПД.") % rec.display_name)
            if not GOV_IDENT_MIN_LEN <= len(ident) <= GOV_IDENT_MAX_LEN:
                raise ValidationError(_(
                    "Идентификатор госконтракта по договору «%(contract)s» — "
                    "«%(ident)s» (%(length)s симв.). Формат ФНС принимает от "
                    "%(min)s до %(max)s символов, иначе выгрузка УПД в Диадок "
                    "остановится. Поправьте «№ контрагента» или «Дату контрагента», "
                    "либо снимите признак «Госконтракт» — тогда строка 8 уйдёт "
                    "пустой.") % {
                        "contract": rec.display_name, "ident": ident,
                        "length": len(ident), "min": GOV_IDENT_MIN_LEN,
                        "max": GOV_IDENT_MAX_LEN})

    def _family(self):
        """Договор + его допсоглашения.

        Глубина не больше двух: у родителя допсоглашения domain требует
        parent_id = False, так что цепочек «допсоглашение к допсоглашению» нет.
        Берём через child_ids, а не поиском child_of, — one2many на всём наборе
        подтягивается одним запросом, а поиск бил бы по запросу на запись.
        На несохранённой записи (NewId в onchange) семья — она сама.
        """
        self.ensure_one()
        if not self.id:
            return self
        return self | self.child_ids

    def _family_moves(self):
        """Проведённые счета семьи договора (по направлению)."""
        self.ensure_one()
        return self.env["account.move"].search(
            [
                ("contract_id", "in", self._family().ids),
                ("state", "=", "posted"),
                ("move_type", "in", INVOICE_TYPES[self.direction]),
            ]
        )

    # Результат зависит от прав пользователя (без права на платежи авансы не
    # учитываются), поэтому кэш — отдельный на пользователя: иначе в одной
    # транзакции первый прочитавший определил бы суммы для остальных.
    @api.depends("amount_own", "is_frame", "child_ids.amount_own", "currency_id")
    @api.depends_context("uid")
    def _compute_amounts(self):
        """Считается пачкой: счета и платежи всех договоров набора берутся
        двумя запросами, а не пятью на каждую запись. Отбор по статусу оплаты
        перебирает весь реестр, поэтому на записи здесь запросов быть не должно.

        Права не повышаются: у кого нет права читать счета или платежи (продавец
        или закупщик без группы счетов), эти документы считаются пустым набором —
        «выставлено» и «оплачено по счетам» остаются точными при доступе к счетам,
        а авансы без сверки пропадают.
        """
        families = {rec.id: rec._family() for rec in self}
        family_ids = list({i for fam in families.values() for i in fam.ids})

        moves_by_contract = defaultdict(lambda: self.env["account.move"])
        payments_by_contract = defaultdict(lambda: self.env["account.payment"])
        # проводки платежа читаются через account.move и account.move.line,
        # поэтому аванс считается, только когда доступны все три модели
        can_moves = self._can_read_model("account.move")
        can_payments = (
            can_moves
            and self._can_read_model("account.payment")
            and self._can_read_model("account.move.line")
        )
        if family_ids and can_moves:
            all_types = INVOICE_TYPES["out"] + INVOICE_TYPES["in"]
            for move in self.env["account.move"].search([
                ("contract_id", "in", family_ids),
                ("state", "=", "posted"),
                ("move_type", "in", all_types),
            ]):
                moves_by_contract[move.contract_id.id] |= move
        if family_ids and can_payments:
            for payment in self.env["account.payment"].search([
                ("contract_id", "in", family_ids), ("state", "=", "posted"),
            ]):
                payments_by_contract[payment.contract_id.id] |= payment

        for rec in self:
            family = families[rec.id]
            rec.amount_agreed = sum(family.mapped("amount_own"))

            moves = self.env["account.move"]
            payments = self.env["account.payment"]
            for cid in family.ids:
                moves |= moves_by_contract[cid]
                payments |= payments_by_contract[cid]
            moves = moves.filtered(
                lambda m: m.move_type in INVOICE_TYPES[rec.direction])

            invoiced = paid = 0.0
            for move in moves:
                sign = -1.0 if move.move_type.endswith("refund") else 1.0
                invoiced += sign * move.amount_total
                paid += sign * (move.amount_total - move.amount_residual)

            # Авансы: проведённые платежи договора без сверки со счетами семьи.
            for payment in payments:
                lines = payment.move_id.line_ids
                matched_moves = (
                    lines.mapped("matched_debit_ids.debit_move_id.move_id")
                    | lines.mapped("matched_credit_ids.credit_move_id.move_id")
                )
                if matched_moves & moves:
                    continue  # уже учтён через amount_residual счёта
                paid += payment.amount

            rec.amount_invoiced = invoiced
            rec.amount_paid = paid

            base = rec.amount_invoiced if rec.is_frame else rec.amount_agreed
            rec.amount_residual = base - paid

            rounding = rec.currency_id.rounding or 0.01
            if paid < rounding:
                rec.payment_status = "unpaid"
            elif paid < base - rounding:
                rec.payment_status = "partial"
            elif paid <= base + rounding:
                rec.payment_status = "paid"
            else:
                rec.payment_status = "overpaid"

    def _search_payment_status(self, operator, value):
        if operator not in ("=", "!=", "in", "not in"):
            raise UserError(_("Фильтр по статусу оплаты поддерживает только точное сравнение."))
        wanted = value if isinstance(value, (list, tuple)) else [value]
        negate = operator in ("!=", "not in")
        matched = self.search([]).filtered(
            lambda r: (r.payment_status in wanted) != negate
        )
        return [("id", "in", matched.ids)]

    # Копия project.update.STATUS_COLOR — те же числа, что платформа отдаёт
    # виджету через color_field (зелёный / оранжевый / красный / голубой).
    STATUS_COLOR = {
        "on_track": 20, "at_risk": 2, "off_track": 23, "on_hold": 4,
        "to_define": 0, False: 0,
    }
    STATUS_LABEL_DEFAULTS = {
        "on_track": "Действует",
        "at_risk": "Нет оригинала",
        "off_track": "Не подписан",
        "on_hold": "Не действует",
        "to_define": "В работе",
    }

    @api.depends("state", "has_scan")
    def _compute_progress_status(self):
        """Состояние документа. Ручной выбор держится до смены статуса/скана."""
        for rec in self:
            if rec.state == "terminated":
                rec.progress_status = "on_hold"          # 🔵 не действует
            elif rec.state == "draft":
                rec.progress_status = "to_define"        # ⚪ в работе
            elif rec.state == "negotiation":
                rec.progress_status = "off_track"        # 🔴 не подписан
            elif rec.has_scan:
                rec.progress_status = "on_track"         # 🟢 действует
            else:
                rec.progress_status = "at_risk"          # 🟡 нет оригинала

    @api.depends("progress_status")
    def _compute_progress_color(self):
        for rec in self:
            rec.progress_color = self.STATUS_COLOR[rec.progress_status]

    @api.model
    def _status_labels(self):
        get_param = self.env["ir.config_parameter"].sudo().get_param
        return {
            key: get_param("alphapi_contract.status_%s" % key) or default
            for key, default in self.STATUS_LABEL_DEFAULTS.items()
        }

    @api.model
    def fields_get(self, allfields=None, attributes=None):
        """Подписи состояний — настраиваемые (Настройка → Значения цветов)."""
        res = super().fields_get(allfields, attributes)
        field = res.get("progress_status")
        if field and field.get("selection"):
            labels = self._status_labels()
            field["selection"] = [
                (key, labels.get(key, label)) for key, label in field["selection"]
            ]
        return res

    def _can_read_model(self, model_name):
        """Есть ли у текущего пользователя право читать модель.

        С 16.0.2.7.0 реестр открывает и бухгалтерия (меню «Финансы →
        Покупатели → Договоры»), а у бухгалтера может не быть прав на закупки
        или события. Счётчики смарт-кнопок иначе падали бы ошибкой доступа
        при открытии карточки; для недоступной модели счётчик просто 0.
        """
        return self.env[model_name].check_access_rights("read", raise_exception=False)

    def _related_events(self):
        """События договора: своё event_id + события привязанных заказов +
        события с обратной ссылкой contract_id (заказные 1:1).

        Событие заказа — поле event_id самого заказа (сторонняя сборка); в чистой
        Odoo 16 его нет, там событие есть у строки заказа (event_sale). Нет ни
        того ни другого — заказы событий не дают.
        """
        self.ensure_one()
        family_ids = self._family().ids
        events = self.event_id
        if self._can_read_model("sale.order"):
            Order = self.env["sale.order"]
            orders = Order.search([("contract_id", "in", family_ids)])
            if "event_id" in Order._fields:
                events |= orders.mapped("event_id")
            elif "event_id" in self.env["sale.order.line"]._fields:
                events |= orders.mapped("order_line.event_id")
        if self._can_read_model("event.event"):
            events |= self.env["event.event"].search([("contract_id", "in", family_ids)])
        return events

    def _compute_doc_counts(self):
        def count(model_name, domain):
            if not self._can_read_model(model_name):
                return 0
            return self.env[model_name].search_count(domain)

        for rec in self:
            family_ids = rec._family().ids
            domain = [("contract_id", "in", family_ids)]
            rec.sale_order_count = count("sale.order", domain)
            rec.purchase_order_count = count("purchase.order", domain)
            rec.invoice_count = count(
                "account.move",
                domain + [("move_type", "in", INVOICE_TYPES[rec.direction])],
            )
            rec.payment_count = count("account.payment", domain)
            rec.event_count = len(rec._related_events())
            rec.addendum_count = len(rec._family()) - 1

    # ------------------------------------------------------------------
    # Ограничения и onchange
    # ------------------------------------------------------------------
    @api.constrains("parent_id")
    def _check_parent_recursion(self):
        if not self._check_recursion():
            raise ValidationError(
                _("Допсоглашение не может ссылаться само на себя по цепочке.")
            )

    @api.onchange("parent_id")
    def _onchange_parent(self):
        if self.parent_id:
            self.direction = self.parent_id.direction
            self.partner_id = self.parent_id.partner_id
            self.brand_id = self.parent_id.brand_id
            self.currency_id = self.parent_id.currency_id
            if not self.type_id:
                self.type_id = self.parent_id.type_id

    @api.onchange("brand_id")
    def _onchange_brand_pick_payer(self):
        """Выбрали бренд напрямую — если юрлицо у него одно, подставим сразу."""
        if self.brand_id and not self.partner_id:
            payers = _brand_payers(self.brand_id)
            if len(payers) == 1:
                self.partner_id = payers

    @api.onchange("partner_id")
    def _onchange_partner_brand(self):
        partner = self.partner_id
        if not partner:
            return
        members = _brand_members(partner)
        if members:
            brand_name = partner.name
            # бренд запоминаем в любом случае — он и есть выбор пользователя
            self.brand_id = partner
            if len(members) == 1:
                self.partner_id = members
                return {
                    "warning": {
                        "title": _("Контрагент — это бренд"),
                        "message": _(
                            "«%s» — это бренд, у него нет собственных реквизитов. "
                            "Подставили юридическое лицо «%s», бренд сохранён в "
                            "поле «Бренд». Если договор с другим юрлицом — "
                            "выберите его вручную."
                        )
                        % (brand_name, members.name),
                    }
                }
            # юрлиц несколько: не гадаем за пользователя, но и не бросаем его —
            # бренд уже в поле, а список контрагентов сузился до его юрлиц
            self.partner_id = False
            names = ", ".join(members.mapped("name"))
            return {
                "warning": {
                    "title": _("Контрагент — это бренд"),
                    "message": _(
                        "«%s» — это бренд, под ним %s юрлица: %s. Бренд записан "
                        "в поле «Бренд», а в «Контрагенте» теперь только эти "
                        "юрлица — выберите, с кем заключаете договор."
                    )
                    % (brand_name, len(members), names),
                }
            }
        if partner.is_company and not (partner.vat or "").strip():
            return {
                "warning": {
                    "title": _("У карточки нет ИНН"),
                    "message": _(
                        "У «%s» не заполнен ИНН. Договор заключается с "
                        "юридическим лицом — проверьте, что выбрана карточка "
                        "юрлица, а не бренда или подразделения."
                    )
                    % partner.name,
                }
            }

    # Odoo подписывает месячные группы через babel: «марта 2026» (родительный).
    # Для колонок канбана нужен именительный — правим подпись в read_group.
    _MONTH_NOMINATIVE = {
        "января": "Январь", "февраля": "Февраль", "марта": "Март",
        "апреля": "Апрель", "мая": "Май", "июня": "Июнь", "июля": "Июль",
        "августа": "Август", "сентября": "Сентябрь", "октября": "Октябрь",
        "ноября": "Ноябрь", "декабря": "Декабрь",
    }
    _MONTH_BY_NUM = {
        "01": "Январь", "02": "Февраль", "03": "Март", "04": "Апрель",
        "05": "Май", "06": "Июнь", "07": "Июль", "08": "Август",
        "09": "Сентябрь", "10": "Октябрь", "11": "Ноябрь", "12": "Декабрь",
    }

    @api.model
    def _period_label(self, value, this_year):
        """«2026-08» → «Август» (текущий год) / «Август 2025» (прошлый)."""
        m = re.fullmatch(r"(\d{4})-(\d{2})", value or "")
        nom = m and self._MONTH_BY_NUM.get(m.group(2))
        if not nom:
            return value
        return nom if m.group(1) == this_year else "%s %s" % (nom, m.group(1))

    @api.model
    def read_group(self, domain, fields, groupby, offset=0, limit=None,
                   orderby=False, lazy=True):
        res = super().read_group(domain, fields, groupby, offset=offset,
                                 limit=limit, orderby=orderby, lazy=lazy)
        # NB: параметр `fields` перекрывает модуль odoo.fields — берём дату
        # из datetime, а не из fields.Date.
        this_year = str(date.today().year)
        for group in res:
            for key, label in list(group.items()):
                if not isinstance(label, str):
                    continue
                if key == "number_period":
                    group[key] = self._period_label(label, this_year)
                    continue
                if not key.endswith(":month"):
                    continue
                head, _, rest = label.partition(" ")
                nom = self._MONTH_NOMINATIVE.get(head.lower())
                if not nom:
                    continue
                # текущий год не пишем — он и так в фильтре; прошлые годы
                # оставляем подписанными, чтобы колонки не путались
                group[key] = nom if rest.strip() == this_year else \
                    ("%s %s" % (nom, rest)).strip()
        return res

    @api.model
    def read_progress_bar(self, domain, group_by, progress_bar):
        """Прогресс-бары канбана матчатся к колонкам по значению группы —
        подписи периодов переименовываем той же функцией, что в read_group."""
        res = super().read_progress_bar(domain, group_by, progress_bar)
        if group_by == "number_period":
            this_year = str(date.today().year)
            res = {self._period_label(k, this_year): v for k, v in res.items()}
        return res

    # ------------------------------------------------------------------
    # Статусы
    # ------------------------------------------------------------------
    def action_to_negotiation(self):
        self.write({"state": "negotiation"})

    def action_sign(self):
        for rec in self:
            vals = {"state": "signed"}
            if not rec.date_signed:
                vals["date_signed"] = fields.Date.context_today(rec)
            rec.write(vals)

    def action_terminate(self):
        for rec in self:
            rec.write({
                "state": "terminated",
                "date_terminated": rec.date_terminated
                or fields.Date.context_today(rec),
            })

    def action_back_to_draft(self):
        self.write({"state": "draft", "date_terminated": False})

    # ------------------------------------------------------------------
    # Смарткнопки
    # ------------------------------------------------------------------
    def _action_open_linked(self, res_model, name, extra_domain=None, extra_context=None):
        self.ensure_one()
        domain = [("contract_id", "in", self._family().ids)]
        if extra_domain:
            domain += extra_domain
        context = {"default_contract_id": self.id}
        if extra_context:
            context.update(extra_context)
        return {
            "type": "ir.actions.act_window",
            "res_model": res_model,
            "name": name,
            "view_mode": "tree,form",
            "domain": domain,
            "context": context,
        }

    def action_filter_payment_status(self):
        """Клик по бейджу оплаты на карточке — реестр с тем же статусом.

        Штатный путь без JS: элемент <a type="object"> в канбане — это
        ViewButton, а тег «a» вдобавок гасит открытие карточки
        (CANCEL_GLOBAL_CLICK в kanban_record.js).
        """
        self.ensure_one()
        labels = dict(
            self._fields["payment_status"]._description_selection(self.env)
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("Договоры: %s") % labels.get(self.payment_status, ""),
            "res_model": "alphapi.contract",
            "view_mode": "kanban,tree,form",
            "domain": [
                ("direction", "=", self.direction),
                ("payment_status", "=", self.payment_status),
            ],
            "context": {"default_direction": self.direction},
        }

    def action_view_sale_orders(self):
        return self._action_open_linked("sale.order", _("Заказы по договору"))

    def action_view_purchase_orders(self):
        return self._action_open_linked("purchase.order", _("Закупки по договору"))

    def action_view_invoices(self):
        move_types = list(INVOICE_TYPES[self.direction])
        return self._action_open_linked(
            "account.move",
            _("Счета по договору"),
            extra_domain=[("move_type", "in", move_types)],
            extra_context={
                "default_move_type": move_types[0],
                "default_partner_id": self.partner_id.id,
            },
        )

    def action_view_payments(self):
        return self._action_open_linked("account.payment", _("Платежи по договору"))

    def action_view_events(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "event.event",
            "name": _("События по договору"),
            "view_mode": "tree,form",
            "domain": [("id", "in", self._related_events().ids)],
        }

    def action_view_addenda(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "alphapi.contract",
            "name": _("Допсоглашения"),
            "view_mode": "tree,form",
            "domain": [("id", "child_of", self.id), ("id", "!=", self.id)],
            "context": {
                "default_parent_id": self.id,
                "default_direction": self.direction,
                "default_partner_id": self.partner_id.id,
                "default_brand_id": self.brand_id.id,
                "default_type_id": self.type_id.id,
            },
        }
