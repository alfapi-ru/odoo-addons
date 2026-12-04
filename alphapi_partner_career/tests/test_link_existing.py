# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak) <tech@alfapi.ru>
# License LGPL-3.
"""_career_link_existing: сборка цепочки из уже существующих карточек.

Метод — общая точка для мастера и для других модулей: имя, порядок аргументов
(набор карточек, актуальная карточка, необязательная дата перехода) и
возвращаемый корень проверяются здесь как договор.
"""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests.common import tagged

from .common import CareerCase


@tagged("post_install", "-at_install")
class TestLinkExisting(CareerCase):

    def pair(self, key="p"):
        """Две отдельные активные карточки одного человека: старая и новая."""
        old = self.person("Тест карьеры: Парный", self.org_a,
                          email="career.%s.old@example.com" % key,
                          category_id=[(6, 0, self.tag_plain.ids)])
        new = self.person("Тест карьеры: Парный", self.org_b,
                          email="career.%s.new@example.com" % key)
        self.set_created(old, "2021-03-01 00:00:00")
        self.set_created(new, "2024-06-01 00:00:00")
        return old, new

    # --- обычный случай -------------------------------------------------
    def test_two_cards_become_a_chain(self):
        """Две карточки: ранняя по дате создания — корень; актуальная остаётся
        активной, прежняя уходит в архив с тегом и датой перехода. Карточки
        не создаются и не удаляются, их данные не меняются."""
        old, new = self.pair()
        total = self.Partner.with_context(active_test=False).search_count([])

        root = (old | new)._career_link_existing(new, transition_date=date(2024, 6, 15))

        self.assertEqual(root, old)
        self.assertEqual((old | new).mapped("career_root_id"), old)
        self.assertEqual(old.career_root_id, old, "корень ссылается сам на себя")
        self.assertFalse(old.active)
        self.assertTrue(new.active)
        self.assertIn(self.fired, old.category_id)
        self.assertIn(self.tag_plain, old.category_id)
        self.assertNotIn(self.fired, new.category_id)
        self.assertEqual(old.employment_date_end, date(2024, 6, 15))
        self.assertFalse(old.employment_date_start)
        self.assertEqual(new.employment_date_start, date(2024, 6, 15))
        self.assertFalse(new.employment_date_end)
        self.assertEqual(old.parent_id, self.org_a)
        self.assertEqual(new.parent_id, self.org_b)
        self.assertEqual(old.email, "career.p.old@example.com")
        self.assertEqual(new.email, "career.p.new@example.com")
        self.assertEqual(
            self.Partner.with_context(active_test=False).search_count([]), total)
        self.assertEqual((old | new).mapped("career_count"), [2, 2])

    def test_current_is_positional_and_date_defaults_to_today(self):
        """Вызов, каким пользуются соседние модули: только актуальная карточка,
        позиционно; дата перехода — сегодня."""
        old, new = self.pair()
        root = (old | new)._career_link_existing(new)
        self.assertEqual(root, old)
        self.assertEqual(old.employment_date_end, self.today())
        self.assertEqual(new.employment_date_start, self.today())

    def test_root_may_be_the_current_card(self):
        """Актуальной можно назначить и самую раннюю карточку: она и корень, и
        активная; поздняя уходит в архив."""
        old, new = self.pair()
        root = (old | new)._career_link_existing(old)
        self.assertEqual(root, old)
        self.assertTrue(old.active)
        self.assertFalse(new.active)
        self.assertEqual((old | new).mapped("career_root_id"), old)
        self.assertIn(self.fired, new.category_id)
        self.assertNotIn(self.fired, old.category_id)

    def test_dates_go_only_into_empty_fields(self):
        """Заполненные даты не переписываются; карточке, которая была в архиве
        до сборки, дата окончания не ставится вовсе."""
        old, new = self.pair()
        history = self.person("Тест карьеры: Парный", self.org_c)
        self.set_created(history, "2019-01-01 00:00:00")
        history.write({"active": False})
        old.write({"employment_date_end": "2024-05-31"})
        new.write({"employment_date_start": "2024-06-03"})

        root = (old | new | history)._career_link_existing(
            new, transition_date=date(2024, 6, 15))

        self.assertEqual(root, history)
        self.assertEqual(old.employment_date_end, date(2024, 5, 31))
        self.assertEqual(new.employment_date_start, date(2024, 6, 3))
        self.assertFalse(history.employment_date_end)
        self.assertFalse(history.active)
        self.assertIn(self.fired, history.category_id)
        self.assertEqual((old | new | history).mapped("career_count"), [3, 3, 3])

    def test_archived_card_can_become_current(self):
        """Актуальной назначили архивную карточку с тегом «Уволен»: она
        возвращается в работу, тег снимается."""
        old, new = self.pair()
        new.write({"active": False, "category_id": [(4, self.fired.id)]})
        (old | new)._career_link_existing(new)
        self.assertTrue(new.active)
        self.assertNotIn(self.fired, new.category_id)
        self.assertFalse(old.active)

    def test_exactly_one_active_card_remains(self):
        """Сколько бы карточек ни было активными до сборки, после неё активна
        только названная актуальной."""
        old, new = self.pair()
        third = self.person("Тест карьеры: Парный", self.org_c)
        self.set_created(third, "2022-01-01 00:00:00")
        cards = old | new | third
        self.assertEqual(cards.mapped("active"), [True, True, True])
        cards._career_link_existing(third)
        self.assertEqual(cards.filtered("active"), third)
        self.assertEqual(cards.mapped("career_root_id"), old)

    # --- цепочки целиком --------------------------------------------------
    def test_one_link_of_a_chain_is_enough(self):
        """Достаточно назвать одно звено готовой цепочки и новую карточку:
        цепочка подтянется целиком, корень останется прежним."""
        cards = self.chain(size=2, key="e")
        root, current = cards
        fresh = self.person("Тест карьеры: Цепочкин", self.org_c)
        self.set_created(fresh, "2025-01-01 00:00:00")

        result = (root | fresh)._career_link_existing(fresh)

        self.assertEqual(result, root)
        self.assertEqual((cards | fresh).mapped("career_root_id"), root)
        self.assertEqual((cards | fresh).filtered("active"), fresh)
        self.assertEqual(current.employment_date_end, self.today(),
                         "активное звено, не названное в вызове, тоже закрыто")
        self.assertIn(self.fired, current.category_id)

    def test_single_card_of_a_chain_relinks_it(self):
        """Набор из одной карточки допустим, если она уже в цепочке из двух и
        больше: так цепочке меняют актуальную карточку."""
        cards = self.chain(size=3, key="s")
        cards[2]._career_link_existing(cards[1])
        self.assertEqual(cards.mapped("active"), [False, True, False])
        self.assertEqual(cards.mapped("career_root_id"), cards[0])
        self.assertNotIn(self.fired, cards[1].category_id)
        self.assertIn(self.fired, cards[2].category_id)

    def test_link_from_another_chain_merges_both(self):
        """Звено чужой цепочки не отвергается: обе цепочки сливаются в одну с
        самой ранней карточкой в корне, активной остаётся одна."""
        one = self.chain("Тест карьеры: Слиянов", size=2, key="m")
        two = self.chain("Тест карьеры: Слиянов", size=2, key="n")
        self.set_created(two[0], "2018-05-01 00:00:00")
        self.set_created(two[1], "2019-05-01 00:00:00")
        everyone = one | two

        root = (one[1] | two[0])._career_link_existing(one[1])

        self.assertEqual(root, two[0], "корень — самая ранняя карточка из всех")
        self.assertEqual(everyone.mapped("career_root_id"), two[0])
        self.assertEqual(everyone.filtered("active"), one[1])
        self.assertEqual(everyone.mapped("career_count"), [4, 4, 4, 4])
        self.assertEqual(two[1].employment_date_end, self.today())
        self.assertFalse(self.all_cards(one[0]), "прежний корень больше не корень")

    def test_crossed_roots_are_straightened(self):
        """Карточки, записанные корнями друг другу (петля после ручной
        правки), сборка приводит к одному корню, который ссылается на себя."""
        old, new = self.pair()
        old.write({"career_root_id": new.id})
        new.write({"career_root_id": old.id})
        self.assertEqual((old | new)._career_full_set(), old | new)

        root = (old | new)._career_link_existing(new)

        self.assertEqual(root, old)
        self.assertEqual(old.career_root_id, old)
        self.assertEqual(new.career_root_id, old)
        self.assertEqual((old | new).mapped("career_count"), [2, 2])

    # --- отказы -----------------------------------------------------------
    def test_single_card_is_refused(self):
        """Одна карточка вне цепочки — связывать не с чем."""
        loner = self.person("Тест карьеры: Одиночкин", self.org_a)
        with self.assertRaises(UserError):
            loner._career_link_existing(loner)
        self.assertFalse(loner.career_root_id)
        self.assertTrue(loner.active)

    def test_current_from_outside_is_refused(self):
        """Актуальная карточка обязана входить в набор; при отказе ничего не
        записано."""
        old, new = self.pair()
        stranger = self.person("Тест карьеры: Посторонний", self.org_c)
        with self.assertRaises(UserError):
            (old | new)._career_link_existing(stranger)
        cards = old | new | stranger
        self.assertFalse(cards.mapped("career_root_id"))
        self.assertEqual(cards.mapped("active"), [True, True, True])
        self.assertFalse(cards.mapped("category_id") & self.fired)
        self.assertFalse(old.employment_date_end)
