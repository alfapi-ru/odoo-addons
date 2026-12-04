# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak) <tech@alfapi.ru>
# License LGPL-3.
"""Тег «Уволен»: поиск, создание и запись номера в системный параметр.

Начальное состояние (нет параметра / нет тега) каждый тест создаёт сам: общая
заготовка CareerCase ставит параметр на свой тег, здесь он сначала сбрасывается.
"""
from odoo.tests.common import tagged, new_test_user

from .common import CareerCase, PARAM_FIRED

TAG_NAME = "Уволен"


@tagged("post_install", "-at_install")
class TestFiredCategory(CareerCase):

    def setUp(self):
        super().setUp()
        self.Category = self.env["res.partner.category"].sudo().with_context(
            active_test=False)
        # Начальное состояние: тега «Уволен» нет, параметра нет.
        self.Category.search([("name", "=", TAG_NAME)]).unlink()
        self.ICP.search([("key", "=", PARAM_FIRED)]).unlink()

    # ------------------------------------------------------------------
    def tags(self):
        return self.Category.search([("name", "=", TAG_NAME)])

    def param(self):
        return self.ICP.get_param(PARAM_FIRED)

    def method(self):
        return self.Partner._career_fired_category_id()

    def assert_change_job_creates_tag(self):
        """Действие «Сменить место работы» проходит и опирается на созданный тег."""
        old = self.person("Тест карьеры: Уволенов", self.org_a,
                          email="career.fired@example.com")
        new = self.Partner.browse(old.action_partner_change_job()["res_id"])
        tag = self.tags()
        self.assertEqual(len(tag), 1)
        self.assertEqual(self.param(), str(tag.id))
        self.assertIn(tag, old.category_id)
        self.assertNotIn(tag, new.category_id)
        self.assertFalse(old.active)
        self.assertTrue(new.active)

    # ------------------------------------------------------------------
    def test_no_param_no_tag_creates_tag(self):
        self.assertFalse(self.param())
        self.assertFalse(self.tags())
        self.assert_change_job_creates_tag()

    def test_param_points_to_missing_tag(self):
        self.ICP.set_param(PARAM_FIRED, "999999999")
        self.assertFalse(self.Category.browse(999999999).exists())
        self.assert_change_job_creates_tag()

    def test_param_garbage(self):
        for garbage in ("не число", "12abc", " ", "0", "-5"):
            with self.subTest(value=garbage):
                self.tags().unlink()
                self.ICP.set_param(PARAM_FIRED, garbage)
                tag_id = self.method()
                tag = self.tags()
                self.assertEqual(tag.ids, [tag_id])
                self.assertEqual(self.param(), str(tag_id))

    def test_existing_tag_is_used(self):
        tag = self.Category.create({"name": TAG_NAME})
        self.assertEqual(self.method(), tag.id)
        self.assertEqual(self.tags(), tag, "второй тег не создаётся")
        self.assertEqual(self.param(), str(tag.id))

    def test_archived_tag_is_used_as_is(self):
        tag = self.Category.create({"name": TAG_NAME, "active": False})
        self.assertEqual(self.method(), tag.id)
        self.assertEqual(self.tags(), tag, "второй тег не создаётся")
        self.assertFalse(tag.active, "архивный тег не разархивируется")
        self.assertEqual(self.param(), str(tag.id))

    def test_param_and_tag_exist_nothing_created(self):
        # Тег с точным именем есть, но параметр указывает на другой, живой тег.
        self.Category.create({"name": TAG_NAME})
        before = self.Category.search_count([])
        self.ICP.set_param(PARAM_FIRED, str(self.fired.id))
        self.assertEqual(self.method(), self.fired.id)
        self.assertEqual(self.Category.search_count([]), before)
        self.assertEqual(self.param(), str(self.fired.id))

    def test_param_points_to_archived_tag(self):
        archived = self.Category.create({"name": "Свой тег (тест карьеры)",
                                         "active": False})
        self.ICP.set_param(PARAM_FIRED, str(archived.id))
        before = self.Category.search_count([])
        self.assertEqual(self.method(), archived.id)
        self.assertEqual(self.Category.search_count([]), before)

    def test_similar_name_is_not_a_match(self):
        """Точное совпадение имени: «Уволен (тест карьеры)» — не «Уволен»."""
        tag_id = self.method()
        self.assertNotEqual(tag_id, self.fired.id)
        self.assertEqual(self.tags().ids, [tag_id])

    def test_link_existing_without_param(self):
        """Второе место, где нужен тег: связывание готовых карточек."""
        one = self.person("Тест карьеры: Связкин", self.org_a,
                          email="career.link1@example.com")
        two = self.person("Тест карьеры: Связкин", self.org_b,
                          email="career.link2@example.com")
        (one | two)._career_link_existing(two)
        tag = self.tags()
        self.assertEqual(len(tag), 1)
        self.assertIn(tag, one.category_id)
        self.assertNotIn(tag, two.category_id)

    def test_user_without_rights_on_parameters(self):
        plain = new_test_user(
            self.env, login="career_plain_user", name="Тест карьеры: без прав",
            email="career.plain.user@example.com", groups="base.group_user")
        tag_id = self.env["res.partner"].with_user(plain)._career_fired_category_id()
        self.assertEqual(self.tags().ids, [tag_id])
        self.assertEqual(self.param(), str(tag_id))
        # Повторный вызов тем же пользователем возвращает тот же тег.
        again = self.env["res.partner"].with_user(plain)._career_fired_category_id()
        self.assertEqual(again, tag_id)
        self.assertEqual(len(self.tags()), 1)
