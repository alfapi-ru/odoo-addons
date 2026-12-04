# -*- coding: utf-8 -*-
import importlib
from unittest.mock import patch

from odoo.modules.module import get_manifest
from odoo.tests.common import tagged

from .. import hooks
from ..hooks import post_init_pin_confirmed_orders
from .common import T1, T2, T3, SaleOrderDateCase

MODULE = __name__.split(".")[2]


@tagged("post_install", "-at_install")
class TestPostInitHook(SaleOrderDateCase):
    """Хук установки: что он помечает и чего не трогает."""

    def _forget_pins(self, orders, value):
        """Вернуть заказы в состояние «модуля ещё не было»: признак пуст.

        ``value`` — ``None`` или ``False``: в столбце, только что добавленном в
        таблицу, стоит NULL, но хук обязан понимать оба значения.
        """
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE sale_order SET date_order_pinned = %s WHERE id IN %s",
            (value, tuple(orders.ids)),
        )
        orders.invalidate_recordset(["date_order_pinned"])

    def _write_marks(self, orders):
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT id, write_date, write_uid FROM sale_order WHERE id IN %s",
            (tuple(orders.ids),),
        )
        return {row[0]: row[1:] for row in self.env.cr.fetchall()}

    def test_manifest_points_to_the_hook(self):
        """В манифесте назван именно этот хук, и он достаётся из пакета модуля."""
        hook_name = get_manifest(MODULE)["post_init_hook"]
        self.assertEqual(hook_name, "post_init_pin_confirmed_orders")
        package = importlib.import_module("odoo.addons.%s" % MODULE)
        self.assertIs(getattr(package, hook_name), post_init_pin_confirmed_orders)

    def test_hook_pins_confirmed_and_locked_orders_only(self):
        """Заказы, заведённые до установки: хук закрепляет дату у sale и done,
        предложение и отменённый заказ не трогает. Меняется только признак: ни дата
        заказа, ни write_date не затрагиваются."""
        quotation = self._new_order()
        confirmed = self._new_order()
        locked = self._new_order()
        cancelled = self._new_order()
        self._confirm_at(confirmed | locked | cancelled, T1)
        locked.action_done()
        cancelled.with_context(disable_cancel_warning=True).action_cancel()
        orders = quotation | confirmed | locked | cancelled
        self.assertEqual(orders.mapped("state"), ["draft", "sale", "done", "cancel"])

        self._forget_pins(confirmed | cancelled, None)
        self._forget_pins(quotation | locked, False)
        self.assertEqual(orders.mapped("date_order_pinned"), [False, False, False, False])
        dates_before = orders.mapped("date_order")
        write_marks_before = self._write_marks(orders)

        post_init_pin_confirmed_orders(self.env.cr, self.registry)

        self.assertFalse(quotation.date_order_pinned)
        self.assertTrue(confirmed.date_order_pinned)
        self.assertTrue(locked.date_order_pinned)
        self.assertFalse(cancelled.date_order_pinned)
        self.assertEqual(orders.mapped("date_order"), dates_before)
        self.assertEqual(self._write_marks(orders), write_marks_before)

        # Ради чего хук: заказ, подтверждённый до установки, переживает повторное
        # подтверждение с прежней датой.
        self._cancel_and_reset(confirmed)
        self._confirm_at(confirmed, T2)
        self.assertEqual(confirmed.date_order, T1)

        # Граница хука: заказ, который на момент установки был отменён, остаётся
        # незакреплённым — его повторное подтверждение ставит текущую дату.
        cancelled.action_draft()
        self._confirm_at(cancelled, T3)
        self.assertEqual(cancelled.date_order, T3)

    def test_without_hook_old_order_is_restamped(self):
        """Контрольный опыт к предыдущему тесту: без хука заказ, подтверждённый до
        установки, при повторном подтверждении получил бы новую дату."""
        order = self._new_order()
        self._confirm_at(order, T1)
        self._forget_pins(order, None)

        self._cancel_and_reset(order)
        self._confirm_at(order, T2)
        self.assertEqual(order.date_order, T2)

    def test_hook_reports_the_number_of_marked_orders(self):
        """Хук помечает заказы всей базы одним запросом и пишет их число в журнал.
        Считаем по базе, а не по своим заказам: на непустой базе найдутся и чужие."""
        order = self._new_order()
        self._confirm_at(order, T1)
        self._forget_pins(order, None)
        self.env.cr.execute(
            "SELECT count(*) FROM sale_order"
            " WHERE state IN ('sale', 'done') AND date_order_pinned IS NOT TRUE"
        )
        expected = self.env.cr.fetchone()[0]
        self.assertGreaterEqual(expected, 1)

        with patch.object(hooks._logger, "info") as log_info:
            post_init_pin_confirmed_orders(self.env.cr, self.registry)

        log_info.assert_called_once()
        self.assertEqual(log_info.call_args.args[1:], (expected,))
        self.env.cr.execute(
            "SELECT count(*) FROM sale_order"
            " WHERE state IN ('sale', 'done') AND date_order_pinned IS NOT TRUE"
        )
        self.assertEqual(self.env.cr.fetchone()[0], 0)

    def test_hook_is_idempotent(self):
        """Повторный запуск ничего не меняет и не снимает уже стоящий признак."""
        confirmed = self._new_order()
        quotation = self._new_order()
        self._confirm_at(confirmed, T1)
        self.assertTrue(confirmed.date_order_pinned)

        post_init_pin_confirmed_orders(self.env.cr, self.registry)
        post_init_pin_confirmed_orders(self.env.cr, self.registry)

        self.assertTrue(confirmed.date_order_pinned)
        self.assertFalse(quotation.date_order_pinned)
        self.assertEqual(confirmed.date_order, T1)
