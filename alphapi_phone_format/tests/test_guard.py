# -*- coding: utf-8 -*-
# Copyright 2026 Sergey Pozdnyak (Альфа π)
# License LGPL-3.
"""Защита применения: список блокирующих модулей в системном параметре и
проверка права записи контактов до начала применения."""
import json

from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from .common import PhoneFormatCase

PARAM = "alphapi_phone_format.blocking_modules"


@tagged("post_install", "-at_install")
class TestBlockingModules(PhoneFormatCase):

    def setUp(self):
        super().setUp()
        self._park_pending_runs()
        self.params = self.env["ir.config_parameter"].sudo()
        self.partner = self._person("Контакт: защита", phone="8 (495) 000-00-00")
        self.run = self.Run.create({
            "scope": "selected", "partner_domain": json.dumps(self.partner.ids)})
        self.run.action_compute_sync()
        self.assertEqual(self.run.state, "previewed")

    def _set(self, value):
        self.params.set_param(PARAM, value)

    def test_param_not_set_guard_is_off(self):
        self.params.search([("key", "=", PARAM)]).unlink()
        self.assertFalse(self.Run._messaging_module_active())
        self.assertEqual(self.Run._blocking_modules_installed(), [])
        self.run.action_apply_selected()
        self.assertEqual(self.run.state, "applied")

    def test_empty_param_guard_is_off(self):
        self._set("")
        self.assertFalse(self.Run._messaging_module_active())
        self._set(" , ,")
        self.assertFalse(self.Run._messaging_module_active())

    def test_installed_module_blocks_apply(self):
        self._set("base")
        self.assertTrue(self.Run._messaging_module_active())
        self.assertEqual(self.Run._blocking_modules_installed(), ["base"])
        with self.assertRaises(UserError) as ctx:
            self.run.action_apply_selected()
        self.assertIn("base", str(ctx.exception.args[0]))
        self.assertIn(PARAM, str(ctx.exception.args[0]))
        self.assertEqual(self.run.state, "previewed")
        self.partner.invalidate_recordset(["phone"])
        self.assertEqual(self.partner.phone, "8 (495) 000-00-00")
        self.assertFalse(any(self.run.line_ids.mapped("applied")))

    def test_not_installed_or_unknown_module_guard_is_off(self):
        self._set("no_such_module_for_phone_format")
        self.assertFalse(self.Run._messaging_module_active())
        uninstalled = self.env["ir.module.module"].sudo().search(
            [("state", "=", "uninstalled")], limit=1)
        if uninstalled:
            self._set(uninstalled.name)
            self.assertFalse(self.Run._messaging_module_active())

    def test_list_parsing_spaces_empty_items_and_case(self):
        """Пробелы вокруг имён и пустые элементы игнорируются; регистр не
        важен (имена модулей Odoo — в нижнем регистре, список приводится к нему);
        повторы схлопываются; порядок — как в параметре."""
        self._set("  no_such_module ,, Contacts ,  BASE , base ,")
        self.assertEqual(
            self.Run._blocking_modules_installed(), ["contacts", "base"])
        self.assertTrue(self.Run._messaging_module_active())
        with self.assertRaises(UserError) as ctx:
            self.run.action_apply_selected()
        self.assertIn("contacts, base", str(ctx.exception.args[0]))


@tagged("post_install", "-at_install")
class TestApplyAccessRight(PhoneFormatCase):

    def test_system_user_without_partner_write_gets_user_error(self):
        self._allow_apply()
        self._park_pending_runs()
        user = new_test_user(
            self.env, login="phone_format_sys_only",
            groups="base.group_user,base.group_system")
        # Предпосылка теста: у такого пользователя нет права записи контактов.
        # В базе, где группа «Настройки» это право даёт, проверять нечего —
        # пропуск с названной причиной честнее ложного провала.
        if self.env["res.partner"].with_user(user).check_access_rights(
                "write", raise_exception=False):
            self.skipTest(
                "в этой базе группа «Настройки» даёт право записи контактов")
        partner = self._person("Контакт: права", phone="8 (495) 000-00-00")
        run = self.Run.create({
            "scope": "selected", "partner_domain": json.dumps(partner.ids)})
        run.action_compute_sync()
        self.assertEqual(run.line_apply_count, 1)
        with self.assertRaises(UserError):
            run.with_user(user).action_apply_selected()
        self.assertEqual(run.state, "previewed")
        self.assertEqual(run.total_applied, 0)
        self.assertFalse(any(run.line_ids.mapped("applied")))
        partner.invalidate_recordset(["phone"])
        self.assertEqual(partner.phone, "8 (495) 000-00-00")
