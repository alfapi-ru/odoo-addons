# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""Тесты движка сопоставления и визарда. Не просто smoke — визард пишет
purchase_line_id и двигает qty_invoiced заказа (ДАННЫЕ), поэтому тестируем
бизнес-логику, а не только «модуль установился».

Важная деталь базы 16.0, из-за которой изначальная версия этих тестов не
запускалась бы: `account.move.line.display_type` — обязательное поле, у
товарной строки оно равно `'product'`, а не `False` (то значение — только у
строк заказа `purchase.order.line`). Фильтры по нему в тестах и в самом
модуле держим раздельными для двух моделей."""
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from .common import (
    ensure_accounting,
    ensure_company_country,
    new_purchase_tax,
    purchase_journal,
)


@tagged("post_install", "-at_install")
class TestPurchaseBillLink(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        # Чистая база: ни страны у компании, ни счетов, ни журнала закупок —
        # создаём недостающее. На базе с планом счетов здесь ничего не
        # создаётся (см. tests/common.py).
        ensure_company_country(cls.env, cls.company)
        accounts = ensure_accounting(cls.env, cls.company)
        cls.expense_account = accounts["expense"]
        cls.journal = purchase_journal(cls.env, cls.company)
        cls.partner = cls.env["res.partner"].create({
            "name": "ООО Тестовый Поставщик", "is_company": True,
        })
        cls.uom_unit = cls.env.ref("uom.product_uom_unit")
        cls.uom_kg = cls.env.ref("uom.product_uom_kgm")

        cls.product = cls.env["product.product"].create({
            "name": "Товар тестовый",
            "purchase_method": "purchase",
            "uom_id": cls.uom_unit.id,
            "uom_po_id": cls.uom_unit.id,
            "property_account_expense_id": cls.expense_account.id,
        })
        # Товар в килограммах — для проверки отбраковки по категории единицы
        # измерения. Поставить «кг» строке счёта с товаром в штуках нельзя:
        # актуальная Odoo 16 отвергает такую строку собственной проверкой.
        cls.product_kg = cls.env["product.product"].create({
            "name": "Товар тестовый весовой",
            "purchase_method": "purchase",
            "uom_id": cls.uom_kg.id,
            "uom_po_id": cls.uom_kg.id,
            "property_account_expense_id": cls.expense_account.id,
        })
        cls.product_other = cls.env["product.product"].create({
            "name": "Товар тестовый другой",
            "purchase_method": "purchase",
            "uom_id": cls.uom_unit.id,
            "uom_po_id": cls.uom_unit.id,
            "property_account_expense_id": cls.expense_account.id,
        })

    # ------------------------------------------------------------ helpers
    def _make_order(self, product, qty, price_unit, purchase_method=None,
                     confirm=True, taxes=None):
        if purchase_method:
            product.purchase_method = purchase_method
        order = self.env["purchase.order"].create({
            "partner_id": self.partner.id,
            "order_line": [(0, 0, {
                "product_id": product.id,
                "name": product.name,
                "product_qty": qty,
                "product_uom": product.uom_po_id.id,
                "price_unit": price_unit,
                "date_planned": "2026-01-01 00:00:00",
                "taxes_id": [(6, 0, taxes.ids)] if taxes else [(6, 0, [])],
            })],
        })
        if confirm:
            order.button_confirm()
        return order

    def _make_bill(self, product, qty, price_unit):
        move = self.env["account.move"].create({
            "move_type": "in_invoice",
            "partner_id": self.partner.id,
            "invoice_date": "2026-01-05",
            "journal_id": self.journal.id,
            "invoice_line_ids": [(0, 0, {
                "product_id": product.id,
                "name": product.name,
                "quantity": qty,
                "price_unit": price_unit,
                "product_uom_id": product.uom_id.id,
                "tax_ids": [(6, 0, [])],
                "account_id": self.expense_account.id,
            })],
        })
        return move

    def _open_wizard(self, move):
        return self.env["purchase.bill.link.wizard"].with_context(
            active_id=move.id, active_model="account.move").create({})

    @staticmethod
    def _order_name(order, **context):
        """Название заказа так, как его получает веб-клиент: `name_get()`
        под заданным контекстом."""
        return dict(order.with_context(**context).name_get())[order.id]

    # ------------------------------------------------------------ сценарии
    def test_1to1_match_sets_purchase_line_and_qty_invoiced(self):
        order = self._make_order(self.product, 5, 100.0)
        move = self._make_bill(self.product, 5, 100.0)

        wiz = self._open_wizard(move)
        self.assertEqual(wiz.purchase_order_id, order)  # единственный кандидат, сумма сошлась
        self.assertEqual(len(wiz.line_ids), 1)
        self.assertEqual(wiz.line_ids.purchase_line_id, order.order_line)
        self.assertTrue(wiz.line_ids.can_apply)

        wiz.action_apply()
        self.assertEqual(move.invoice_line_ids.purchase_line_id, order.order_line)
        self.assertAlmostEqual(order.order_line.qty_invoiced, 5.0)
        self.assertEqual(move.invoice_origin, order.name)
        self.assertAlmostEqual(move.amount_total, 500.0, places=2)  # сумма не изменилась

    def test_quantity_from_order_vs_document(self):
        order = self._make_order(self.product, 10, 50.0)   # остаток 10, заказ на 500
        move = self._make_bill(self.product, 8, 50.0)       # документ на 400 — частично
        wiz = self._open_wizard(move)
        # Автоподбор не сработал (итог не совпал) — сопоставляем вручную.
        self.assertFalse(wiz.purchase_order_id)
        line = wiz.line_ids
        line.purchase_line_id = order.order_line
        line.order_id = order

        self.assertEqual(line.qty_source, "order")
        self.assertAlmostEqual(line.computed_quantity, 10.0)   # остаток заказа
        self.assertAlmostEqual(line.computed_price_unit, 40.0)  # 400 / 10
        self.assertIn("должны совпадать", line.note or "")

        line.qty_source = "doc"
        self.assertAlmostEqual(line.computed_quantity, 8.0)
        self.assertAlmostEqual(line.computed_price_unit, 50.0)  # 400 / 8

        wiz.action_apply()
        self.assertAlmostEqual(move.invoice_line_ids.quantity, 8.0)
        self.assertAlmostEqual(move.invoice_line_ids.price_unit, 50.0)
        self.assertAlmostEqual(move.amount_total, 400.0, places=2)

    def test_amount_tolerance_is_strict_half_cent(self):
        """100.00 / 3 = 33.33; 33.33 * 3 = 99.99 — расхождение ровно 0.01.
        Порог сведения должен ловить именно это (не пропускать «почти
        сошлось»): строка помечается «сопоставьте вручную», связь не
        применяется. Значения doc_amount/doc_quantity выставлены на строке
        визарда напрямую (не через создание move) — так граничный случай
        проверяется точно, без сюрпризов округления при создании счёта."""
        order = self._make_order(self.product, 3, 33.34)
        move = self._make_bill(self.product, 3, 33.34)
        wiz = self._open_wizard(move)
        line = wiz.line_ids
        line.purchase_line_id = order.order_line
        line.order_id = order
        line.qty_source = "doc"
        line.doc_quantity = 3.0
        line.doc_amount = 100.0
        self.assertFalse(line.can_apply)
        self.assertIn("не сводится", line.note or "")

    def test_uom_category_mismatch_excludes_candidate(self):
        """Отбраковка проверяется напрямую на движке (`suggest_line_map`),
        а не косвенно через визард — так видно, что причина именно в
        категории UoM, а не в случайном совпадении/несовпадении сумм.

        Строка заказа — в штуках, строка документа — товар в килограммах,
        суммы равны. Контрольная пара: другой товар, но тоже в штуках, с той
        же суммой — он сопоставляется (по сумме), значит, первую строку
        отсекла именно категория единицы, а не различие товаров."""
        Match = self.env["purchase.bill.match"]
        order = self._make_order(self.product, 5, 100.0)
        control = self._make_bill(self.product_other, 5, 100.0)
        self.assertEqual(
            Match.suggest_line_map(order, control.invoice_line_ids),
            {control.invoice_line_ids.id: order.order_line})

        move = self._make_bill(self.product_kg, 5, 100.0)
        line_map = Match.suggest_line_map(order, move.invoice_line_ids)
        self.assertEqual(line_map, {})

        # И на уровне визарда: строка открывается, но без связи.
        wiz = self._open_wizard(move)
        self.assertFalse(wiz.line_ids.purchase_line_id)

    def test_receive_policy_warning_not_blocking(self):
        order = self._make_order(self.product, 5, 100.0, purchase_method="receive")
        move = self._make_bill(self.product, 5, 100.0)
        wiz = self._open_wizard(move)
        line = wiz.line_ids
        if not line.purchase_line_id:
            line.purchase_line_id = order.order_line
            line.order_id = order
        self.assertTrue(line.can_apply)
        self.assertIn("Контроль по полученному", line.note or "")
        wiz.action_apply()
        self.assertEqual(move.invoice_line_ids.purchase_line_id, order.order_line)

    def test_order_tax_does_not_leak_into_document_total(self):
        """На практике строки заказов бывают с налогом, строки поступлений
        — без. Применение не должно подмешать налог заказа в документ и
        раздуть итог."""
        tax = new_purchase_tax(
            self.env, self.company, "Тестовый НДС 20% (закупка)", 20.0)
        order = self._make_order(self.product, 5, 100.0, taxes=tax)
        self.assertAlmostEqual(order.order_line.price_subtotal, 500.0, places=2)
        self.assertAlmostEqual(order.order_line.price_total, 600.0, places=2)

        move = self._make_bill(self.product, 5, 100.0)  # без налога
        self.assertAlmostEqual(move.amount_total, 500.0, places=2)

        wiz = self._open_wizard(move)
        line = wiz.line_ids
        # Автоподбор строки — по сумме БЕЗ налога (500 == 500), несмотря на
        # разные price_total (600 против 500).
        self.assertEqual(line.purchase_line_id, order.order_line)

        wiz.action_apply()
        self.assertFalse(move.invoice_line_ids.tax_ids)          # налог заказа не приехал
        self.assertAlmostEqual(move.amount_total, 500.0, places=2)  # итог не изменился

    def test_existing_link_survives_apply_when_not_suggested(self):
        """Критичный сценарий из ревью: у поставщика появляется ВТОРОЙ
        заказ-кандидат → suggest_order больше не укажет ни на один (их два),
        а suggest_line_map для уже связанной строки вообще не вызывается.
        Существующая связь (`purchase_line_id`, `qty_invoiced`) обязана
        остаться нетронутой после «Применить», а не стереться из-за того,
        что мы её просто не подставили заново."""
        order = self._make_order(self.product, 5, 100.0)
        move = self._make_bill(self.product, 5, 100.0)
        wiz = self._open_wizard(move)
        wiz.action_apply()
        self.assertEqual(move.invoice_line_ids.purchase_line_id, order.order_line)
        self.assertAlmostEqual(order.order_line.qty_invoiced, 5.0)

        # Второй заказ-кандидат у того же поставщика — suggest_order больше
        # не может выбрать однозначно (кандидатов двое).
        self._make_order(self.product, 3, 100.0)
        self.assertFalse(self.env["purchase.bill.match"].suggest_order(move))

        wiz2 = self._open_wizard(move)
        self.assertEqual(len(wiz2.candidate_order_ids), 2)
        line2 = wiz2.line_ids
        # Критично: ячейка НЕ пустая, хотя suggest_order/suggest_line_map
        # сами по себе её бы не подсказали.
        self.assertEqual(line2.purchase_line_id, order.order_line)
        self.assertEqual(line2.initial_purchase_line_id, order.order_line)

        wiz2.action_apply()  # ничего не меняли — строка должна остаться как есть
        self.assertEqual(move.invoice_line_ids.purchase_line_id, order.order_line)
        self.assertAlmostEqual(order.order_line.qty_invoiced, 5.0)  # не стёрлось

    def test_reapply_does_not_duplicate(self):
        order = self._make_order(self.product, 5, 100.0)
        move = self._make_bill(self.product, 5, 100.0)
        wiz = self._open_wizard(move)
        wiz.action_apply()
        self.assertEqual(move.invoice_origin, order.name)

        # После первого применения остаток по заказу — 0, поэтому во втором
        # заходе явно берём количество «из документа», иначе «Из заказа»
        # честно откажет (0 к записи) и ничего не докажет про идемпотентность.
        wiz2 = self._open_wizard(move)
        line2 = wiz2.line_ids
        line2.purchase_line_id = order.order_line
        line2.order_id = order
        line2.qty_source = "doc"
        wiz2.action_apply()

        self.assertEqual(move.invoice_origin, order.name)  # не задвоилось
        self.assertAlmostEqual(order.order_line.qty_invoiced, 5.0)  # не удвоилось

    def test_clear_link_removes_purchase_line_and_invoice_origin(self):
        order = self._make_order(self.product, 5, 100.0)
        move = self._make_bill(self.product, 5, 100.0)
        wiz = self._open_wizard(move)
        wiz.action_apply()
        self.assertTrue(move.invoice_line_ids.purchase_line_id)
        self.assertEqual(move.invoice_origin, order.name)

        wiz2 = self._open_wizard(move)
        line2 = wiz2.line_ids
        line2.purchase_line_id = False  # пустой выбор — осознанное снятие связи
        wiz2.action_apply()

        self.assertFalse(move.invoice_line_ids.purchase_line_id)
        self.assertFalse(move.invoice_origin)

    def test_closed_orders_do_not_block_autosuggest(self):
        """Случай из практики: у поставщика шесть заказов, пять закрыты
        счетами, шестой — ровно по документу. Проверка «ровно один кандидат»
        обязана считать только незакрытые, иначе история поставщика глушит
        автоподстановку навсегда."""
        old_order = self._make_order(self.product, 5, 100.0)
        old_bill = self._make_bill(self.product, 5, 100.0)
        self._open_wizard(old_bill).action_apply()
        self.assertEqual(old_order.invoice_status, "invoiced")  # закрыт

        order = self._make_order(self.product, 2, 300.0)
        move = self._make_bill(self.product, 2, 300.0)
        self.assertEqual(len(self.env["purchase.bill.match"].candidate_orders(move)), 2)

        wiz = self._open_wizard(move)
        self.assertEqual(wiz.purchase_order_id, order)      # закрытый не помешал
        self.assertEqual(wiz.line_ids.purchase_line_id, order.order_line)
        wiz.action_apply()
        self.assertEqual(move.invoice_line_ids.purchase_line_id, order.order_line)

    def test_receive_policy_order_still_autosuggested(self):
        """Отбраковываем именно `invoiced`, а не «всё кроме to invoice»: у
        товара «по полученному» с неоформленной приёмкой статус заказа —
        `no`, и автоподстановка для него обязана остаться."""
        order = self._make_order(self.product, 5, 100.0, purchase_method="receive")
        self.assertEqual(order.invoice_status, "no")
        move = self._make_bill(self.product, 5, 100.0)
        wiz = self._open_wizard(move)
        self.assertEqual(wiz.purchase_order_id, order)
        self.assertEqual(wiz.line_ids.purchase_line_id, order.order_line)

    def test_manual_order_choice_suggests_lines(self):
        """Ручной выбор заказа в шапке обязан подобрать строки — иначе
        визард бесполезен всюду, где автоподстановка не сработала (частичная
        поставка, несколько открытых заказов)."""
        order_a = self._make_order(self.product, 10, 50.0)   # 500
        order_b = self._make_order(self.product, 4, 100.0)   # 400
        move = self._make_bill(self.product, 4, 100.0)       # 400

        wiz = self._open_wizard(move)
        self.assertFalse(wiz.purchase_order_id)              # два открытых кандидата
        self.assertFalse(wiz.line_ids.purchase_line_id)

        wiz.purchase_order_id = order_b
        wiz._onchange_purchase_order_id()
        line = wiz.line_ids
        self.assertEqual(line.purchase_line_id, order_b.order_line)
        self.assertEqual(line.suggested_purchase_line_id, order_b.order_line)
        self.assertEqual(line.order_id, order_b)
        self.assertTrue(line.can_apply)

        # Передумали: сменили заказ в шапке — НАША прошлая подсказка
        # пересобирается под новый заказ, а не остаётся от старого.
        wiz.purchase_order_id = order_a
        wiz._onchange_purchase_order_id()
        self.assertNotEqual(line.purchase_line_id, order_b.order_line)
        self.assertEqual(line.order_id, order_a)

        wiz.action_apply()
        self.assertEqual(move.invoice_line_ids.purchase_line_id, order_a.order_line)

    def test_manual_line_choice_survives_order_switch(self):
        """Смена заказа в шапке пересобирает только СВОЮ подсказку. Строку,
        которую пользователь выбрал руками, трогать нельзя — иначе ручная
        работа по документу с несколькими строками теряется от одного клика
        в шапке."""
        order_a = self._make_order(self.product, 5, 100.0)
        order_b = self._make_order(self.product, 7, 100.0)
        move = self._make_bill(self.product, 5, 100.0)

        wiz = self._open_wizard(move)
        line = wiz.line_ids
        line.purchase_line_id = order_a.order_line   # ручной выбор
        line.order_id = order_a
        self.assertFalse(line.suggested_purchase_line_id)

        wiz.purchase_order_id = order_b
        wiz._onchange_purchase_order_id()
        self.assertEqual(line.purchase_line_id, order_a.order_line)  # не сбито
        self.assertEqual(line.order_id, order_a)

    def test_existing_link_survives_order_switch(self):
        """То же для связи, стоявшей в базе до открытия визарда: сменой
        заказа в шапке её снять нельзя, только явным пустым выбором."""
        order = self._make_order(self.product, 5, 100.0)
        move = self._make_bill(self.product, 5, 100.0)
        self._open_wizard(move).action_apply()
        self.assertEqual(move.invoice_line_ids.purchase_line_id, order.order_line)

        other = self._make_order(self.product, 3, 100.0)
        wiz2 = self._open_wizard(move)
        line2 = wiz2.line_ids
        self.assertEqual(line2.initial_purchase_line_id, order.order_line)

        wiz2.purchase_order_id = other
        wiz2._onchange_purchase_order_id()
        self.assertEqual(line2.purchase_line_id, order.order_line)  # не сбито

    def test_order_name_shows_bill_status_only_in_wizard(self):
        """Статус в названии заказа — только под контекстным флагом визарда;
        в остальной системе номер заказа не меняется.

        Проверяем `name_get()`, а не `display_name`: метку дописывает
        переопределённый `name_get` модуля, и веб-клиент зовёт именно его — с
        контекстом поля — и для выпадающего списка (`name_search`), и для уже
        выбранного значения. `display_name` — вычисляемое поле, кеш которого
        от этого контекстного флага не зависит: прочитанное без флага значение
        вернулось бы и под флагом, и тест проверял бы кеш, а не модуль."""
        order = self._make_order(self.product, 5, 100.0)
        plain = self._order_name(order)
        self.assertNotIn("—", plain)                     # без флага — как прежде
        labelled = self._order_name(order, purchase_bill_link_show_status=1)
        self.assertEqual(labelled, "%s — к выставлению счёта" % plain)

        # Когда у заказа заполнен partner_ref, штатный name_get уже дописывает
        # его В СКОБКАХ. Метка обязана оставаться читаемой (через тире), а не
        # давать вторые скобки подряд.
        order.partner_ref = "Счёт № 101 от 15.01.2026"
        with_ref = self._order_name(order)
        self.assertIn("(Счёт № 101 от 15.01.2026)", with_ref)
        self.assertEqual(
            self._order_name(order, purchase_bill_link_show_status=1),
            "%s — к выставлению счёта" % with_ref)

        # Остальные статусы — теми же метками.
        order.invoice_status = "invoiced"
        self.assertEqual(
            self._order_name(order, purchase_bill_link_show_status=1),
            "%s — выставлен счёт" % with_ref)
        order.invoice_status = "no"
        self.assertEqual(
            self._order_name(order, purchase_bill_link_show_status=1),
            "%s — счёт не выставлялся" % with_ref)

    def test_readonly_line_fields_are_force_saved_in_view(self):
        """Страж регрессии для находки 16.0.1.2.0: readonly-поля строки
        визарда веб-клиент на сервер не отправляет, поэтому каждое, чьё
        значение обязано доехать, должно нести во вью `force_save="1"`. Без
        этого «Применить» падало «обязательное поле не задано (move_line_id)»
        — а тесты, работающие через ORM, этого не видят в принципе. Проверяем
        сам текст вью: другого способа поймать класс «поле не доехало с
        формы» без браузера у нас нет."""
        arch = self.env.ref(
            "alphapi_purchase_bill_link.view_purchase_bill_link_wizard_form").arch_db
        must_survive = ("move_line_id", "name", "doc_quantity", "doc_amount",
                        "initial_purchase_line_id", "suggested_purchase_line_id")
        for field_name in must_survive:
            marker = 'name="%s"' % field_name
            start = arch.find(marker)
            self.assertNotEqual(start, -1, "поле %s пропало из вью" % field_name)
            tag_end = arch.find("/>", start)
            self.assertIn(
                'force_save="1"', arch[start:tag_end],
                "поле %s объявлено readonly и без force_save — его значение не "
                "доедет до сервера из формы" % field_name)

    def test_warning_summary_splits_blocking_and_advisory(self):
        """Сводка под таблицей: блокирующая причина и обычное предупреждение
        не должны смешиваться в одну кучу."""
        order = self._make_order(self.product, 10, 50.0)   # остаток 10, 500
        move = self._make_bill(self.product, 8, 50.0)       # документ 400
        wiz = self._open_wizard(move)
        line = wiz.line_ids
        line.purchase_line_id = order.order_line
        line.order_id = order
        self.assertTrue(line.can_apply)
        summary = wiz.warning_summary or ""
        self.assertIn("Связь встанет, но проверьте", summary)
        self.assertIn("должны совпадать", summary)
        self.assertNotIn("применена НЕ будет", summary)

        # Делаем строку блокирующей: сумма не сводится с количеством.
        line.qty_source = "doc"
        line.doc_quantity = 3.0
        line.doc_amount = 100.0
        self.assertFalse(line.can_apply)
        summary = wiz.warning_summary or ""
        self.assertIn("применена НЕ будет", summary)
        self.assertIn("не сводится", summary)

    def test_apply_refuses_line_without_move_line(self):
        """Человеческое сообщение вместо системной «обязательное поле не
        задано», если строка визарда всё же приехала без привязки."""
        order = self._make_order(self.product, 5, 100.0)
        move = self._make_bill(self.product, 5, 100.0)
        wiz = self._open_wizard(move)
        self.assertEqual(wiz.line_ids.purchase_line_id, order.order_line)
        # Строку без привязки воспроизводим в кеше ORM: записать такое в базу
        # нельзя, колонка обязательная (NOT NULL), и прямой UPDATE база
        # отвергает.
        wiz.line_ids._cache["move_line_id"] = None
        self.assertFalse(wiz.line_ids.move_line_id)
        with self.assertRaises(UserError) as err:
            wiz.action_apply()
        self.assertIn("откройте", str(err.exception))

    def test_no_candidates_wizard_opens_without_error(self):
        other_partner = self.env["res.partner"].create({
            "name": "ООО Без Заказов", "is_company": True,
        })
        move = self.env["account.move"].create({
            "move_type": "in_invoice",
            "partner_id": other_partner.id,
            "invoice_date": "2026-01-05",
            "journal_id": self.journal.id,
            "invoice_line_ids": [(0, 0, {
                "product_id": self.product.id,
                "name": self.product.name,
                "quantity": 1,
                "price_unit": 10.0,
                "account_id": self.expense_account.id,
                "tax_ids": [(6, 0, [])],
            })],
        })
        wiz = self._open_wizard(move)
        self.assertFalse(wiz.purchase_order_id)
        self.assertEqual(len(wiz.line_ids), 1)
        self.assertFalse(wiz.line_ids.purchase_line_id)
