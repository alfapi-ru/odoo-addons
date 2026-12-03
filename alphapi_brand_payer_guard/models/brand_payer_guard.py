# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License AGPL-3.
"""Страж бренд↔плательщик: не даёт оформить документ так, чтобы фискальной
стороной оказался бренд.

Бренд = res.partner с непустым company_group_member_ids (юрлица под этим брендом,
обратное поле OCA base_partner_company_group). У бренда нет собственных реквизитов
(ИНН/КПП/счёт), поэтому печать и УПД на бренде собираются неверно.

Фискальная сторона зависит от документа:
- account.move  — это partner_id (покупатель счёта). Бренд там недопустим: при
  проведении система сама переоформляет документ на юрлицо, если оно одно.
- purchase.order — это partner_id (поставщик). То же при подтверждении заказа.
- account.payment — предупреждение без блока: платёж должен быть заведён на того,
  кто реально заплатил, а это знает выписка, не система.
- sale.order    — фактический плательщик берётся из partner_invoice_id
  («Адрес выставления» / «Плательщик»): именно его Odoo переносит в partner_id
  счёта при выставлении и печатает в проформе. Поэтому Клиент-бренд ДОПУСТИМ,
  если плательщик — юридическое лицо этого бренда. Блокируем заказ, только когда
  сам плательщик — бренд (юрлицо не указано).

Исходники Odoo и OCA не правятся — только _inherit. Данные не меняет.
"""
from odoo import api, models, _
from odoo.exceptions import UserError

# Типы account.move, на которые распространяется ЖЁСТКИЙ блок проведения.
# Только реальные счета/биллы/возвраты; служебные entry и платёжные движения
# (в т.ч. автоматические проводки системного пользователя, исторически висящие
# на брендах) не трогаем.
_GUARDED_MOVE_TYPES = ("out_invoice", "in_invoice", "out_refund", "in_refund")


class ResPartner(models.Model):
    _inherit = "res.partner"

    def _alphapi_brand_members(self):
        """Юрлица-плательщики этой карточки-бренда (пустой recordset, если это не бренд).

        Точка расширения: аддоны, добавляющие свои связи бренд↔плательщик
        (например, «многие ко многим»), переопределяют метод и объединяют
        источники. Вся логика стража ходит только через него.
        """
        self.ensure_one()
        return self.company_group_member_ids


def _brand_members(partner):
    """Юрлица-участники группы, если partner — карточка-бренд (иначе пустой recordset)."""
    if not partner:
        return partner
    return partner._alphapi_brand_members()


def _payer_onchange(partner):
    """Реакция onchange для документов, где сторона = partner_id (счёт, закупка).

    Возвращает (mode, members, message) или None.
    mode='autoset' — у бренда одно юрлицо, подставляем его в partner_id;
    mode='warn'    — несколько, просим выбрать вручную.
    """
    members = _brand_members(partner)
    if not members:
        return None
    if len(members) == 1:
        msg = _(
            "«%s» — это бренд. Подставили юридическое лицо «%s». "
            "Если нужно другое — выберите вручную."
        ) % (partner.name, members.name)
        return ("autoset", members, msg)
    names = ", ".join(members.mapped("name"))
    msg = _(
        "«%s» — это бренд (объединяет %s юрлиц: %s). "
        "Выберите конкретное юридическое лицо."
    ) % (partner.name, len(members), names)
    return ("warn", members, msg)


def _block_message(partner):
    """Блокировка: partner (бренд) не может быть стороной счёта/закупки."""
    members = _brand_members(partner)
    names = ", ".join(members.mapped("name")) or _("—")
    return _(
        "Нельзя оформить документ на бренд «%s» — у бренда нет собственных реквизитов "
        "(ИНН/КПП/расчётный счёт), поэтому печать и УПД соберутся неверно.\n\n"
        "Укажите юридическое лицо этого бренда: %s."
    ) % (partner.name, names)


def _payer_block_message(brand):
    """Блокировка на заказе: плательщиком остался бренд, юрлицо не указано."""
    members = _brand_members(brand)
    names = ", ".join(members.mapped("name")) or _("—")
    return _(
        "«%s» — это бренд, у него нет собственных реквизитов (ИНН/КПП/счёт). "
        "Клиентом бренд оставить можно, но в поле «Адрес выставления» (Плательщик) "
        "укажите юридическое лицо этого бренда — на него уйдёт счёт с УПД.\n\n"
        "Юридические лица бренда: %s."
    ) % (brand.name, names)


def _chain_block_message(brand, member):
    """Блокировка: единственное юрлицо бренда само оказалось брендом."""
    return _(
        "«%s» — это бренд, и его единственное юридическое лицо «%s» само является "
        "брендом (карточка-группа без реквизитов). Цепочку бренд → бренд система "
        "разобрать не может.\n\n"
        "Укажите конечное юридическое лицо вручную."
    ) % (brand.name, member.name)


def _fmt(amount):
    """Сумма для сообщения менеджеру: 1 234 567,89."""
    return "{:,.2f}".format(amount).replace(",", " ").replace(".", ",")


def _total_changed_message(brand, member, old_total, new_total):
    """Блокировка: подстановка юрлица изменила бы итог документа."""
    return _(
        "«%s» — это бренд. Документ можно переоформить на его юридическое лицо "
        "«%s», но тогда изменится итог: было %s, стало бы %s — пересчитались налоги "
        "по реквизитам юрлица.\n\n"
        "Документ не проведён и НЕ изменён. Укажите юридическое лицо вручную и "
        "проверьте суммы, прежде чем проводить."
    ) % (brand.name, member.name, _fmt(old_total), _fmt(new_total))


def _map_taxes(lines, tax_field, old_fpos, new_fpos):
    """Перевести налоги строк через новую фискальную позицию.

    Нужно потому, что вычисление налогов строки (`_compute_tax_ids` на счёте,
    аналог на строке закупки) зависит только от продукта и единицы измерения —
    смена контрагента и фискальной позиции его НЕ триггерит (выверено чтением
    исходников Odoo 16). Берём именно `map_tax` по СУЩЕСТВУЮЩИМ налогам,
    а не пересчёт от продукта: иначе затрём налог, выбранный менеджером вручную.
    Пустая или неизменившаяся позиция — работы нет.
    """
    if new_fpos == old_fpos:
        return
    for line in lines:
        current = line[tax_field]
        mapped = new_fpos.map_tax(current)
        if mapped != current:
            line[tax_field] = [(6, 0, mapped.ids)]


def _warning(message):
    return {"warning": {"title": _("Контрагент — это бренд"), "message": message}}


class AccountMove(models.Model):
    _inherit = "account.move"

    @api.onchange("partner_id")
    def _onchange_partner_brand_guard(self):
        res = _payer_onchange(self.partner_id)
        if not res:
            return None
        mode, members, msg = res
        if mode == "autoset":
            self.partner_id = members
        return _warning(msg)

    def _alphapi_substitute_brand_payer(self, member):
        """Переоформить документ с бренда на юрлицо и пересчитать зависимое.

        Возвращает (бренд, итог ДО) — вызывающий сравнивает итог и решает,
        проводить или блокировать.

        Что пересчитывается САМО обычной записью partner_id (хранимые compute,
        выверено по исходникам Odoo 16): фискальная позиция, условия
        оплаты, банковский счёт, срок оплаты. Что НЕ пересчитывается и делается
        здесь явно: налоги строк (см. `_map_taxes`) и счёт расчётов строки
        задолженности — у его вычисления вообще нет `@api.depends`, а внутри
        SQL-эвристика «счёт как у соседних строк», доверять ей нельзя.

        Точка расширения: сторонний аддон может доопределить метод, например
        чтобы на документе сохранился исходно выбранный бренд.
        """
        self.ensure_one()
        brand = self.partner_id
        old_fpos = self.fiscal_position_id
        old_total = self.amount_total

        self.partner_id = member

        # Счёт расчётов — из свойств юрлица. Свойства company-dependent, а компаний
        # в базе может быть несколько, поэтому обязательно with_company.
        member_c = member.with_company(self.company_id)
        account = (member_c.property_account_receivable_id
                   if self.is_sale_document(include_receipts=True)
                   else member_c.property_account_payable_id)
        term_lines = self.line_ids.filtered(
            lambda line: line.display_type == "payment_term")
        if account and term_lines:
            term_lines.account_id = account

        _map_taxes(self.invoice_line_ids, "tax_ids", old_fpos, self.fiscal_position_id)
        return brand, old_total

    def _post(self, soft=True):
        """Страховка проведения: бренд с одним юрлицом переоформляем сами.

        Проверка висит на `_post`, а не на `action_post`: автопроведение и любой
        сторонний код зовут `_post()` напрямую и мимо `action_post` прошли бы.
        """
        for move in self:
            if move.move_type not in _GUARDED_MOVE_TYPES or not move.partner_id:
                continue
            members = _brand_members(move.partner_id)
            if not members:
                continue
            if len(members) > 1:
                raise UserError(_block_message(move.partner_id))
            if _brand_members(members):
                raise UserError(_chain_block_message(move.partner_id, members))

            brand, old_total = move._alphapi_substitute_brand_payer(members)
            if move.currency_id.compare_amounts(move.amount_total, old_total) != 0:
                # Молча провести документ на другую сумму нельзя: она могла быть
                # согласована с клиентом. UserError откатит и саму подстановку —
                # документ останется ровно таким, каким был.
                raise UserError(
                    _total_changed_message(brand, members, old_total, move.amount_total))
            move.message_post(body=_(
                "«%s» — это бренд. Документ автоматически переоформлен на "
                "юридическое лицо «%s»: счёт расчётов, условия оплаты и банковские "
                "реквизиты взяты из его карточки. Итог документа не изменился."
            ) % (brand.name, members.name))
        return super()._post(soft=soft)


class SaleOrder(models.Model):
    _inherit = "sale.order"

    @api.onchange("partner_id")
    def _onchange_partner_brand_guard(self):
        """Клиент-бренд: клиента НЕ подменяем, а подставляем юрлицо в плательщика
        (partner_invoice_id) — бренд остаётся видимым Клиентом, счёт уйдёт на юрлицо."""
        members = _brand_members(self.partner_id)
        if not members:
            return None
        if len(members) == 1:
            self.partner_invoice_id = members
            return _warning(_(
                "«%s» — это бренд. Плательщиком (поле «Адрес выставления») подставили "
                "юридическое лицо «%s»: на него уйдёт счёт с УПД. Если платит другое "
                "юрлицо этого бренда — выберите его вручную."
            ) % (self.partner_id.name, members.name))
        names = ", ".join(members.mapped("name"))
        return _warning(_(
            "«%s» — это бренд (объединяет %s юрлиц: %s). Укажите в поле "
            "«Адрес выставления» (Плательщик) конкретное юридическое лицо."
        ) % (self.partner_id.name, len(members), names))

    def action_confirm(self):
        for order in self:
            payer = order.partner_invoice_id or order.partner_id
            members = _brand_members(payer)
            if not members:
                continue
            if len(members) == 1:
                # У бренда ровно одно юридическое лицо — подставляем его в
                # «Адрес выставления» программно (в обход доменного ограничения
                # поля, которое стандартно показывает только дерево контактов
                # клиента и не включает юрлицо из группы бренда).
                order.partner_invoice_id = members
                order.message_post(body=_(
                    "«%s» — это бренд. Плательщиком автоматически указано "
                    "юридическое лицо «%s»: на него оформляется счёт с УПД."
                ) % (payer.name, members.name))
            else:
                # Несколько юрлиц — выбор неоднозначен, просим указать вручную.
                raise UserError(_payer_block_message(payer))
        return super().action_confirm()


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    @api.onchange("partner_id")
    def _onchange_partner_brand_guard(self):
        res = _payer_onchange(self.partner_id)
        if not res:
            return None
        mode, members, msg = res
        if mode == "autoset":
            self.partner_id = members
        return _warning(msg)

    def _alphapi_substitute_brand_payer(self, member):
        """Переоформить заказ с бренда на юрлицо-поставщика.

        Симметрия со счётом, но проще: бухгалтерских строк у заказа нет, счёта
        расчётов задавать нечего — только налоги строк через фискальную позицию.
        Точка расширения: сторонний аддон может доопределить метод, например
        чтобы сохранить исходный бренд.
        """
        self.ensure_one()
        brand = self.partner_id
        old_fpos = self.fiscal_position_id
        old_total = self.amount_total

        self.partner_id = member
        _map_taxes(self.order_line, "taxes_id", old_fpos, self.fiscal_position_id)
        return brand, old_total

    def button_confirm(self):
        for order in self:
            if not order.partner_id:
                continue
            members = _brand_members(order.partner_id)
            if not members:
                continue
            if len(members) > 1:
                raise UserError(_block_message(order.partner_id))
            if _brand_members(members):
                raise UserError(_chain_block_message(order.partner_id, members))

            brand, old_total = order._alphapi_substitute_brand_payer(members)
            if order.currency_id.compare_amounts(order.amount_total, old_total) != 0:
                raise UserError(
                    _total_changed_message(brand, members, old_total, order.amount_total))
            order.message_post(body=_(
                "«%s» — это бренд. Заказ автоматически переоформлен на юридическое "
                "лицо «%s»: на него оформляется счёт поставщика. Итог заказа не "
                "изменился."
            ) % (brand.name, members.name))
        return super().button_confirm()


class AccountPayment(models.Model):
    _inherit = "account.payment"

    @api.onchange("partner_id")
    def _onchange_partner_brand_warn(self):
        """Платёж на бренд-карточку: предупреждаем, но НЕ блокируем и НЕ подставляем.

        Почему не блок: платёжные движения заводят в том числе системный
        пользователь (автоматические проводки) и импорт выписки — жёсткая
        проверка их сломает.

        Почему не подстановка: контрагент платежа должен совпасть с тем, кто реально
        прислал деньги, а это знает только выписка. Подставить юрлицо «по одному
        варианту» здесь означало бы угадывать плательщика.

        Зачем вообще: платёж, заведённый на бренд, не сцепится со строкой выписки,
        пришедшей от юрлица, — и рождается пара двойников: платёж на бренде и
        платёж из выписки на юрлице.
        """
        members = _brand_members(self.partner_id)
        if not members:
            return None
        names = ", ".join(members.mapped("name"))
        return _warning(_(
            "«%s» — это бренд, деньги приходят не от него, а от юридического лица: "
            "%s.\n\n"
            "Если платёж завести на бренд, он не сцепится со строкой выписки и "
            "повиснет лишним авансом. Укажите то юридическое лицо, которое реально "
            "заплатило."
        ) % (self.partner_id.name, names))
