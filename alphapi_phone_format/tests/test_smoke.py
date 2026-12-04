# -*- coding: utf-8 -*-
# Copyright 2026 Sergey Pozdnyak (Альфа π)
# License LGPL-3.
"""Дымовая проверка глазами пользователя: формы, списки, мастер, права.

Всё делается от имени обычных внутренних пользователей, а не администратора:
формы открываются через odoo.tests.Form (те же default_get, onchange и проверка
обязательных полей, что и в интерфейсе), списки — тем же набором вызовов,
каким их открывает веб-клиент.
"""
from lxml import etree

from odoo.exceptions import AccessError
from odoo.tests import Form, new_test_user, tagged
from odoo.tools.safe_eval import safe_eval

from .common import PhoneFormatCase, grant_optional_form_groups

_MODULE = "alphapi_phone_format"


@tagged("post_install", "-at_install")
class TestSmoke(PhoneFormatCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # сотрудник без права править контакты
        cls.user_plain = new_test_user(
            cls.env, login="phone_format_plain", groups="base.group_user")
        # сотрудник, который ведёт контакты (группа «Создание контактов»)
        cls.user_contacts = new_test_user(
            cls.env, login="phone_format_contacts",
            groups="base.group_user,base.group_partner_manager")
        # сотрудник с группой «Настройки»: ей модуль даёт мастер и журнал
        cls.user_settings = new_test_user(
            cls.env, login="phone_format_settings",
            groups="base.group_user,base.group_partner_manager,base.group_system")
        # пользователи, которые открывают карточку контакта
        grant_optional_form_groups(cls.env, cls.user_contacts | cls.user_settings)

    def setUp(self):
        super().setUp()
        self._allow_apply()
        self._park_pending_runs()

    # ------------------------------------------------------------------
    def _open_menu_action(self, xmlid, user):
        """Открыть пункт меню, как веб-клиент: действие, виды, страница списка.
        Возвращает модель от имени пользователя и разобранные виды."""
        action = self.env["ir.actions.actions"].with_user(user)._for_xml_id(xmlid)
        model = self.env[action["res_model"]].with_user(user)
        requested = [(view_id, view_type) for view_id, view_type in action["views"]]
        requested.append((False, "search"))
        views = {
            view_type: etree.fromstring(view["arch"])
            for view_type, view in model.get_views(requested)["views"].items()}
        if "tree" in views:
            fields_in_list = views["tree"].xpath("//field/@name")
            model.search_read([], fields_in_list, limit=80)
        return model, views

    def _reachable_menu_ids(self, user):
        """Пункты меню, до которых пользователь доходит от корня: пункт под
        скрытым родителем сам по себе «виден», но в интерфейсе недостижим."""
        menus = self.env["ir.ui.menu"].with_user(user).load_menus(False)
        reachable, queue = set(), list(menus["root"]["children"])
        while queue:
            menu_id = queue.pop()
            if menu_id not in reachable:
                reachable.add(menu_id)
                queue.extend(menus[menu_id]["children"])
        return reachable

    def _use_search_view(self, model, search_arch):
        """Каждый фильтр, группировка и поле поиска из вида поиска."""
        for node in search_arch.xpath("//filter[@domain]"):
            model.search_count(safe_eval(node.get("domain")))
        for node in search_arch.xpath("//filter[@context]"):
            group_by = safe_eval(node.get("context"))["group_by"]
            model.read_group([], [group_by], [group_by])
        for node in search_arch.xpath("//field"):
            model.search_count([(node.get("name"), "ilike", "34")])

    # --- форма контакта -----------------------------------------------
    def test_contact_form_new_and_edit(self):
        """Создать контакт с телефоном в форме, сохранить, открыть и поправить."""
        Partner = self.env["res.partner"].with_user(self.user_contacts)
        form = Form(Partner)
        form.name = "Контакт из формы"
        form.phone = "8 (495) 000-00-00"
        self.assertEqual(form.phone, "+7 (495) 000-00-00")
        form.mobile = "89120000000"
        self.assertEqual(form.mobile, "+7 (912) 000-00-00")
        partner = form.save()
        self.assertEqual(partner.phone, "+7 (495) 000-00-00")
        self.assertEqual(partner.mobile, "+7 (912) 000-00-00")

        with Form(partner) as form:
            form.phone = "8 3435 12-34-56"
            self.assertEqual(form.phone, "+7 (3435) 12-34-56")
            form.mobile = "8 34350 1-23-45 доб. 12"
            self.assertEqual(form.mobile, "+7 (34350) 1-23-45 доб. 12")
        self.assertEqual(partner.phone, "+7 (3435) 12-34-56")
        self.assertEqual(partner.mobile, "+7 (34350) 1-23-45 доб. 12")

    def test_contact_form_country_and_unformattable_values(self):
        Partner = self.env["res.partner"].with_user(self.user_contacts)
        form = Form(Partner)
        form.name = "Зарубежный контакт из формы"
        form.country_id = self.by
        form.phone = "8 017 000-00-00"
        self.assertEqual(form.phone, "+375 17 000-00-00")
        form.mobile = "не звонить"
        self.assertEqual(form.mobile, "не звонить")
        partner = form.save()
        self.assertEqual(partner.phone, "+375 17 000-00-00")
        self.assertEqual(partner.mobile, "не звонить")
        # карточка с такими значениями открывается и сохраняется повторно
        with Form(partner) as form:
            form.name = "Зарубежный контакт из формы, правка"
        self.assertEqual(partner.mobile, "не звонить")

    # --- справочник кодов ---------------------------------------------
    def test_area_code_list_form_and_search(self):
        model, views = self._open_menu_action(
            _MODULE + ".action_phone_area_code", self.user_contacts)
        self.assertEqual(model._name, "phone.area.code")
        self.assertEqual(set(views), {"tree", "form", "search"})
        self._use_search_view(model, views["search"])

        record = model.search([("code", "=", "34350")])
        with Form(record) as form:
            self.assertEqual(form.code_len, 5)
            self.assertEqual(form.subscriber_len, 5)
            form.city = "Город из теста"
        self.assertEqual(record.city, "Город из теста")

        # новая строка в редактируемом списке
        tree_view = _MODULE + ".view_phone_area_code_tree"
        with Form(model, view=tree_view) as row:
            row.code = "00000"
            row.kind = "service"
        created = model.search([("code", "=", "00000")])
        self.assertEqual(len(created), 1)
        self.assertEqual(created.code_len, 5)
        self.assertEqual(created.country_id, self.ru)

        # и через форму
        with Form(model) as form:
            form.code = "0000"
            form.region_id = self.env["res.country.state"].search(
                [("country_id", "=", self.ru.id)], limit=1)
        self.assertEqual(model.search([("code", "=", "0000")]).subscriber_len, 6)

    def test_area_code_access_by_group(self):
        Plain = self.env["phone.area.code"].with_user(self.user_plain)
        code = Plain.search([("code", "=", "495")])
        self.assertEqual(code.read(["code", "code_len", "subscriber_len", "kind"])[0]["code_len"], 3)
        with self.assertRaises(AccessError):
            code.write({"city": "Город из теста"})
        with self.assertRaises(AccessError):
            Plain.create({"code": "00000"})

        Contacts = self.env["phone.area.code"].with_user(self.user_contacts)
        created = Contacts.create({"code": "00000"})
        created.write({"city": "Город из теста"})
        with self.assertRaises(AccessError):
            created.unlink()

        created.with_user(self.user_settings).unlink()
        self.assertFalse(created.exists())

    # --- мастер и журнал ----------------------------------------------
    def test_wizard_and_log_are_closed_for_other_groups(self):
        for user in (self.user_plain, self.user_contacts):
            for model in ("phone.normalize.wizard", "phone.format.run", "phone.format.run.line"):
                with self.assertRaises(AccessError, msg="%s / %s" % (user.login, model)):
                    self.env[model].with_user(user).search([])
            bindings = self.env["ir.actions.actions"].with_user(user).get_bindings("res.partner")
            self.assertNotIn(
                self.env.ref(_MODULE + ".action_server_normalize_partners").id,
                [action["id"] for action in bindings.get("action", [])])

    def test_menus_and_list_action_for_settings_user(self):
        reachable = self._reachable_menu_ids(self.user_settings)
        for name in ("menu_phone_root", "menu_phone_area_code",
                     "menu_phone_normalize", "menu_phone_runs"):
            self.assertIn(self.env.ref("%s.%s" % (_MODULE, name)).id, reachable, name)
        bindings = self.env["ir.actions.actions"].with_user(
            self.user_settings).get_bindings("res.partner")
        self.assertIn(
            self.env.ref(_MODULE + ".action_server_normalize_partners").id,
            [action["id"] for action in bindings.get("action", [])])

    def test_wizard_from_contact_list_to_apply(self):
        """Весь путь: выбрать контакты в списке — «Проверить» — снять галочку
        со строки — «Применить отмеченные» — «Отменить»."""
        user = self.user_settings
        first = self._person("Первый контакт пути", phone="8 (495) 000-00-00", mobile="89120000000")
        second = self._person("Второй контакт пути", phone="8 343 123-45-67")
        partners = first | second

        action = partners.with_user(user).action_normalize_phones()
        wizard_form = Form(self.env[action["res_model"]].with_user(user).with_context(
            **action["context"]))
        self.assertEqual(wizard_form.scope, "selected")
        self.assertTrue(wizard_form.include_archived)
        wizard = wizard_form.save()
        self.assertEqual(wizard.partner_ids, partners)

        result = wizard.action_run()
        run = self.env[result["res_model"]].with_user(user).browse(result["res_id"])
        self.assertEqual(first.phone, "8 (495) 000-00-00")

        with Form(run) as run_form:
            self.assertEqual(run_form.state, "previewed")
            self.assertEqual(run_form.total_changed, 3)
            self.assertEqual(run_form.line_apply_count, 3)
            self.assertEqual(len(run_form.line_ids), 3)
            with run_form.line_ids.edit(1) as line:
                self.assertEqual(line.old_value, "89120000000")
                self.assertEqual(line.new_value, "+7 (912) 000-00-00")
                line.to_apply = False
        self.assertEqual(run.line_apply_count, 2)

        run.action_apply_selected()
        partners.invalidate_recordset()
        self.assertEqual(first.phone, "+7 (495) 000-00-00")
        self.assertEqual(first.mobile, "89120000000")
        self.assertEqual(second.phone, "+7 (343) 123-45-67")
        with Form(run) as run_form:
            self.assertEqual(run_form.state, "applied")
            self.assertEqual(run_form.total_applied, 2)

        lines_action = run.action_view_lines()
        self.assertEqual(
            len(self.env[lines_action["res_model"]].with_user(user).search_read(
                lines_action["domain"], ["partner_id", "field", "old_value", "new_value",
                                         "rule", "to_apply", "applied"])), 3)

        run.action_rollback()
        partners.invalidate_recordset()
        self.assertEqual(first.phone, "8 (495) 000-00-00")
        self.assertEqual(second.phone, "8 343 123-45-67")
        self.assertEqual(run.state, "rolled_back")

    def test_wizard_from_menu_for_whole_base(self):
        """Мастер из меню: без выбранных контактов «Проверить» требует их
        указать; охват «Вся база» ставит операцию в очередь планировщика."""
        user = self.user_settings
        model, views = self._open_menu_action(
            _MODULE + ".action_phone_normalize_wizard", user)
        self.assertEqual(model._name, "phone.normalize.wizard")
        self.assertIn("form", views)

        partner = self._person("Контакт для мастера из меню", phone="8 (495) 000-00-00")
        wizard_form = Form(model)
        wizard_form.partner_ids.add(partner)
        wizard = wizard_form.save()
        self.assertEqual(wizard.partner_ids, partner)
        self.assertTrue(wizard.read()[0]["id"])

        wizard_form = Form(model)
        wizard_form.scope = "all"
        result = wizard_form.save().action_run()
        run = self.env[result["res_model"]].with_user(user).browse(result["res_id"])
        self.assertEqual(run.state, "computing")
        with Form(run) as run_form:
            self.assertEqual(run_form.scope, "all")
            self.assertEqual(len(run_form.line_ids), 0)

    def test_log_list_form_and_computed_fields(self):
        user = self.user_settings
        partner = self._person("Контакт для журнала", phone="8 (495) 000-00-00")
        wizard = self.env["phone.normalize.wizard"].with_user(user).with_context(
            active_model="res.partner", active_ids=partner.ids).create({})
        run_id = wizard.action_run()["res_id"]

        model, views = self._open_menu_action(_MODULE + ".action_phone_format_run", user)
        self.assertEqual(model._name, "phone.format.run")
        self.assertEqual(set(views), {"tree", "form", "search"})
        self.assertIn(run_id, model.search([]).ids)

        run = model.browse(run_id)
        with Form(run) as run_form:
            self.assertEqual(run_form.n_processed, 1)
        # кнопка «Создать» в журнале: пустая операция открывается и сохраняется
        new_form = Form(model)
        self.assertEqual(new_form.state, "draft")
        self.assertEqual(new_form.line_apply_count, 0)
        self.assertEqual(new_form.save().state, "draft")
        # список строк операции (вид по умолчанию)
        line_model = self.env["phone.format.run.line"].with_user(user)
        self.assertEqual(
            set(line_model.get_views([(False, "tree"), (False, "search")])["views"]),
            {"tree", "search"})
        # все поля моделей модуля, включая вычисляемые, читаются пользователем
        values = run.read()[0]
        self.assertEqual((values["line_count"], values["line_apply_count"]), (1, 1))
        line_values = run.line_ids.read()[0]
        self.assertEqual(line_values["new_value"], "+7 (495) 000-00-00")
        code_values = self.env["phone.area.code"].with_user(user).search(
            [("code", "=", "495")]).read()[0]
        self.assertEqual((code_values["code_len"], code_values["subscriber_len"]), (3, 7))
