# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak) <tech@alfapi.ru>
# License LGPL-3.
"""Общая заготовка тестов карьерной цепочки контакта.

Тесты идут и на чистой базе, и на копии рабочей: всё нужное создаём сами, на
демо-данные и на записи базы не опираемся. Люди — физлица без реквизитов и без
телефонов, почта только на example.com. Тег «Уволен» — свой: модуль берёт его
номер из системного параметра, и в заготовке параметр указывает на тег теста.

Действия модуля выполняет обычный внутренний пользователь с правом вести
контакты (base.group_partner_manager), не администратор.
"""
from odoo import fields
from odoo.tests.common import TransactionCase, new_test_user

PARAM_FIRED = "alphapi_partner_career.fired_category_id"
WIZARD = "alphapi.career.merge.wizard"
ACTION_CHANGE_JOB = "alphapi_partner_career.action_partner_change_job"
ACTION_MERGE = "alphapi_partner_career.action_career_merge_existing"
# Поле сторонней сборки, которое обходит переопределённый copy_data.
VENDOR_FIELD = "facsimile_internal"


# Группы соседних модулей, без которых на базе с этими модулями карточка контакта
# не открывается: их поля стоят на форме контакта без ограничения по группе, а
# читать модель может только своя группа. На чистой базе таких групп нет.
OPTIONAL_FORM_GROUPS = ("alphapi_call_campaign.group_call_operator",)


def grant_optional_form_groups(env, users):
    """Добавить пользователям группы из OPTIONAL_FORM_GROUPS, которые есть в базе."""
    for xmlid in OPTIONAL_FORM_GROUPS:
        group = env.ref(xmlid, raise_if_not_found=False)
        if group:
            group.sudo().write({"users": [(4, user.id) for user in users]})


class CareerCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ICP = cls.env["ir.config_parameter"].sudo()
        Category = cls.env["res.partner.category"]
        cls.fired = Category.create({"name": "Уволен (тест карьеры)"})
        cls.tag_plain = Category.create({"name": "Обычный тег (тест карьеры)"})
        cls.ICP.set_param(PARAM_FIRED, str(cls.fired.id))
        cls.user = new_test_user(
            cls.env, login="career_test_user", name="Тест карьеры: сотрудник",
            email="career.test.user@example.com",
            groups="base.group_user,base.group_partner_manager")
        grant_optional_form_groups(cls.env, cls.user)
        # Модель контактов от имени обычного пользователя.
        cls.Partner = cls.env["res.partner"].with_user(cls.user)
        cls.org_a = cls.company("Тест карьеры: организация А")
        cls.org_b = cls.company("Тест карьеры: организация Б")
        cls.org_c = cls.company("Тест карьеры: организация В")
        cls.has_vendor_field = VENDOR_FIELD in cls.env["res.partner"]._fields

    # ------------------------------------------------------------------
    @classmethod
    def company(cls, name):
        return cls.env["res.partner"].create({"name": name, "is_company": True})

    def person(self, name, org=None, **vals):
        """Карточка физлица; возвращается от имени обычного пользователя."""
        base = {"name": name, "is_company": False,
                "parent_id": org.id if org else False}
        base.update(vals)
        return self.Partner.browse(self.env["res.partner"].create(base).id)

    def set_created(self, partner, stamp):
        """Явная дата создания: в одной транзакции теста она у всех одинакова,
        а корень цепочки выбирается по самой ранней."""
        self.env.flush_all()
        self.env.cr.execute("UPDATE res_partner SET create_date = %s WHERE id = %s",
                            (stamp, partner.id))
        self.env.invalidate_all()

    def chain(self, name="Тест карьеры: Цепочкин", size=3, key="c"):
        """Готовая цепочка из size карточек одного человека (не больше девяти):
        первая — корень, последняя — актуальная, прочие в архиве с тегом «Уволен»."""
        orgs = [self.org_a, self.org_b, self.org_c]
        ids = []
        for i in range(size):
            card = self.person(name, orgs[i % 3],
                               email="career.%s%d@example.com" % (key, i))
            self.set_created(card, "2020-0%d-01 00:00:00" % (i + 1))
            ids.append(card.id)
        cards = self.env["res.partner"].browse(ids)
        cards.write({"career_root_id": ids[0]})
        cards[:-1].write({"active": False, "category_id": [(4, self.fired.id)]})
        self.env.invalidate_all()
        return self.Partner.browse(ids)

    def all_cards(self, root):
        """Все карточки цепочки по корню, вместе с архивными."""
        return self.Partner.with_context(active_test=False).search(
            [("career_root_id", "=", root.id)])

    def today(self):
        return fields.Date.context_today(self.Partner)
