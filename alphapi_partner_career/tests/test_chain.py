# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak) <tech@alfapi.ru>
# License LGPL-3.
"""Чтение цепочки с любого звена, счётчик, кнопка «Карьера», архив звена."""
from odoo.tests.common import tagged

from .common import CareerCase


@tagged("post_install", "-at_install")
class TestChainRead(CareerCase):

    def test_count_from_every_link(self):
        """Счётчик «Карточек в карьере» одинаков на любом звене и считает
        архивные; у карточки вне цепочки он нулевой."""
        cards = self.chain(size=3)
        loner = self.person("Тест карьеры: Одиночкин", self.org_a)
        self.assertEqual(cards.mapped("active"), [False, False, True])
        self.assertEqual(cards.mapped("career_count"), [3, 3, 3])
        self.assertEqual(loner.career_count, 0)
        # читается и обычным read — так его берёт веб-клиент
        rows = (cards | loner).read(["career_count", "career_root_id",
                                     "employment_date_start", "employment_date_end"])
        self.assertEqual([r["career_count"] for r in rows], [3, 3, 3, 0])
        self.assertEqual(rows[1]["career_root_id"][0], cards[0].id)
        self.assertFalse(rows[3]["career_root_id"])

    def test_count_follows_the_chain(self):
        """Счётчик не хранится: карточку добавили в цепочку или убрали из неё —
        он сразу другой на всех звеньях."""
        cards = self.chain(size=2, key="f")
        extra = self.person("Тест карьеры: Цепочкин", self.org_c)
        self.assertEqual(cards.mapped("career_count"), [2, 2])
        extra.write({"career_root_id": cards[0].id})
        self.env.invalidate_all()
        self.assertEqual((cards | extra).mapped("career_count"), [3, 3, 3])
        extra.write({"career_root_id": False})
        self.env.invalidate_all()
        self.assertEqual((cards | extra).mapped("career_count"), [2, 2, 0])

    def test_full_set_from_any_link(self):
        """_career_full_set: хватает одной карточки цепочки — остальные, и
        архивные тоже, подтягиваются сами."""
        cards = self.chain(size=3)
        loner = self.person("Тест карьеры: Одиночкин", self.org_a)
        for card in cards:
            self.assertEqual(card._career_full_set(), cards)
        self.assertEqual(loner._career_full_set(), loner)
        self.assertEqual((cards[1] | loner)._career_full_set(), cards | loner)
        self.assertFalse(self.Partner.browse()._career_full_set())
        # результат отдаётся в контексте «вместе с архивными»
        self.assertIs(cards[2]._career_full_set().env.context.get("active_test"), False)

    def test_full_set_joins_two_chains(self):
        """По карточке из каждой цепочки возвращаются обе цепочки целиком."""
        one = self.chain("Тест карьеры: Левый", size=2, key="l")
        two = self.chain("Тест карьеры: Правый", size=3, key="r")
        self.assertEqual((one[0] | two[2])._career_full_set(), one | two)

    def test_career_button_opens_whole_chain(self):
        """Кнопка «Карьера» с любого звена открывает один и тот же список —
        все карточки цепочки вместе с архивными."""
        cards = self.chain(size=3)
        for card in cards:
            action = card.action_open_career()
            self.assertEqual(action["type"], "ir.actions.act_window")
            self.assertEqual(action["res_model"], "res.partner")
            self.assertEqual(action["view_mode"], "tree,form")
            self.assertEqual(action["domain"], [("career_root_id", "=", cards[0].id)])
            self.assertEqual(action["context"], {"active_test": False})
            found = self.Partner.with_context(**action["context"]).search(action["domain"])
            self.assertEqual(found, cards)
        # без контекста действия архивные звенья в поиск не попадают
        self.assertEqual(self.Partner.search(action["domain"]), cards[2])

    def test_career_button_hidden_outside_chain(self):
        """У карточки вне цепочки кнопка скрыта условием формы; сам метод
        отдаёт список, в котором такой карточки нет."""
        loner = self.person("Тест карьеры: Одиночкин", self.org_a)
        action = loner.action_open_career()
        self.assertEqual(action["domain"], [("career_root_id", "=", loner.id)])
        self.assertFalse(
            self.Partner.with_context(**action["context"]).search(action["domain"]))
        arch = self.Partner.get_view(view_type="form")["arch"]
        self.assertIn('name="action_open_career"', arch)
        self.assertIn("career_root_id", arch)

    def test_manual_archive_keeps_the_link(self):
        """Звено заархивировали руками (штатное «Архивировать»): связь с
        цепочкой остаётся, счётчик и чтение цепочки те же; тег «Уволен» и дату
        окончания модуль при этом сам не ставит."""
        cards = self.chain(size=2, key="a")
        root, current = cards
        current.action_archive()
        self.env.invalidate_all()
        self.assertFalse(current.active)
        self.assertEqual(current.career_root_id, root)
        self.assertNotIn(self.fired, current.category_id)
        self.assertFalse(current.employment_date_end)
        self.assertEqual(cards.mapped("career_count"), [2, 2])
        self.assertEqual(root._career_full_set(), cards)
        self.assertEqual(self.all_cards(root), cards)
        self.assertFalse(self.Partner.search([("career_root_id", "=", root.id)]),
                         "в обычном поиске архивной цепочки не видно")

    def test_manual_unarchive_is_not_restricted(self):
        """Вернуть архивное звено в работу можно: модуль не запрещает две
        активные карточки в цепочке и не снимает тег «Уволен» — порядок
        наводит повторная сборка цепочки."""
        cards = self.chain(size=2, key="u")
        root, current = cards
        root.action_unarchive()
        self.env.invalidate_all()
        self.assertEqual(cards.mapped("active"), [True, True])
        self.assertIn(self.fired, root.category_id)
        self.assertEqual(cards.mapped("career_count"), [2, 2])
        # повторная сборка оставляет активной одну
        cards._career_link_existing(current)
        self.assertEqual(cards.mapped("active"), [False, True])
