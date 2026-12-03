# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""Движок сопоставления «документ поставщика ↔ заказ на закупку».

Вынесен абстрактной моделью (без своей таблицы), чтобы его переиспользовали:
визард «Связать с заказом» (wizard/purchase_bill_link_wizard.py) — заход 1;
будущая колонка «Заказ» в мастере импорта УПД (alphapi_edi_diadoc) — заход 2,
мягким мостом `if "purchase.bill.match" in self.env`; возможный автосинк.

Никакой нечёткой логики (сравнения наименований, «похоже подходит») —
только точные совпадения по сумме/продукту/единственности, иначе решение
остаётся за человеком. Это осознанное решение плана: цена ложной уверенности
(привязка не к тому заказу) выше цены лишнего клика в визарде.
"""
from odoo import api, models, _
from odoo.exceptions import UserError


class PurchaseBillMatch(models.AbstractModel):
    _name = "purchase.bill.match"
    _description = "Сопоставление документа поставщика и заказа на закупку"

    # ------------------------------------------------------------------
    # Подбор заказа
    # ------------------------------------------------------------------
    @api.model
    def candidate_orders(self, move):
        """Все заказы-кандидаты для документа `move` (`account.move`,
        `in_invoice`): тот же контрагент (с учётом иерархии карточек), в
        статусе подтверждён/выполнен, та же компания и валюта.

        Набор НАМЕРЕННО полный, включая заказы, уже закрытые счетами: это
        источник домена для ручного выбора в визарде, а связать документ с
        закрытым заказом — законный случай (вторая УПД по тому же заказу,
        разбор задвоения). Отсев закрытых — забота `suggest_order`, который
        отвечает за АВТОподстановку.

        Сортировка — сначала заказы «к выставлению счёта». На порядок в
        выпадающем списке она не влияет (Odoo строит его своим `name_search`
        по `_order` модели); нужна тем, кто читает результат движка
        программно — визард и будущая колонка «Заказ» в мастере импорта УПД.
        Чтобы список был читаем человеком, визард показывает статус заказа
        прямо в названии (см. `models/purchase_order.py`)."""
        move.ensure_one()
        partner = move.commercial_partner_id
        if not partner:
            return self.env["purchase.order"]
        domain = [
            ("partner_id", "child_of", partner.id),
            ("state", "in", ("purchase", "done")),
            ("company_id", "=", move.company_id.id),
            ("currency_id", "=", move.currency_id.id),
        ]
        orders = self.env["purchase.order"].search(domain)
        return orders.sorted(key=lambda o: o.invoice_status != "to invoice")

    @api.model
    def suggest_order(self, move):
        """Заказ для автоподстановки в шапку визарда — recordset(1) или
        пустой recordset. Автовыбор ТОЛЬКО когда ОТКРЫТЫЙ кандидат
        единственный и его итог БЕЗ НАЛОГА совпадает с итогом документа без
        налога до копейки (частичная поставка под этот критерий не попадает
        и остаётся ручным выбором — намеренно, без «похоже подходит»).

        «Открытый» = `invoice_status != 'invoiced'`. Полностью закрытые
        счетами заказы из проверки «ровно один кандидат» исключены: иначе
        история поставщика глушит автоподстановку навсегда. Пример из
        практики, с которого правка и началась: у поставщика шесть заказов,
        пять закрыты, шестой — ровно по документу, а визард открывался
        пустым, потому что кандидатов формально шесть.

        Отбрасываем именно `invoiced`, а НЕ «всё кроме to invoice»: у товара
        с контролем «по полученному» и неоформленной приёмкой штатный статус
        заказа — `no` («нечего выставлять»), и такой заказ модуль
        обслуживает осознанно (см. `receive_pending` в визарде). Сужение до
        `to invoice` выключило бы автоподстановку ровно для этого случая.

        Сравниваем `amount_untaxed`, не `amount_total`: на практике
        встречаются заказы с налогом, документы по ним — без, и сравнение
        по гросс-сумме тогда никогда не совпадёт, хотя по существу заказ и
        документ — один и тот же."""
        move.ensure_one()
        candidates = self.candidate_orders(move).filtered(
            lambda o: o.invoice_status != "invoiced")
        if len(candidates) != 1:
            return self.env["purchase.order"]
        order = candidates
        if abs(order.amount_untaxed - move.amount_untaxed) < 0.01:
            return order
        return self.env["purchase.order"]

    # ------------------------------------------------------------------
    # Сопоставление строк
    # ------------------------------------------------------------------
    @api.model
    def suggest_line_map(self, order, move_lines, taken_order_lines=None):
        """dict {move_line.id: purchase.order.line} — каждая строка заказа
        занимается не более одного раза. `move_lines` должны быть СТРОКАМИ
        БЕЗ УЖЕ СТОЯЩЕЙ СВЯЗИ (вызывающая сторона — wizard.default_get —
        сама решает, что делать со строками, у которых `purchase_line_id`
        уже стоит: их предлагать заново не нужно, это не наша забота).

        `taken_order_lines` — строки заказа, уже занятые ДРУГИМИ строками
        ЭТОГО ЖЕ документа (обычно — уже стоящей связью на другой строке).
        Их не предлагаем повторно: иначе одна строка заказа могла бы
        случайно попасть в подсказку сразу для двух разных строк документа.

        Три прохода по убыванию надёжности:

        1. совпадение суммы строки БЕЗ НАЛОГА (`price_subtotal` заказа
           против `price_subtotal` документа). Намеренно не `price_total`:
           на практике встречается сочетание «на строке заказа налог
           стоит, на строке документа — нет» (и наоборот), тогда сравнение
           по гросс-сумме либо не находит совпадение, либо совпадает
           случайно на другой строке. Чистая сумма от налоговой схемы не
           зависит;
        2. совпадение продукта (только если кандидат единственный —
           несколько строк на один продукт неоднозначны, оставляем человеку);
        3. единственная незанятая строка документа на единственную незанятую
           строку заказа.

        На каждом проходе кандидат отбрасывается, если категория единицы
        измерения строки заказа не совпадает с категорией строки документа —
        иначе штатный `_compute_qty_invoiced`/`_compute_quantity` роняет
        форму заказа `UserError`ом при несовместимых UoM.

        `move_lines` — строки документа СО СВОИМ display_type: в 16.0 это
        поле обязательное и у товарной строки равно `'product'`, а не
        `False` (как у строки заказа) — отфильтровываем именно так,
        `not l.display_type` здесь дал бы пустой набор.
        """
        if not order:
            return {}
        result = {}
        order_lines = order.order_line.filtered(lambda l: not l.display_type)
        move_left = move_lines.filtered(lambda l: l.display_type == "product")
        order_left = order_lines - (taken_order_lines or self.env["purchase.order.line"])

        def uom_ok(order_line, move_line):
            order_uom = order_line.product_uom
            doc_uom = move_line.product_uom_id
            if not order_uom or not doc_uom:
                return True
            return order_uom.category_id == doc_uom.category_id

        # Проход 1 — по сумме строки без налога.
        for move_line in list(move_left):
            doc_amount = move_line.price_subtotal
            match = None
            for order_line in order_left:
                if not uom_ok(order_line, move_line):
                    continue
                if abs(order_line.price_subtotal - doc_amount) < 0.01:
                    match = order_line
                    break
            if match is not None:
                result[move_line.id] = match
                order_left -= match
                move_left -= move_line

        # Проход 2 — по продукту (только однозначные кандидаты).
        for move_line in list(move_left):
            if not move_line.product_id:
                continue
            candidates = order_left.filtered(
                lambda l: l.product_id == move_line.product_id and uom_ok(l, move_line))
            if len(candidates) == 1:
                order_line = candidates
                result[move_line.id] = order_line
                order_left -= order_line
                move_left -= move_line

        # Проход 3 — единственная незанятая строка ↔ единственная незанятая.
        if len(move_left) == 1 and len(order_left) == 1:
            move_line = move_left
            order_line = order_left
            if uom_ok(order_line, move_line):
                result[move_line.id] = order_line

        return result

    # ------------------------------------------------------------------
    # Значения для строки поступления
    # ------------------------------------------------------------------
    @api.model
    def prepare_line_vals(self, order_line, move, move_line, doc_vals):
        """vals для строки поступления (пишутся через
        `move.write({"invoice_line_ids": [(1, line_id, vals)]})`, не через
        `line.write()` напрямую — см. wizard.action_apply). База — ШТАТНЫЙ
        `purchase.order.line._prepare_account_move_line(move)`: оттуда
        приезжают `analytic_distribution`, `product_uom_id`, `product_id` и
        сама связь `purchase_line_id` — переизобретать эту разметку руками
        не нужно и рискованно (правила меняются вместе с ядром при
        апдейте). Счёт этот метод в 16.0 НЕ возвращает — он пересчитается
        штатно из продукта строки, когда `product_id` меняется.

        `tax_ids` из заказа НАМЕРЕННО убираем и оставляем то, что уже стоит
        на строке документа: на практике встречаются заказы с налогом,
        документы — без (и наоборот), и применение налоговой схемы заказа
        поверх документа раздувает итог, хотя обещано «сумма документа не
        меняется ни на копейку». Синхронизация налогов заказ↔документ — не
        задача этого визарда. `discount` обнуляем явно: случайно оставшаяся
        на строке скидка тоже уводит сумму от `price_unit * quantity`.

        `move_line` — СУЩЕСТВУЮЩАЯ строка документа, в которую пишем vals:
        если на ней стоит налог с «включён в цену» (`price_include`),
        `doc_vals["price_unit"]` посчитан из `price_subtotal` (суммы БЕЗ
        налога) визардом, а с `price_include` штатный пересчёт снова
        накинет налог поверх — итог документа сдвинется. Случай редкий,
        но отказываем явно, а не тихо портим сумму.
        Визард (`wizard.action_apply`) ловит это как `UserError` и кладёт
        строку в «сопоставьте вручную» с этим же текстом причины — отдельной
        проверки в `_compute_plan` нет специально, чтобы причина отказа
        была одна и определялась в одном месте, а не дублировалась.

        Поверх подменяются `name`/`quantity`/`price_unit` значениями
        документа."""
        order_line.ensure_one()
        move_line.ensure_one()
        if move_line.tax_ids.filtered("price_include"):
            raise UserError(_(
                "На строке документа стоит налог «включён в цену» — "
                "автоматический пересчёт суммы здесь ненадёжен. Сопоставьте "
                "эту строку вручную."))
        vals = order_line._prepare_account_move_line(move)
        # display_type штатно приходит False, но писать его в write() на уже
        # существующую строку — лишний риск наткнуться на констрейнт
        # display_type; сама строка поступления никогда не является
        # секцией/примечанием (уже отфильтровано на шаге сборки визарда).
        vals.pop("display_type", None)
        vals.pop("tax_ids", None)
        vals.update({
            "name": doc_vals.get("name") or vals.get("name"),
            "quantity": doc_vals["quantity"],
            "price_unit": doc_vals["price_unit"],
            "discount": 0.0,
        })
        return vals
