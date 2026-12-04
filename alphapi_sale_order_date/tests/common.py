# -*- coding: utf-8 -*-
"""Общая заготовка тестов: покупатель, услуга, заказ, подтверждение «в заданный момент».

Данных минимум, чтобы тесты шли и на пустой базе (без плана счетов и демо-данных),
и на базе со сторонними проверками контрагентов: покупатель — физическое лицо без
налогового номера, товар — услуга (склад и счета не нужны).
"""
from datetime import datetime
from unittest.mock import patch

from odoo import fields
from odoo.tests.common import TransactionCase

# Три момента времени, заведомо разные и заведомо не «сейчас».
T1 = datetime(2024, 1, 15, 10, 0, 0)
T2 = datetime(2024, 7, 20, 12, 30, 0)
T3 = datetime(2025, 2, 3, 9, 15, 0)
# Дата, которую «ставит человек».
MANUAL = datetime(2023, 11, 30, 8, 0, 0)


class SaleOrderDateCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env["res.partner"].create({
            "name": "Тест: покупатель, физическое лицо",
            "is_company": False,
        })
        cls.product = cls.env["product.product"].create({
            "name": "Тест: услуга",
            "detailed_type": "service",
            "list_price": 100.0,
        })

    def _order_vals(self, **extra):
        vals = {
            "partner_id": self.partner.id,
            "order_line": [(0, 0, {
                "product_id": self.product.id,
                "product_uom_qty": 1.0,
                "price_unit": 100.0,
            })],
        }
        vals.update(extra)
        return vals

    def _new_order(self, **extra):
        return self.env["sale.order"].create(self._order_vals(**extra))

    def _confirm_at(self, orders, moment):
        """Подтвердить заказы так, будто сейчас ``moment``.

        Подменяется только ``fields.Datetime.now`` — ровно то, чем ядро штампует дату
        в ``_prepare_confirmation_values``. Если в базе включена автоблокировка
        подтверждённых заказов (группа ``sale.group_auto_done_setting``), заказ после
        подтверждения оказывается в ``done``; возвращаем его в ``sale``, чтобы
        сценарии не зависели от этой настройки.
        """
        with patch.object(fields.Datetime, "now", return_value=moment):
            orders.action_confirm()
        orders.filtered(lambda order: order.state == "done").action_unlock()
        self.assertEqual(set(orders.mapped("state")), {"sale"})

    def _cancel_and_reset(self, orders):
        """Штатный путь к повторному подтверждению: отмена, затем «В черновик»."""
        orders.with_context(disable_cancel_warning=True).action_cancel()
        self.assertEqual(set(orders.mapped("state")), {"cancel"})
        orders.action_draft()
        self.assertEqual(set(orders.mapped("state")), {"draft"})
