# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak) <tech@alfapi.ru>
# License LGPL-3.
"""Действие «Сменить место работы»: следующее звено карьерной цепочки."""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests.common import tagged

from .common import CareerCase, ACTION_CHANGE_JOB


@tagged("post_install", "-at_install")
class TestChangeJob(CareerCase):

    def test_first_change_creates_second_link(self):
        """Первая смена работы: новая карточка — актуальная, прежняя — в архиве,
        обе связаны корнем, корень ссылается сам на себя."""
        old = self.person(
            "Тест карьеры: Первов", self.org_a, email="career.first@example.com",
            function="Инженер", category_id=[(6, 0, self.tag_plain.ids)])
        child = self.env["res.partner"].create(
            {"name": "Тест карьеры: адрес Первова", "parent_id": old.id, "type": "other"})

        action = old.action_partner_change_job()

        self.assertEqual(action["type"], "ir.actions.act_window")
        self.assertEqual(action["res_model"], "res.partner")
        self.assertEqual(action["view_mode"], "form")
        new = self.Partner.browse(action["res_id"])
        self.assertTrue(new.exists())
        self.assertNotEqual(new, old)
        today = self.today()

        # новая карточка: актуальная, в цепочке, дата начала — сегодня
        self.assertTrue(new.active)
        self.assertEqual(new.career_root_id, old)
        self.assertEqual(new.employment_date_start, today)
        self.assertFalse(new.employment_date_end)
        # перенесено как есть — место работы и должность правит человек
        self.assertTrue(new.name.startswith(old.name))
        self.assertEqual(new.parent_id, self.org_a)
        self.assertEqual(new.email, "career.first@example.com")
        self.assertEqual(new.function, "Инженер")
        self.assertIn(self.tag_plain, new.category_id)
        self.assertNotIn(self.fired, new.category_id)
        self.assertFalse(new.is_company)
        self.assertFalse(new.with_context(active_test=False).child_ids,
                         "вложенные контакты остаются у прежней карточки")

        # прежняя карточка: в архиве, с датой окончания и тегом, данные те же
        self.assertFalse(old.active)
        self.assertEqual(old.career_root_id, old, "корень ссылается сам на себя")
        self.assertEqual(old.employment_date_end, today)
        self.assertFalse(old.employment_date_start, "пустую дату начала не выдумываем")
        self.assertIn(self.fired, old.category_id)
        self.assertIn(self.tag_plain, old.category_id)
        self.assertEqual(old.parent_id, self.org_a)
        self.assertEqual(old.function, "Инженер")
        self.assertEqual(old.email, "career.first@example.com")
        self.assertEqual(child.parent_id.id, old.id)

        self.assertEqual(self.all_cards(old), old | new)
        self.assertEqual(old.career_count, 2)
        self.assertEqual(new.career_count, 2)

    def test_filled_dates_of_old_card_are_kept(self):
        """Уже проставленные даты прежней карточки действие не переписывает."""
        old = self.person(
            "Тест карьеры: Датов", self.org_a,
            employment_date_start="2021-02-01", employment_date_end="2024-05-31")
        new = self.Partner.browse(old.action_partner_change_job()["res_id"])
        self.assertEqual(old.employment_date_start, date(2021, 2, 1))
        self.assertEqual(old.employment_date_end, date(2024, 5, 31))
        self.assertEqual(new.employment_date_start, self.today())
        self.assertFalse(new.employment_date_end)

    def test_third_link_keeps_the_first_root(self):
        """Вторая смена работы: корень остаётся первой карточкой у всех звеньев,
        актуальная карточка одна."""
        first = self.person("Тест карьеры: Третьев", self.org_a)
        second = self.Partner.browse(first.action_partner_change_job()["res_id"])
        second.write({"parent_id": self.org_b.id, "function": "Старший инженер"})
        third = self.Partner.browse(second.action_partner_change_job()["res_id"])

        cards = first | second | third
        self.assertEqual(cards.mapped("career_root_id"), first)
        self.assertEqual(self.all_cards(first), cards)
        self.assertEqual(cards.filtered("active"), third)
        self.assertEqual(cards.mapped("career_count"), [3, 3, 3])
        # вторая карточка: начало — день первой смены, окончание — день второй
        self.assertEqual(second.employment_date_start, self.today())
        self.assertEqual(second.employment_date_end, self.today())
        self.assertIn(self.fired, second.category_id)
        self.assertNotIn(self.fired, third.category_id)
        self.assertEqual(third.parent_id, self.org_b)
        self.assertEqual(third.function, "Старший инженер")

    def test_fired_tag_is_not_carried_to_new_card(self):
        """Карточку когда-то архивировали с тегом «Уволен» и вернули в работу:
        на следующее звено тег не переходит."""
        old = self.person(
            "Тест карьеры: Возвратов", self.org_a,
            category_id=[(6, 0, (self.fired | self.tag_plain).ids)])
        new = self.Partner.browse(old.action_partner_change_job()["res_id"])
        self.assertNotIn(self.fired, new.category_id)
        self.assertIn(self.tag_plain, new.category_id)
        self.assertIn(self.fired, old.category_id)

    def test_several_cards_are_refused(self):
        """Действие работает с одной карточкой: на нескольких — отказ, и ничего
        не меняется."""
        one = self.person("Тест карьеры: Одинов", self.org_a)
        two = self.person("Тест карьеры: Дваев", self.org_b)
        before = self.Partner.with_context(active_test=False).search_count([])
        with self.assertRaises(UserError):
            (one | two).action_partner_change_job()
        with self.assertRaises(UserError):
            self.Partner.browse().action_partner_change_job()
        self.assertEqual(
            self.Partner.with_context(active_test=False).search_count([]), before)
        self.assertTrue(one.active and two.active)
        self.assertFalse((one | two).mapped("career_root_id"))

    def test_action_menu_entry(self):
        """Пункт «Сменить место работы» в меню «Действие» контактов: запуск с
        формы и из списка открывает новую карточку; несколько строк — отказ."""
        server_action = self.env.ref(ACTION_CHANGE_JOB)
        self.assertEqual(server_action.binding_model_id.model, "res.partner")
        self.assertEqual(server_action.binding_type, "action")
        bound = self.Partner.env["ir.actions.actions"].get_bindings("res.partner")
        self.assertIn(server_action.id, [a["id"] for a in bound.get("action", [])])

        old = self.person("Тест карьеры: Менюшин", self.org_a)
        run = server_action.with_user(self.user).with_context(
            active_model="res.partner", active_id=old.id, active_ids=old.ids)
        action = run.run()
        self.assertEqual(action["res_model"], "res.partner")
        new = self.Partner.browse(action["res_id"])
        self.assertEqual(new.career_root_id, old)
        self.assertFalse(old.active)

        other = self.person("Тест карьеры: Списков", self.org_b)
        with self.assertRaises(UserError):
            server_action.with_user(self.user).with_context(
                active_model="res.partner", active_id=new.id,
                active_ids=(new | other).ids).run()
