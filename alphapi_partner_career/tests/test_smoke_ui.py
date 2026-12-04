# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak) <tech@alfapi.ru>
# License LGPL-3.
"""Дымовая проверка интерфейса: форма контакта и весь путь пользователя.

Прикладные тесты зовут методы напрямую и не замечают того, обо что спотыкается
веб-клиент: поле в форме, которого нет в базе, или право, которого нет у
обычного сотрудника. Здесь карточку открывает и сохраняет odoo.tests.Form от
имени обычного внутреннего пользователя с правом вести контакты.
"""
from odoo.tests.common import Form, tagged

from .common import CareerCase, ACTION_CHANGE_JOB, ACTION_MERGE, WIZARD

MODULE_FIELDS = ["career_root_id", "employment_date_start", "employment_date_end",
                 "career_count"]


@tagged("post_install", "-at_install")
class TestSmokeUi(CareerCase):

    def test_user_is_not_admin(self):
        """Проверки ниже идут не от администратора."""
        self.assertFalse(self.user.has_group("base.group_system"))
        self.assertFalse(self.user.has_group("base.group_erp_manager"))
        self.assertTrue(self.user.has_group("base.group_user"))
        self.assertEqual(self.Partner.env.uid, self.user.id)
        self.assertFalse(self.Partner.env.su)

    def test_contact_views_load(self):
        """Форма, список и поиск контактов собираются у обычного пользователя;
        поля модуля стоят в главной форме по одному разу."""
        views = self.Partner.get_views([(False, "form"), (False, "tree"), (False, "search")])
        arch = views["views"]["form"]["arch"]
        self.assertEqual(arch.count('name="employment_date_start"'), 1)
        self.assertEqual(arch.count('name="employment_date_end"'), 1)
        self.assertEqual(arch.count('name="action_open_career"'), 1)
        self.assertEqual(arch.count('name="career_count"'), 1)
        known = self.Partner.fields_get(MODULE_FIELDS)
        self.assertEqual(sorted(known), sorted(MODULE_FIELDS))

    def test_person_form_create_and_edit(self):
        """Новая карточка человека создаётся и правится в форме вместе с
        датами работы; вычисляемое поле читается."""
        form = Form(self.Partner)
        form.name = "Тест карьеры: Формин"
        form.parent_id = self.org_a
        form.function = "Инженер"
        form.email = "career.form@example.com"
        form.employment_date_start = "2021-03-01"
        self.assertFalse(form.career_root_id)
        self.assertEqual(form.career_count, 0)
        card = form.save()
        self.assertEqual(str(card.employment_date_start), "2021-03-01")
        with Form(card) as form:
            form.employment_date_end = "2024-05-31"
        self.assertEqual(str(card.employment_date_end), "2024-05-31")
        row = card.read(MODULE_FIELDS)[0]
        self.assertEqual(row["career_count"], 0)
        self.assertFalse(row["career_root_id"])

    def test_company_form_create_and_edit(self):
        """Карточка организации открывается и сохраняется: даты работы в ней
        скрыты, форме они не мешают."""
        form = Form(self.Partner)
        form.company_type = "company"
        form.name = "Тест карьеры: организация из формы"
        # Form отказывается писать в поле, скрытое условием формы
        with self.assertRaises(AssertionError):
            form.employment_date_start = "2021-03-01"
        with self.assertRaises(AssertionError):
            form.employment_date_end = "2024-05-31"
        company = form.save()
        with Form(company) as form:
            form.email = "career.company@example.com"
        self.assertTrue(company.is_company)
        self.assertFalse(company.employment_date_start)
        self.assertEqual(company.read(MODULE_FIELDS)[0]["career_count"], 0)

    def test_chain_link_forms_open_and_save(self):
        """Каждое звено цепочки, и архивное тоже, открывается и сохраняется в
        форме; счётчик на кнопке «Карьера» виден."""
        cards = self.chain(size=3, key="o")
        for card in cards:
            with Form(card) as form:
                self.assertEqual(form.career_count, 3)
                self.assertEqual(form.career_root_id, cards[0])
                form.function = "Должность %d" % card.id
            self.assertEqual(card.function, "Должность %d" % card.id)
        self.assertEqual(cards.mapped("career_root_id"), cards[0])
        self.assertEqual(cards.mapped("active"), [False, False, True])

    def test_whole_user_path(self):
        """Путь целиком: карточка в форме → «Сменить место работы» из меню
        «Действие» → новое место в открывшейся карточке → кнопка «Карьера» →
        «Дублировать» → мастер связывания с третьей карточкой."""
        form = Form(self.Partner)
        form.name = "Тест карьеры: Путев"
        form.parent_id = self.org_a
        form.function = "Инженер"
        form.email = "career.path@example.com"
        first = form.save()

        # «Сменить место работы» с формы
        action = self.env.ref(ACTION_CHANGE_JOB).with_user(self.user).with_context(
            active_model="res.partner", active_id=first.id, active_ids=first.ids).run()
        second = self.Partner.browse(action["res_id"])
        with Form(second) as form:
            self.assertEqual(form.career_count, 2)
            form.parent_id = self.org_b
            form.function = "Руководитель группы"
        self.assertEqual(second.parent_id, self.org_b)
        self.assertEqual(first.parent_id, self.org_a, "история осталась у прежней карточки")
        self.assertFalse(first.active)

        # кнопка «Карьера»
        career = second.action_open_career()
        rows = self.Partner.with_context(**career["context"]).search_read(
            career["domain"], ["name", "parent_id", "active"] + MODULE_FIELDS)
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["career_count"] for r in rows}, {2})

        # «Дублировать» актуальную карточку: копия в цепочку не входит
        copy = second.copy()
        with Form(copy) as form:
            self.assertEqual(form.career_count, 0)
            form.parent_id = self.org_c
        self.assertFalse(copy.career_root_id)
        self.assertEqual(second.career_count, 2)

        # мастер: копия — тот же человек на третьем месте, связываем
        wizard_action = self.env.ref(ACTION_MERGE).with_user(self.user).with_context(
            active_model="res.partner", active_id=second.id,
            active_ids=(second | copy).ids).run()
        form = Form(self.env[WIZARD].with_user(self.user).with_context(
            **wizard_action["context"]))
        form.current_partner_id = copy
        result = form.save().action_confirm()
        chain = self.Partner.with_context(**result["context"]).search(result["domain"])
        self.assertEqual(chain, first | second | copy)
        self.assertEqual(chain.filtered("active"), copy)
        self.assertEqual(chain.mapped("career_root_id"), first)
        for card in chain:
            with Form(card) as form:
                self.assertEqual(form.career_count, 3)
