# -*- coding: utf-8 -*-
"""Привязка договора к документам системы (contract_id через _inherit).

Цепочка для клиента: заказ (счёт на оплату) → реализация → платёж; для
поставщика: заказ → поступление → платёж. Договор с заказа уходит в
реализацию/поступление (_prepare_invoice), а оттуда — в платёж, созданный
мастером регистрации оплаты.

Направление договора и вид документа обязаны совпадать: клиентские документы
только к исходящим договорам, закупочные — к входящим. Проверка серверная,
чтобы её не обошли импорт и скрипты; в формах то же ограничение доменом.
"""
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# вид документа → направление договора
MOVE_DIRECTION = {
    "out_invoice": "out", "out_refund": "out",
    "in_invoice": "in", "in_refund": "in",
}
PAYMENT_DIRECTION = {"inbound": "out", "outbound": "in"}


class SaleOrder(models.Model):
    _inherit = "sale.order"

    contract_id = fields.Many2one(
        "alphapi.contract",
        string="Договор",
        index=True,
        ondelete="set null",
        domain=[("direction", "=", "out")],
        copy=False,
        help="Исходящий договор, в рамках которого выставляется это КП/заказ. "
        "При выставлении счёта из заказа договор подтянется в реализацию "
        "автоматически и попадёт в оплаты по договору. Реестр — меню «Договоры».",
    )

    def _prepare_invoice(self):
        vals = super()._prepare_invoice()
        if self.contract_id:
            vals["contract_id"] = self.contract_id.id
        return vals


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    contract_id = fields.Many2one(
        "alphapi.contract",
        string="Договор",
        index=True,
        ondelete="set null",
        domain=[("direction", "=", "in")],
        copy=False,
        help="Входящий договор с поставщиком, по которому идёт эта закупка. "
        "При создании поступления из закупки договор подтянется автоматически. "
        "Реестр — меню «Договоры → Входящие».",
    )

    def _prepare_invoice(self):
        vals = super()._prepare_invoice()
        if self.contract_id:
            vals["contract_id"] = self.contract_id.id
        return vals


class AccountMove(models.Model):
    _inherit = "account.move"

    contract_id = fields.Many2one(
        "alphapi.contract",
        string="Договор",
        index=True,
        ondelete="set null",
        copy=False,
        help="Договор-основание документа. Для реализации или поступления, "
        "созданных из заказа, заполняется автоматически. Проведённые "
        "документы с договором попадают в «Выставлено» и «Оплачено» на его "
        "карточке.",
    )
    # Строка 8 счёта-фактуры и УПД, атрибут ИдГосКон XML-УПД 5.03. Не хранится:
    # правка договора сразу видна в печати и выгрузке, пересчитывать нечего.
    gov_contract_ident = fields.Char(
        string="Идентификатор госконтракта",
        compute="_compute_gov_contract_ident",
        help="Печатается в строке 8 счёта-фактуры и УПД и уходит в ЭДО. "
        "Заполняется из договора, если на нём стоит признак «Госконтракт»: "
        "номер и дата договора в нумерации контрагента. Правится в карточке "
        "договора.",
    )

    @api.depends("contract_id.is_gov_contract", "contract_id.counterparty_number",
                 "contract_id.counterparty_date", "contract_id.name",
                 "contract_id.date_signed")
    def _compute_gov_contract_ident(self):
        # sudo: печатают и выгружают в ЭДО в том числе пользователи без прав на
        # реестр договоров — строка 8 не должна падать у них ошибкой доступа.
        for move in self:
            move.gov_contract_ident = move.contract_id.sudo()._gov_contract_ident_text()

    @api.constrains("contract_id", "move_type")
    def _check_contract_direction(self):
        for move in self:
            if not move.contract_id:
                continue
            expected = MOVE_DIRECTION.get(move.move_type)
            if expected and move.contract_id.direction != expected:
                raise ValidationError(_(
                    "Договор «%s» — %s, а документ «%s» относится к другой "
                    "стороне. Реализации заказчикам привязываются к исходящим "
                    "договорам, поступления от поставщиков — к входящим."
                ) % (move.contract_id.name,
                     "исходящий" if move.contract_id.direction == "out"
                     else "входящий",
                     move.display_name))


class AccountPayment(models.Model):
    _inherit = "account.payment"

    contract_id = fields.Many2one(
        "alphapi.contract",
        string="Договор",
        index=True,
        ondelete="set null",
        copy=False,
        help="Подставляется из документа, который оплачивают. Заполняется и "
        "вручную — для авансов без документа. На суммы договора влияют оба "
        "случая: сматченный платёж учитывается через остаток документа, "
        "аванс — напрямую.",
    )

    @api.constrains("contract_id", "payment_type")
    def _check_contract_direction(self):
        for payment in self:
            if not payment.contract_id:
                continue
            expected = PAYMENT_DIRECTION.get(payment.payment_type)
            if expected and payment.contract_id.direction != expected:
                raise ValidationError(_(
                    "Договор «%s» — %s, а платёж идёт в другую сторону. "
                    "Входящие платежи привязываются к исходящим договорам, "
                    "исходящие — к входящим."
                ) % (payment.contract_id.name,
                     "исходящий" if payment.contract_id.direction == "out"
                     else "входящий"))


class AccountPaymentRegister(models.TransientModel):
    _inherit = "account.payment.register"

    def _contract_from_batch(self, batch_result):
        """Договор оплачиваемых документов, если он у них один на всех."""
        moves = batch_result["lines"].mapped("move_id")
        contracts = moves.mapped("contract_id")
        return contracts if len(contracts) == 1 else contracts.browse()

    def _create_payment_vals_from_wizard(self, batch_result):
        vals = super()._create_payment_vals_from_wizard(batch_result)
        contract = self._contract_from_batch(batch_result)
        if contract:
            vals["contract_id"] = contract.id
        return vals

    def _create_payment_vals_from_batch(self, batch_result):
        vals = super()._create_payment_vals_from_batch(batch_result)
        contract = self._contract_from_batch(batch_result)
        if contract:
            vals["contract_id"] = contract.id
        return vals


class EventEvent(models.Model):
    _inherit = "event.event"

    contract_id = fields.Many2one(
        "alphapi.contract",
        string="Договор",
        index=True,
        ondelete="set null",
        copy=False,
        help="Договор, связанный с событием (спонсорский, партнёрский и т.п.). "
        "Виден смарткнопкой «События» на карточке договора.",
    )
