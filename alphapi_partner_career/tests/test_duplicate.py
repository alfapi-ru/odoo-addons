# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak) <tech@alfapi.ru>
# License LGPL-3.
"""Штатное «Дублировать» на карточке контакта при установленном модуле.

Модуль переопределяет copy_data: в значения копии всегда подмешивается пустое
поле сторонней сборки (см. VENDOR_FIELD). Есть ли такое поле в базе, тест
выясняет сам и проверяет обе ветки: копирование обязано работать у обычного
пользователя и там, где поле есть, и там, где его нет.
"""
import base64

from odoo.tests.common import Form, tagged

from .common import CareerCase, VENDOR_FIELD


@tagged("post_install", "-at_install")
class TestDuplicate(CareerCase):

    def test_duplicate_plain_contact(self):
        """Обычная карточка вне цепочки дублируется обычным пользователем;
        копия — самостоятельная карточка без карьерных полей."""
        card = self.person(
            "Тест карьеры: Копиров", self.org_a, email="career.copy@example.com",
            function="Инженер", category_id=[(6, 0, self.tag_plain.ids)])
        if self.has_vendor_field:
            # у оригинала поле заполнено — в копию оно попасть не должно
            card.sudo().write({VENDOR_FIELD: base64.b64encode(b"career-test")})

        copy = card.copy()

        self.assertNotEqual(copy, card)
        self.assertTrue(copy.active)
        self.assertTrue(copy.name.startswith(card.name))
        self.assertEqual(copy.parent_id, self.org_a)
        self.assertEqual(copy.email, "career.copy@example.com")
        self.assertEqual(copy.function, "Инженер")
        self.assertEqual(copy.category_id, self.tag_plain)
        self.assertFalse(copy.career_root_id)
        self.assertFalse(copy.employment_date_start)
        self.assertFalse(copy.employment_date_end)
        self.assertEqual(copy.career_count, 0)
        if self.has_vendor_field:
            self.assertFalse(copy.sudo()[VENDOR_FIELD])
            self.assertTrue(card.sudo()[VENDOR_FIELD], "оригинал не тронут")
        # копию можно открыть и сохранить в форме
        with Form(copy) as form:
            form.function = "Ведущий инженер"
        self.assertEqual(copy.function, "Ведущий инженер")

    def test_duplicate_of_chain_link_stays_outside(self):
        """Копия звена цепочки в цепочку не входит: корень и даты работы не
        копируются; оригинал и счётчик цепочки не меняются."""
        cards = self.chain(size=2, key="d")
        root, current = cards
        current.write({"employment_date_start": "2024-06-15"})
        root.write({"employment_date_start": "2021-03-01",
                    "employment_date_end": "2024-06-14"})

        for card in cards:
            copy = card.copy()
            self.assertFalse(copy.career_root_id)
            self.assertFalse(copy.employment_date_start)
            self.assertFalse(copy.employment_date_end)
            self.assertEqual(copy.career_count, 0)
            self.assertEqual(copy.parent_id, card.parent_id)
            # теги копируются штатно, вместе с «Уволен» у архивного звена
            self.assertEqual(copy.category_id, card.category_id)

        self.assertEqual(cards.mapped("career_root_id"), root)
        self.assertEqual(cards.mapped("active"), [False, True])
        self.assertEqual(cards.mapped("career_count"), [2, 2])
        self.assertEqual(self.all_cards(root), cards)

    def test_copy_data_values(self):
        """copy_data: карьерных полей в значениях копии нет; значения годятся
        для create, то есть в них только поля, которые есть у модели. Где поле
        сторонней сборки есть, оно подмешано пустым, а значение из default
        вызывающего не затёрто."""
        cards = self.chain(size=2, key="v")
        current = cards[1]
        current.write({"employment_date_start": "2024-06-15"})

        vals = current.copy_data()[0]
        self.assertNotIn("career_root_id", vals)
        self.assertNotIn("employment_date_start", vals)
        self.assertNotIn("employment_date_end", vals)
        self.assertNotIn("career_count", vals)
        self.assertEqual(vals["parent_id"], current.parent_id.id)
        self.assertFalse(
            sorted(set(vals) - set(self.env["res.partner"]._fields)),
            "в значениях копии есть поля, которых нет у модели: create их не примет")

        given = current.copy_data({"function": "Аналитик"})[0]
        self.assertEqual(given["function"], "Аналитик")

        if self.has_vendor_field:
            self.assertIs(vals[VENDOR_FIELD], False)
            given = current.copy_data({VENDOR_FIELD: "keep"})[0]
            self.assertEqual(given[VENDOR_FIELD], "keep")

    def test_duplicate_company(self):
        """Карточка организации тоже дублируется: переопределение действует на
        все контакты, не только на физлиц."""
        copy = self.Partner.browse(self.org_a.id).copy()
        self.assertTrue(copy.is_company)
        self.assertFalse(copy.career_root_id)
        self.assertEqual(copy.career_count, 0)
