# -*- coding: utf-8 -*-
"""Дата заказа продажи: закрепление при первом подтверждении + ручная правка.

Ядро (sale/models/sale_order.py):
    action_confirm() -> self.write(self._prepare_confirmation_values())
    _prepare_confirmation_values() -> {'state': 'sale', 'date_order': fields.Datetime.now()}

То есть дата перештамповывается при каждом подтверждении, включая повторное после
сброса в черновик. Здесь ядро не переписывается: super() отрабатывает штатно, а мы
возвращаем дату на место у тех заказов, где она уже закреплена.

НЕ редактирует исходники Odoo — только _inherit.
"""
from odoo import fields, models

# Ключ контекста для служебных записей самого аддона: такие write не считаются
# ручной правкой и не поднимают признак закрепления.
CTX_AUTOSTAMP = "sale_date_autostamp"


class SaleOrder(models.Model):
    _inherit = "sale.order"

    # Снятие readonly в состоянии «Заказ на продажу». Штатно ядро задаёт
    # states=READONLY_FIELD_STATES (sale/done/cancel); оставляем серым только
    # заблокированный и отменённый заказ. Правим в Python, а не через attrs во вью:
    # в форме поле выводится дважды (Quotation Date / Order Date), один xpath закрыл
    # бы только половину.
    date_order = fields.Datetime(
        states={
            "done": [("readonly", True)],
            "cancel": [("readonly", True)],
        },
    )

    date_order_pinned = fields.Boolean(
        string="Дата заказа закреплена",
        default=False,
        copy=False,
        help="Дата заказа задана осознанно (первым подтверждением или вручную). "
        "Повторное подтверждение её не перезаписывает.",
    )

    def action_confirm(self):
        """Подтверждение заказа, не сдвигающее уже закреплённую дату."""
        keep = {
            order.id: order.date_order
            for order in self
            if order.date_order_pinned and order.date_order
        }

        res = super(SaleOrder, self.with_context(**{CTX_AUTOSTAMP: True})).action_confirm()

        for order in self:
            previous = keep.get(order.id)
            if previous and order.date_order != previous:
                order.with_context(**{CTX_AUTOSTAMP: True, "mail_notrack": True}).write(
                    {"date_order": previous}
                )

        # Первое подтверждение: дата, которую только что поставило ядро, становится
        # закреплённой — дальше её меняет только человек.
        fresh = self.filtered(lambda order: not order.date_order_pinned)
        if fresh:
            fresh.with_context(**{CTX_AUTOSTAMP: True}).write({"date_order_pinned": True})

        return res

    def write(self, vals):
        """Ручная правка даты закрепляет её (служебные записи аддона — нет)."""
        if (
            "date_order" in vals
            and not vals.get("date_order_pinned")
            and not self.env.context.get(CTX_AUTOSTAMP)
        ):
            vals = dict(vals, date_order_pinned=True)
        return super().write(vals)
