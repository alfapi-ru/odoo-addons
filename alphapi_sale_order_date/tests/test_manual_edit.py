# -*- coding: utf-8 -*-
from odoo.addons.sale.models.sale_order import READONLY_FIELD_STATES
from odoo.tests.common import tagged

from ..models.sale_order import CTX_AUTOSTAMP
from .common import MANUAL, T1, T2, T3, SaleOrderDateCase


@tagged("post_install", "-at_install")
class TestManualEdit(SaleOrderDateCase):
    """Ручная правка даты и признак закрепления."""

    def test_field_is_editable_in_sale_state(self):
        """Ядро (строки 96–101) задаёт полю ``states=READONLY_FIELD_STATES`` —
        readonly в sale, done и cancel (строки 17–20). Модуль оставляет readonly
        только у заблокированного и отменённого заказа."""
        self.assertEqual(set(READONLY_FIELD_STATES), {"sale", "done", "cancel"})
        states = self.env["sale.order"]._fields["date_order"].states
        self.assertEqual(set(states), {"done", "cancel"})
        self.assertEqual(states["done"], [("readonly", True)])
        self.assertEqual(states["cancel"], [("readonly", True)])
        # то же самое видит веб-клиент
        described = self.env["sale.order"].fields_get(["date_order"], ["states", "readonly"])
        self.assertEqual(set(described["date_order"]["states"]), {"done", "cancel"})
        self.assertFalse(described["date_order"]["readonly"])

    def test_manual_date_on_confirmed_order_survives_reconfirmation(self):
        """Дату подтверждённого заказа поправили руками — она и остаётся."""
        order = self._new_order()
        self._confirm_at(order, T1)

        order.write({"date_order": MANUAL})
        self.assertEqual(order.date_order, MANUAL)
        self.assertEqual(order.state, "sale")
        self.assertTrue(order.date_order_pinned)

        self._cancel_and_reset(order)
        self._confirm_at(order, T2)
        self.assertEqual(order.date_order, MANUAL)

    def test_manual_date_on_saved_quotation_survives_first_confirmation(self):
        """Дату поправили в сохранённом предложении — первое подтверждение её не
        трогает (в ядре оно поставило бы «сейчас»)."""
        order = self._new_order()
        self.assertFalse(order.date_order_pinned)
        order.write({"date_order": MANUAL})
        self.assertTrue(order.date_order_pinned)

        self._confirm_at(order, T1)
        self.assertEqual(order.date_order, MANUAL)
        self.assertTrue(order.date_order_pinned)

    def test_write_without_date_does_not_pin(self):
        """Запись других полей признак не поднимает."""
        order = self._new_order()
        order.write({"client_order_ref": "Тест: номер у покупателя"})
        self.assertFalse(order.date_order_pinned)
        self._confirm_at(order, T1)
        self.assertEqual(order.date_order, T1)

    def test_explicit_unpin_lets_next_confirmation_restamp(self):
        """Признак можно снять записью одного этого поля — тогда следующее
        подтверждение снова ставит текущую дату."""
        order = self._new_order()
        self._confirm_at(order, T1)
        self._cancel_and_reset(order)

        order.write({"date_order_pinned": False})
        self.assertFalse(order.date_order_pinned)
        self.assertEqual(order.date_order, T1)
        self._confirm_at(order, T2)
        self.assertEqual(order.date_order, T2)
        self.assertTrue(order.date_order_pinned)

    def test_unpin_in_the_same_write_as_the_date_is_overridden(self):
        """Как модуль ведёт себя сейчас: ``date_order_pinned=False``, переданный В ТОЙ
        ЖЕ записи, что и дата, перекрывается — признак всё равно поднимается.

        Условие в ``write`` (``not vals.get("date_order_pinned")``) не отличает
        «признак не передан» от «признак передан ложным». Записать дату, не закрепив
        её, можно только с ключом контекста (см. следующий тест) или двумя записями:
        сначала дата, потом признак.
        """
        order = self._new_order()
        order.write({"date_order": MANUAL, "date_order_pinned": False})
        self.assertEqual(order.date_order, MANUAL)
        self.assertTrue(order.date_order_pinned)
        self._confirm_at(order, T3)
        self.assertEqual(order.date_order, MANUAL)

        order.write({"date_order": T2})
        order.write({"date_order_pinned": False})
        self.assertEqual(order.date_order, T2)
        self.assertFalse(order.date_order_pinned)

    def test_service_context_key_does_not_pin(self):
        """Запись даты с ключом контекста модуля ручной правкой не считается:
        признак не поднимается, первое подтверждение ставит свою дату."""
        order = self._new_order()
        order.with_context(**{CTX_AUTOSTAMP: True}).write({"date_order": MANUAL})
        self.assertEqual(order.date_order, MANUAL)
        self.assertFalse(order.date_order_pinned)
        self._confirm_at(order, T1)
        self.assertEqual(order.date_order, T1)

    def test_manual_edit_of_several_orders(self):
        """Правка даты пачкой закрепляет дату у каждого заказа."""
        first = self._new_order()
        second = self._new_order()
        self._confirm_at(first, T1)
        (first | second).write({"date_order": MANUAL})
        self.assertEqual((first | second).mapped("date_order"), [MANUAL, MANUAL])
        self.assertEqual((first | second).mapped("date_order_pinned"), [True, True])
