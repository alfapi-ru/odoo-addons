# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
import logging

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Наименование документа-основания по умолчанию. Сделка без письменного договора
# совершается по счёту на оплату (счёт = оферта, оплата = акцепт, ст. 435/438 ГК),
# поэтому основанием передачи выступает он, а не заказ на продажу — внутренний
# документ ERP, которого контрагент не видел.
BASIS_DOC_NAME_DEFAULT = "Счет на оплату"

try:
    from lxml import etree
except ImportError:  # pragma: no cover
    etree = None

# Признак «это наш формализованный УПД» — дешёвая проверка перед полным разбором,
# без обращения к сети/БД. Совпадает с началом ИдФайл, который сами же и строим
# в билдере (models/edi_diadoc_builder.py, _make_file_id).
DIADOC_ID_FILE_PREFIX = "ON_NSCHFDOPPR"


class AccountMove(models.Model):
    _inherit = "account.move"

    edi_upd_file_id = fields.Char(
        string="Идентификатор файла УПД (Диадок)",
        copy=False, index=True,
        help="Атрибут «ИдФайл» входящего XML УПД 5.03, из которого создано "
             "это поступление. Используется, чтобы не импортировать один и "
             "тот же документ дважды.",
    )

    # ------------------------------------------------------------------
    # Основание передачи — графа [8] печатной формы УПД и элемент «ОснПер»
    # формата 5.03. Три отдельных реквизита, а не одна строка: XSD требует
    # наименование, номер и дату одновременно (все три use="required"),
    # разобрать их обратно из свободного текста нельзя.
    # ------------------------------------------------------------------
    x_edi_basis_doc_name = fields.Char(
        string="Основание передачи: документ",
        compute="_compute_x_edi_basis", store=True, readonly=False, copy=False,
        help="Наименование документа, по которому идёт отгрузка: «Счет на "
             "оплату», «Договор», «Спецификация» и т.п. Подставляется "
             "автоматически — счёт на оплату, по которому выставлена эта "
             "реализация; при необходимости исправьте вручную.\n\n"
             "Пусто во всех трёх полях — в УПД уйдёт признак «без документа-"
             "основания» (элемент БезДокОснПер формата 5.03).",
    )
    x_edi_basis_doc_number = fields.Char(
        string="Основание передачи: номер",
        compute="_compute_x_edi_basis", store=True, readonly=False, copy=False,
        help="Номер документа-основания — тот, который контрагент видел у себя: "
             "номер счёта на оплату или договора. С номером самой реализации "
             "он не совпадает — нумерации независимые.",
    )
    x_edi_basis_doc_date = fields.Date(
        string="Основание передачи: дата",
        compute="_compute_x_edi_basis", store=True, readonly=False, copy=False,
        help="Дата документа-основания. Для счёта на оплату — та, что "
             "напечатана в счёте у контрагента; она может отличаться от даты, "
             "которой заказ подтверждён в системе, и от даты реализации.",
    )

    @api.depends("invoice_origin", "move_type")
    def _compute_x_edi_basis(self):
        """Подставляет основанием счёт на оплату, по которому идёт реализация.

        Ручную правку менеджера не бережём специально: реквизиты
        перевычисляются только при смене документа-источника реализации, а у
        проведённой реализации он не меняется.
        """
        values = self._edi_basis_values()
        for move in self:
            vals = values[move.id]
            move.x_edi_basis_doc_name = vals["x_edi_basis_doc_name"]
            move.x_edi_basis_doc_number = vals["x_edi_basis_doc_number"]
            move.x_edi_basis_doc_date = vals["x_edi_basis_doc_date"]

    def _edi_basis_values(self):
        """{id реализации: значения трёх реквизитов основания}.

        Отдельно от compute, потому что этими же значениями заполняются ранее
        выставленные реализации при обновлении модуля (migrations/…/post-
        migration), а там записывать нужно явным write — на отложенный
        пересчёт полагаться нельзя.
        """
        result = {}
        sale_moves = self.filtered(
            lambda m: m.move_type in ("out_invoice", "out_refund"))
        for move in self - sale_moves:
            result[move.id] = {"x_edi_basis_doc_name": False,
                               "x_edi_basis_doc_number": False,
                               "x_edi_basis_doc_date": False}
        orders_by_move = sale_moves._edi_basis_sale_orders()
        for move in sale_moves:
            number, date = "", False
            order = orders_by_move.get(move.id)
            if order:
                fields_ = order._fields
                if "proforma_number" in fields_:
                    number = order.proforma_number or ""
                if "date_proforma" in fields_:
                    date = order.date_proforma or False
                if not number:
                    number = order.name or ""
                if not date and order.date_order:
                    # date_order хранится в UTC — приводим к часовому поясу
                    # пользователя, иначе ночные заказы «уезжают» на сутки.
                    date = fields.Datetime.context_timestamp(
                        order, order.date_order).date()
            result[move.id] = {
                "x_edi_basis_doc_name": BASIS_DOC_NAME_DEFAULT if number else False,
                "x_edi_basis_doc_number": number or False,
                "x_edi_basis_doc_date": date or False,
            }
        return result

    def _edi_basis_sale_orders(self):
        """{id реализации: заказ на продажу, он же счёт на оплату для клиента}.

        Одним проходом на весь набор: при установке модуля реквизиты
        пересчитываются по всем реализациям сразу, и отдельный поиск на каждую
        растянул бы обновление на минуты.

        Мягкий мост: модуль намеренно не зависит ни от `sale`, ни от сторонних
        аддонов — и связь со строками заказа, и поля счёта на оплату
        (proforma_number / date_proforma) проверяются на наличие, а не
        импортируются.
        """
        result = {}
        if "sale.order" not in self.env:
            return result
        rest = self
        if "sale_line_ids" in self.env["account.move.line"]._fields:
            for move in self:
                orders = move.invoice_line_ids.mapped("sale_line_ids.order_id")
                if orders:
                    result[move.id] = orders[0]
            rest = self.filtered(lambda m: m.id not in result)
        # Реализации без связи по строкам (перенесённые из старой системы,
        # заведённые вручную) — ищем заказ по названию документа-источника,
        # одним запросом на всех.
        moves_by_origin = {}
        for move in rest:
            origin = (move.invoice_origin or "").split(",")[0].strip()
            if origin:
                moves_by_origin.setdefault(origin, []).append(move.id)
        if moves_by_origin:
            found = self.env["sale.order"].search(
                [("name", "in", list(moves_by_origin))])
            for order in found:
                for move_id in moves_by_origin.get(order.name, []):
                    result.setdefault(move_id, order)
        return result

    def _edi_basis_sale_order(self):
        """Заказ на продажу, по которому выставлена эта реализация, или None."""
        self.ensure_one()
        return self._edi_basis_sale_orders().get(self.id)

    def _edi_basis_display(self):
        """Основание передачи одной строкой — для печатных форм (графа [8]).

        Пустая строка означает «основания нет»: печатная форма оставляет
        графу пустой, XML уходит с признаком БезДокОснПер.
        """
        self.ensure_one()
        name = (self.x_edi_basis_doc_name or "").strip()
        number = (self.x_edi_basis_doc_number or "").strip()
        if not name or not number:
            return ""
        if not self.x_edi_basis_doc_date:
            return "%s № %s" % (name, number)
        return "%s № %s от %s" % (
            name, number, self.x_edi_basis_doc_date.strftime("%d.%m.%Y"))

    def _edi_upd_advance_payments(self):
        """Платежи для строки 5 УПД — авансы, полученные не позже даты реализации.

        Единственный источник отбора для XML-УПД (edi.diadoc.builder,
        _payment_doc_nodes) и печатной формы (модуль печатных форм, ячейка
        (5) бланка). Раньше бумага брала все сопоставленные платежи, а XML —
        только авансы, и одна и та же реализация уходила в Диадок без строки 5,
        хотя на бумаге она была (пример: реализация 8-го числа, оплата 16-го).

        Строка 5 счёта-фактуры заполняется только при предоплате: оплата,
        пришедшая после реализации, авансом не является. Платёж датой в день
        реализации — аванс (сравнение «не позже»). Без даты у реализации или
        платежа сравнивать не с чем — платёж оставляем, как было в билдере.

        Порядок — тот же, что у сопоставленных платежей билдера
        (_reconciled_inbound_payments): от него зависит порядок элементов СвПРД.
        """
        self.ensure_one()
        payments = self.env["edi.diadoc.builder"]._reconciled_inbound_payments(self)
        inv_date = fields.Date.to_date(self.invoice_date)
        if not inv_date:
            return payments

        def _is_advance(pay):
            pay_date = fields.Date.to_date(pay.date) if pay.date else None
            return not pay_date or pay_date <= inv_date

        return payments.filtered(_is_advance)

    def action_edi_diadoc_generate(self):
        """Точка входа из меню «Действия» (⚙). Сразу генерирует УПД по выбранным
        счетам и возвращает скачивание файла (или окно со сводкой, если часть
        счетов пропущена). Промежуточная кнопка не нужна."""
        return self.env["edi.diadoc.export.wizard"].run_for_moves(self.ids)

    # ------------------------------------------------------------------
    # Фаза 2: приём входящих — декодер штатной кнопки «Загрузить»
    # ------------------------------------------------------------------
    def _get_create_document_from_attachment_decoders(self):
        """Регистрируем свой декодер для штатной кнопки «Загрузить» на списке
        счетов поставщиков (account.journal._create_document_from_attachment).
        Приоритет 5 — раньше account_edi (10), но если файл не похож на ФНС
        УПД, декодер тихо отдаёт False и цепочка идёт дальше к другим
        декодерам — чужие загрузки не ломаем."""
        res = super()._get_create_document_from_attachment_decoders()
        res.append((5, self._decode_edi_diadoc_upd))
        return res

    def _decode_edi_diadoc_upd(self, attachment):
        # Декодер актуален только для контекста «счета поставщиков» (кнопка
        # «Загрузить» на списке in_invoice); для других типов — не наш случай.
        move_type = self._context.get("default_move_type")
        if move_type and move_type not in ("in_invoice", "in_refund"):
            return False
        if etree is None:
            return False
        raw = attachment.raw or b""
        if not raw:
            return False
        try:
            root = etree.fromstring(raw)
        except Exception:
            return False  # не XML вовсе — не наш файл, пусть решают другие декодеры
        id_file = (root.get("ИдФайл") or "") if root.tag == "Файл" else ""
        if not id_file.startswith(DIADOC_ID_FILE_PREFIX):
            return False  # не похоже на наш УПД — молча уступаем цепочке декодеров

        # Дальше уже не молчим: файл ОПОЗНАН как наш УПД, поэтому проблемы
        # (не тот ИНН, контрагент не найден, дубль) показываем пользователю
        # понятной ошибкой, а не тихим провалом в пустой черновик.
        Wizard = self.env["edi.diadoc.import.wizard"]
        try:
            Wizard._check_enabled()
            parsed = self.env["edi.diadoc.parser"].parse_upd_xml(raw)
            Wizard._check_addressed_to_us_or_raise(parsed)
            partner = Wizard._find_partner_or_raise(parsed["seller"])
            dup = Wizard._find_duplicate(partner, parsed)
            if dup:
                if dup.state != "draft" or dup.move_type != "in_invoice":
                    # Проведённый (или возврат) не отдаём ядру: оно подошьёт к
                    # нему файл и откроет его, как будто загрузка удалась.
                    # Лучше остановиться с понятным сообщением.
                    raise UserError(_(
                        "Этот документ уже занесён как «%s» (%s, %.2f ₽) — "
                        "повторно загружать не нужно.\n\nЕсли документы всё же "
                        "разные, занесите поступление вручную.")
                        % (dup.display_name,
                           _("проведён") if dup.state == "posted" else dup.state,
                           dup.amount_total))
                # Черновик отдаём ядру: оно откроет его и подошьёт исходный XML —
                # ошибка тут отменила бы и остальные файлы этой же загрузки.
                _logger.info(
                    "alphapi_edi_diadoc: УПД «%s» уже занесён как %s — "
                    "повторный документ не создаём", attachment.name, dup.display_name)
                dup.message_post(body=_(
                    "Повторная загрузка файла «%s»: документ уже был занесён "
                    "ранее, новый не создавался.") % attachment.name)
                return dup
            journal_id = self._context.get("default_journal_id")
            journal = (self.env["account.journal"].browse(journal_id)
                       if journal_id else self.env["account.journal"])
            if not journal:
                journal = Wizard._default_journal()
            fallback_account = Wizard._default_fallback_account()
            return Wizard._create_move(parsed, partner, journal, fallback_account)
        except UserError:
            raise
        except Exception:
            _logger.exception(
                "alphapi_edi_diadoc: сбой разбора входящего УПД «%s»", attachment.name)
            raise UserError(_(
                "Файл похож на УПД 5.03, но при разборе произошла непредвиденная "
                "ошибка.\n\nПопробуйте загрузить его через «Импорт УПД из "
                "Диадока» (Финансы → Поставщики) — там подробная сводка "
                "по каждому файлу."))
