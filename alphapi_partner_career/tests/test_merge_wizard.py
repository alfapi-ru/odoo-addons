# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak) <tech@alfapi.ru>
# License LGPL-3.
"""Мастер «Связать как карьеру (смена работы)»: от открытия до применения.

Мастер проходит обычный пользователь через odoo.tests.Form — так же, как форму
заполняет веб-клиент: значения по умолчанию, обязательные поля и сохранение.
"""
from datetime import date

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests.common import Form, tagged

from .common import CareerCase, ACTION_MERGE, WIZARD


@tagged("post_install", "-at_install")
class TestMergeWizard(CareerCase):

    def pair(self):
        old = self.person("Тест карьеры: Мастеров", self.org_a,
                          email="career.wizard.old@example.com")
        new = self.person("Тест карьеры: Мастеров", self.org_b,
                          email="career.wizard.new@example.com")
        self.set_created(old, "2021-03-01 00:00:00")
        self.set_created(new, "2024-06-01 00:00:00")
        return old, new

    def open_wizard(self, cards):
        """Запустить серверное действие мастера на выбранных карточках и
        открыть форму, которую оно возвращает."""
        action = self.env.ref(ACTION_MERGE).with_user(self.user).with_context(
            active_model="res.partner", active_id=cards[:1].id,
            active_ids=cards.ids).run()
        self.assertEqual(action["type"], "ir.actions.act_window")
        self.assertEqual(action["res_model"], WIZARD)
        self.assertEqual(action["target"], "new")
        self.assertEqual(action["context"], {"default_partner_ids": cards.ids})
        return Form(self.env[WIZARD].with_user(self.user).with_context(**action["context"]))

    def test_wizard_from_open_to_apply(self):
        """Открытие: карточки подставлены, дата — сегодня, ничего не записано.
        Применение: цепочка собрана, открывается её список."""
        old, new = self.pair()
        address = self.env["res.partner"].create(
            {"name": "Тест карьеры: адрес Мастерова", "parent_id": old.id, "type": "other"})
        total = self.Partner.with_context(active_test=False).search_count([])

        form = self.open_wizard(old | new)
        self.assertEqual(set(form.partner_ids[:].ids), set((old | new).ids))
        self.assertFalse(form.current_partner_id)
        self.assertEqual(fields.Date.to_date(form.transition_date), self.today())
        form.current_partner_id = new
        form.transition_date = "2024-06-15"
        wizard = form.save()

        # форма сохранена, но не применена: карточки не тронуты
        self.assertFalse((old | new).mapped("career_root_id"))
        self.assertEqual((old | new).mapped("active"), [True, True])

        action = wizard.action_confirm()

        self.assertEqual(action["type"], "ir.actions.act_window")
        self.assertEqual(action["res_model"], "res.partner")
        self.assertEqual(action["view_mode"], "tree,form")
        self.assertEqual(action["domain"], [("career_root_id", "=", old.id)])
        self.assertEqual(action["context"], {"active_test": False})
        listed = self.Partner.with_context(**action["context"]).search(action["domain"])
        self.assertEqual(listed, old | new)

        self.assertEqual((old | new).mapped("active"), [False, True])
        self.assertEqual(old.employment_date_end, date(2024, 6, 15))
        self.assertEqual(new.employment_date_start, date(2024, 6, 15))
        self.assertIn(self.fired, old.category_id)
        self.assertEqual((old | new).mapped("career_count"), [2, 2])
        # ссылки на карточки не переносятся и не удаляются: это не слияние дублей
        self.assertEqual(address.parent_id.id, old.id)
        self.assertEqual(old.parent_id, self.org_a)
        self.assertEqual(new.parent_id, self.org_b)
        self.assertEqual(
            self.Partner.with_context(active_test=False).search_count([]), total)

    def test_wizard_accepts_archived_cards(self):
        """В мастер можно добавить архивную карточку и выбрать её актуальной."""
        old, new = self.pair()
        old.write({"active": False})
        form = Form(self.env[WIZARD].with_user(self.user))
        self.assertFalse(form.partner_ids[:])
        form.partner_ids.add(old)
        form.partner_ids.add(new)
        form.current_partner_id = old
        wizard = form.save()
        wizard.action_confirm()
        self.assertEqual((old | new).mapped("active"), [True, False])
        self.assertEqual((old | new).mapped("career_root_id"), old)

    def test_wizard_pulls_the_whole_chain(self):
        """В мастере названо одно звено готовой цепочки и новая карточка —
        в результате в цепочке все."""
        cards = self.chain("Тест карьеры: Мастеров", size=2, key="w")
        fresh = self.person("Тест карьеры: Мастеров", self.org_c)
        self.set_created(fresh, "2025-01-01 00:00:00")
        form = self.open_wizard(cards[1] | fresh)
        form.current_partner_id = fresh
        action = form.save().action_confirm()
        self.assertEqual(action["domain"], [("career_root_id", "=", cards[0].id)])
        self.assertEqual((cards | fresh).mapped("career_root_id"), cards[0])
        self.assertEqual((cards | fresh).filtered("active"), fresh)

    def test_wizard_requires_current_card(self):
        """Без актуальной карточки мастер не применяется."""
        old, new = self.pair()
        wizard = self.open_wizard(old | new).save()
        with self.assertRaises(UserError):
            wizard.action_confirm()
        self.assertFalse((old | new).mapped("career_root_id"))
        self.assertEqual((old | new).mapped("active"), [True, True])

    def test_wizard_refuses_current_outside_selection(self):
        """Актуальная карточка не из отмеченных — отказ, даже если она входит в
        ту же цепочку."""
        cards = self.chain("Тест карьеры: Мастеров", size=3, key="x")
        wizard = self.env[WIZARD].with_user(self.user).create({
            "partner_ids": [(6, 0, cards[:2].ids)],
            "current_partner_id": cards[2].id,
        })
        with self.assertRaises(UserError):
            wizard.action_confirm()
        self.assertEqual(cards.mapped("active"), [False, False, True])

    def test_wizard_refuses_single_card(self):
        """Одна карточка вне цепочки — мастер отказывает сообщением метода."""
        loner = self.person("Тест карьеры: Одиночкин", self.org_a)
        form = self.open_wizard(loner)
        form.current_partner_id = loner
        with self.assertRaises(UserError):
            form.save().action_confirm()
        self.assertFalse(loner.career_root_id)
