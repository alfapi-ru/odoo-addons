# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo import fields
from odoo.tests.common import Form, new_test_user, tagged

from .common import MANUAL, T1, T2, SaleOrderDateCase


@tagged("post_install", "-at_install")
class TestFormSmoke(SaleOrderDateCase):
    """Дымовая проверка глазами продавца: форма заказа, обычный пользователь с
    группой продаж (не администратор, без режима разработчика)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.salesman = new_test_user(
            cls.env,
            login="sale_order_date_salesman",
            groups="base.group_user,sales_team.group_sale_salesman",
            name="Тест: продавец",
            email="salesman@example.com",
            context={"no_reset_password": True, "mail_create_nolog": True},
        )

    def _quotation_from_form(self):
        form = Form(self.env["sale.order"].with_user(self.salesman))
        form.partner_id = self.partner
        with form.order_line.new() as line:
            line.product_id = self.product
            line.product_uom_qty = 2.0
        return form.save()

    def _confirm_as_salesman(self, order, moment):
        with patch.object(fields.Datetime, "now", return_value=moment):
            order.with_user(self.salesman).action_confirm()
        if order.state == "done":      # автоблокировка включена настройкой базы
            order.with_user(self.salesman).action_unlock()
        self.assertEqual(order.state, "sale")

    def test_salesman_edits_date_of_confirmed_order_in_form(self):
        """Создать заказ → подтвердить → открыть форму → поправить дату → сохранить.

        Без модуля шаг «поправить дату» невозможен: поле в состоянии sale
        только для чтения (``states=READONLY_FIELD_STATES`` в ядре), и ``Form``
        отвечает «can't write on readonly field date_order».
        """
        self.assertFalse(self.salesman.has_group("base.group_system"))
        self.assertFalse(self.salesman.has_group("sales_team.group_sale_manager"))
        # группа «Технические функции» действует только в режиме разработчика
        self.assertFalse(
            self.env["sale.order"].with_user(self.salesman).user_has_groups("base.group_no_one")
        )

        order = self._quotation_from_form()
        self.assertEqual(order.state, "draft")
        self.assertEqual(order.create_uid, self.salesman)
        self.assertEqual(len(order.order_line), 1)
        self.assertFalse(order.date_order_pinned)

        self._confirm_as_salesman(order, T1)
        self.assertEqual(order.date_order, T1)

        form = Form(order.with_user(self.salesman))
        form.date_order = MANUAL
        form.save()
        self.assertEqual(order.date_order, MANUAL)
        self.assertTrue(order.date_order_pinned)
        self.assertEqual(order.state, "sale")

        # и дальше дата, поставленная в форме, переживает повторное подтверждение
        order.with_user(self.salesman).with_context(disable_cancel_warning=True).action_cancel()
        order.with_user(self.salesman).action_draft()
        self._confirm_as_salesman(order, T2)
        self.assertEqual(order.date_order, MANUAL)

    def test_form_save_without_touching_date_keeps_it(self):
        """Сохранение формы подтверждённого заказа без правки даты дату не трогает."""
        order = self._quotation_from_form()
        self._confirm_as_salesman(order, T1)

        form = Form(order.with_user(self.salesman))
        form.client_order_ref = "Тест: номер у покупателя"
        form.save()
        self.assertEqual(order.client_order_ref, "Тест: номер у покупателя")
        self.assertEqual(order.date_order, T1)
        self.assertTrue(order.date_order_pinned)

    def test_date_stays_readonly_on_locked_and_cancelled_orders(self):
        """Заблокированный и отменённый заказ: дата в форме по-прежнему закрыта."""
        order = self._quotation_from_form()
        self._confirm_as_salesman(order, T1)

        order.with_user(self.salesman).action_done()
        self.assertEqual(order.state, "done")
        form = Form(order.with_user(self.salesman))
        with self.assertRaisesRegex(AssertionError, "readonly field date_order"):
            form.date_order = MANUAL

        order.with_user(self.salesman).action_unlock()
        order.with_user(self.salesman).with_context(disable_cancel_warning=True).action_cancel()
        self.assertEqual(order.state, "cancel")
        form = Form(order.with_user(self.salesman))
        with self.assertRaisesRegex(AssertionError, "readonly field date_order"):
            form.date_order = MANUAL
        self.assertEqual(order.date_order, T1)

    def test_quotation_date_is_hidden_from_salesman(self):
        """В предложении модуль форму не меняет: штатная форма показывает дату
        черновика только в режиме разработчика (``groups="base.group_no_one"``,
        ``sale/views/sale_order_views.xml``), обычному продавцу поле недоступно."""
        order = self._quotation_from_form()
        form = Form(order.with_user(self.salesman))
        with self.assertRaisesRegex(AssertionError, "invisible field date_order"):
            form.date_order = MANUAL
