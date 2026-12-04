# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo import fields
from odoo.addons.sale.models.sale_order import SaleOrder as CoreSaleOrder
from odoo.tests.common import tagged

from .common import MANUAL, T1, T2, T3, SaleOrderDateCase


@tagged("post_install", "-at_install")
class TestConfirmation(SaleOrderDateCase):
    """Дата заказа при первом и повторном подтверждении."""

    def test_core_restamps_on_reconfirmation_module_does_not(self):
        """Разница со штатным поведением — на двух одинаковых заказах.

        Ядро Odoo 16, ``sale/models/sale_order.py`` (номера строк — по образу
        ``odoo:16`` сборки 20250909): ``action_confirm`` (строка 802)
        на строке 825 делает ``self.write(self._prepare_confirmation_values())``, а
        ``_prepare_confirmation_values`` (строки 843–854) возвращает
        ``{'state': 'sale', 'date_order': fields.Datetime.now()}`` — без оглядки на
        то, подтверждался ли заказ раньше. Путь к повторному подтверждению тоже
        штатный: отмена и ``action_draft`` (строки 728–735).

        Первый заказ повторно подтверждаем функцией ядра напрямую, минуя
        переопределение модуля: так вёл бы себя заказ без модуля. Второй — обычным
        вызовом.
        """
        stock_order = self._new_order()
        module_order = self._new_order()
        both = stock_order | module_order
        self._confirm_at(both, T1)
        self.assertEqual(stock_order.date_order, T1)
        self.assertEqual(module_order.date_order, T1)

        self._cancel_and_reset(both)
        with patch.object(fields.Datetime, "now", return_value=T2):
            # что ядро собирается записать при подтверждении
            self.assertEqual(
                module_order._prepare_confirmation_values(),
                {"state": "sale", "date_order": T2},
            )
            CoreSaleOrder.action_confirm(stock_order)
            module_order.action_confirm()

        # при включённой автоблокировке оба заказа уже в done — это тоже «подтверждён»
        self.assertIn(stock_order.state, ("sale", "done"))
        self.assertIn(module_order.state, ("sale", "done"))
        self.assertEqual(
            stock_order.date_order, T2,
            "штатное ядро обязано было перештамповать дату: на этом держится смысл модуля",
        )
        self.assertEqual(module_order.date_order, T1, "модуль обязан сохранить дату")

    def test_first_confirmation_stamps_now_and_pins(self):
        """Первое подтверждение ведёт себя штатно: дата = момент подтверждения."""
        order = self._new_order()
        self.assertFalse(order.date_order_pinned)
        self._confirm_at(order, T1)
        self.assertEqual(order.date_order, T1)
        self.assertTrue(order.date_order_pinned)

    def test_reconfirmation_keeps_first_date(self):
        """Отмена → черновик → подтверждение, дважды: дата первого подтверждения цела."""
        order = self._new_order()
        self._confirm_at(order, T1)

        self._cancel_and_reset(order)
        self.assertEqual(order.date_order, T1, "отмена и сброс в черновик дату не трогают")
        self.assertTrue(order.date_order_pinned)
        self._confirm_at(order, T2)
        self.assertEqual(order.date_order, T1)
        # Производное поле ядра считается от сохранённой даты: срок поставки строки
        # нулевой, значит «Ожидаемая дата» равна дате заказа, а не моменту T2.
        self.assertEqual(order.expected_date, T1)

        self._cancel_and_reset(order)
        self._confirm_at(order, T3)
        self.assertEqual(order.date_order, T1)
        self.assertTrue(order.date_order_pinned)

    def test_second_confirm_call_on_confirmed_order_keeps_date(self):
        """Ядро разрешает action_confirm на уже подтверждённом заказе (запрещены
        только done и cancel, строки 840–841) и перештамповало бы дату. С модулем —
        нет."""
        order = self._new_order()
        self._confirm_at(order, T1)
        self._confirm_at(order, T2)
        self.assertEqual(order.date_order, T1)

    def test_date_given_at_creation_is_not_pinned(self):
        """Дата, переданная в create(), закреплённой НЕ считается: признак поднимает
        только write(). Первое подтверждение такую дату перезаписывает — как в ядре."""
        order = self._new_order(date_order=MANUAL)
        self.assertEqual(order.date_order, MANUAL)
        self.assertFalse(order.date_order_pinned)
        self._confirm_at(order, T1)
        self.assertEqual(order.date_order, T1)
        self.assertTrue(order.date_order_pinned)

    def test_order_created_as_confirmed_is_not_pinned(self):
        """Заказ, созданный сразу подтверждённым (так делает импорт истории), признака
        не получает: его повторное подтверждение ставит текущую дату."""
        order = self._new_order(state="sale", date_order=MANUAL)
        self.assertEqual(order.state, "sale")
        self.assertEqual(order.date_order, MANUAL)
        self.assertFalse(order.date_order_pinned)
        self._cancel_and_reset(order)
        self._confirm_at(order, T1)
        self.assertEqual(order.date_order, T1)

    def test_batch_confirmation_of_pinned_and_fresh_orders(self):
        """Подтверждение пачкой: у закреплённого заказа дата прежняя, у нового — «сейчас»."""
        pinned = self._new_order()
        self._confirm_at(pinned, T1)
        self._cancel_and_reset(pinned)
        fresh = self._new_order()

        self._confirm_at(pinned | fresh, T2)
        self.assertEqual(pinned.date_order, T1)
        self.assertEqual(fresh.date_order, T2)
        self.assertTrue(pinned.date_order_pinned)
        self.assertTrue(fresh.date_order_pinned)

    def test_copy_starts_unpinned(self):
        """Копия подтверждённого заказа — новое предложение: признак не копируется,
        первое подтверждение копии ставит свою дату."""
        order = self._new_order()
        self._confirm_at(order, T1)
        duplicate = order.copy()
        self.assertEqual(duplicate.state, "draft")
        self.assertFalse(duplicate.date_order_pinned)
        self.assertNotEqual(duplicate.date_order, T1)
        self._confirm_at(duplicate, T2)
        self.assertEqual(duplicate.date_order, T2)
        self.assertEqual(order.date_order, T1)
