# -*- coding: utf-8 -*-
# Copyright 2026 Sergey Pozdnyak (Альфа π)
# License LGPL-3.
"""Мастер массовой нормализации, журнал прогонов и планировщик."""
import json
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.alphapi_phone_format.models import phone_format_run

from .common import CRON_XMLID, PhoneFormatCase

_RUN_LOGGER = "odoo.addons.alphapi_phone_format.models.phone_format_run"


class RunCase(PhoneFormatCase):
    """Набор контактов на все исходы расчёта."""

    def setUp(self):
        super().setUp()
        self._allow_apply()
        self._park_pending_runs()
        self._drop_codes("939", "9390", "93900")
        person = self._person
        self.p_city = person(
            "Контакт: городской и мобильный", country_id=self.ru.id,
            phone="8 (495) 000-00-00", mobile="89120000000")
        self.p_same = person("Контакт: номер уже в формате", phone="+7 (343) 123-45-67")
        self.p_bad = person("Контакт: мусор и буквы", phone="12345", mobile="не звонить")
        self.p_multi = person(
            "Контакт: два номера в поле", phone="8 (495) 000-00-00, 8 (495) 123-45-67")
        self.p_unknown = person("Контакт: неизвестный код", mobile="+7 939 000-00-00")
        self.p_by = person(
            "Контакт: зарубежная карточка", country_id=self.by.id, phone="8 017 000-00-00")
        self.p_none = person("Контакт: без телефонов")
        self.p_arch = person("Контакт: архивный", phone="8 3435 12-34-56", active=False)
        self.active_partners = (
            self.p_city | self.p_same | self.p_bad | self.p_multi
            | self.p_unknown | self.p_by | self.p_none)
        self.all_partners = self.active_partners | self.p_arch

    # ------------------------------------------------------------------
    def _phones(self):
        """Телефоны тестовых контактов, как они лежат в базе."""
        partners = self.all_partners.with_context(active_test=False)
        partners.invalidate_recordset(["phone", "mobile"])
        return {partner.id: (partner.phone, partner.mobile) for partner in partners}

    def _preview(self, partners, **vals):
        """Мастер со списка контактов: выбрать записи и нажать «Проверить»."""
        wizard = self.Wizard.with_context(
            active_model="res.partner", active_ids=partners.ids).create(vals)
        action = wizard.action_run()
        self.assertEqual(action["res_model"], "phone.format.run")
        return self.Run.browse(action["res_id"])

    def _run_for(self, partners, **vals):
        """Операция по заданным контактам без мастера."""
        return self.Run.create(dict(
            {"scope": "selected", "partner_domain": json.dumps(partners.ids)}, **vals))

    @staticmethod
    def _lines(run):
        return {(line.partner_id.id, line.field): line for line in run.line_ids}

    def assertCounters(self, run, **expected):
        got = {name: run[name] for name in expected}
        self.assertEqual(got, expected)


@tagged("post_install", "-at_install")
class TestNormalizeWizard(RunCase):

    # --- мастер -------------------------------------------------------
    def test_wizard_takes_selection_from_context(self):
        wizard = self.Wizard.with_context(
            active_model="res.partner", active_ids=self.active_partners.ids).create({})
        self.assertEqual(wizard.scope, "selected")
        self.assertEqual(set(wizard.partner_ids.ids), set(self.active_partners.ids))
        self.assertTrue(wizard.include_archived)

    def test_wizard_ignores_selection_of_another_model(self):
        wizard = self.Wizard.with_context(
            active_model="res.users", active_ids=self.env.user.ids).create({})
        self.assertFalse(wizard.partner_ids)

    def test_wizard_needs_contacts_for_selected_scope(self):
        runs = self.Run.search_count([])
        with self.assertRaises(UserError):
            self.Wizard.create({}).action_run()
        self.assertEqual(self.Run.search_count([]), runs)

    # --- предпросмотр -------------------------------------------------
    def test_preview_writes_nothing_to_contacts(self):
        before = self._phones()
        run = self._preview(self.active_partners)
        self.assertEqual(run.state, "previewed")
        self.assertEqual(self._phones(), before)

    def test_preview_fills_the_log(self):
        run = self._preview(self.active_partners)
        self.assertEqual(run.scope, "selected")
        self.assertTrue(run.name.startswith("Нормализация "))
        self.assertEqual(sorted(json.loads(run.partner_domain)), sorted(self.active_partners.ids))
        self.assertTrue(run.date_start)
        self.assertTrue(run.date_done)
        self.assertFalse(run.date_applied)
        self.assertCounters(
            run,
            n_processed=6,       # контакт без телефонов в расчёт не попадает
            total_changed=3,     # два поля городского контакта и одно зарубежного
            total_skipped=4,
            total_applied=0,
            n_ok_same=1,
            n_invalid=1,
            n_letters=1,
            n_multi=1,
            n_unknown=1,
            n_foreign=0,
            n_error=0,
        )
        self.assertEqual(run.last_id, self.p_by.id)
        lines = self._lines(run)
        self.assertEqual(set(lines), {
            (self.p_city.id, "phone"), (self.p_city.id, "mobile"), (self.p_by.id, "phone")})
        expected = {
            (self.p_city.id, "phone"): ("8 (495) 000-00-00", "+7 (495) 000-00-00", "ru_default"),
            (self.p_city.id, "mobile"): ("89120000000", "+7 (912) 000-00-00", "ru_default"),
            (self.p_by.id, "phone"): ("8 017 000-00-00", "+375 17 000-00-00", "card_country"),
        }
        for key, values in expected.items():
            line = lines[key]
            self.assertEqual((line.old_value, line.new_value, line.rule), values)
            self.assertTrue(line.to_apply)
            self.assertFalse(line.applied)
        self.assertEqual(run.line_count, 3)
        self.assertEqual(run.line_apply_count, 3)

    def test_preview_of_explicit_plus_rule(self):
        partner = self._person("Контакт: номер с плюсом", phone="+7 495 123 45 67")
        run = self._preview(partner)
        line = run.line_ids
        self.assertEqual(len(line), 1)
        self.assertEqual(
            (line.old_value, line.new_value, line.rule),
            ("+7 495 123 45 67", "+7 (495) 123-45-67", "explicit_plus"))

    def test_format_error_is_counted_and_does_not_stop_the_batch(self):
        original = type(self.Area).format_ru

        def flaky(area, raw, region=None):
            if raw == "12345":
                raise RuntimeError("сбой формата")
            return original(area, raw, region=region)

        with patch.object(type(self.Area), "format_ru", flaky), \
                self.assertLogs(_RUN_LOGGER, level="ERROR"):
            run = self._preview(self.active_partners)
        self.assertEqual(run.state, "previewed")
        self.assertCounters(
            run, n_processed=6, total_changed=3, n_error=1, n_invalid=0, total_skipped=4)

    # --- применение ---------------------------------------------------
    def test_apply_writes_contacts_and_marks_lines(self):
        before = self._phones()
        run = self._preview(self.active_partners)
        result = run.action_apply_selected()
        after = self._phones()
        self.assertEqual(after[self.p_city.id], ("+7 (495) 000-00-00", "+7 (912) 000-00-00"))
        self.assertEqual(after[self.p_by.id], ("+375 17 000-00-00", False))
        for partner in (self.p_same, self.p_bad, self.p_multi, self.p_unknown,
                        self.p_none, self.p_arch):
            self.assertEqual(after[partner.id], before[partner.id], partner.name)
        self.assertEqual(run.state, "applied")
        self.assertTrue(run.date_applied)
        self.assertCounters(run, total_applied=3, total_changed=3)
        self.assertTrue(all(run.line_ids.mapped("applied")))
        self.assertEqual(run.line_apply_count, 0)
        self.assertEqual(result["tag"], "display_notification")
        self.assertIn("3", result["params"]["message"])

    def test_apply_goes_in_chunks(self):
        run = self._preview(self.active_partners)
        with patch.object(phone_format_run, "_APPLY_CHUNK", 1):
            run.action_apply_selected()
        self.assertEqual(run.state, "applied")
        self.assertCounters(run, total_applied=3)
        self.assertEqual(self._phones()[self.p_city.id], ("+7 (495) 000-00-00", "+7 (912) 000-00-00"))

    def test_apply_only_ticked_lines_and_resume(self):
        run = self._preview(self.active_partners)
        mobile_line = self._lines(run)[(self.p_city.id, "mobile")]
        mobile_line.to_apply = False
        self.assertEqual(run.line_apply_count, 2)
        run.action_apply_selected()
        self.assertEqual(self._phones()[self.p_city.id], ("+7 (495) 000-00-00", "89120000000"))
        self.assertCounters(run, total_applied=2)
        self.assertFalse(mobile_line.applied)
        # отмеченных и не применённых строк не осталось
        with self.assertRaises(UserError):
            run.action_apply_selected()
        # дозапуск: отметить оставшуюся строку и применить
        mobile_line.to_apply = True
        run.action_apply_selected()
        self.assertEqual(self._phones()[self.p_city.id], ("+7 (495) 000-00-00", "+7 (912) 000-00-00"))
        self.assertCounters(run, total_applied=3)
        self.assertEqual(run.state, "applied")

    def test_apply_needs_a_previewed_run(self):
        run = self._run_for(self.active_partners)
        self.assertEqual(run.state, "draft")
        with self.assertRaises(UserError):
            run.action_apply_selected()

    def test_apply_is_refused_when_guard_is_on(self):
        before = self._phones()
        run = self._preview(self.active_partners)
        self._allow_apply(blocked=True)
        with self.assertRaises(UserError):
            run.action_apply_selected()
        self.assertEqual(run.state, "previewed")
        self.assertEqual(self._phones(), before)

    def test_guard_itself_answers_without_error(self):
        """Сама защита (без подмены) читает список модулей базы и отвечает да/нет."""
        answer = phone_format_run.PhoneFormatRun._messaging_module_active(self.Run)
        self.assertIsInstance(answer, bool)

    # --- откат --------------------------------------------------------
    def test_rollback_restores_only_untouched_values(self):
        before = self._phones()
        run = self._preview(self.active_partners)
        run.action_apply_selected()
        self.p_by.phone = "+375 17 123-45-67"      # правка после применения
        run.action_rollback()
        after = self._phones()
        self.assertEqual(after[self.p_city.id], before[self.p_city.id])
        self.assertEqual(after[self.p_by.id], ("+375 17 123-45-67", False))
        self.assertEqual(run.state, "rolled_back")
        self.assertEqual(
            run.note, "Отмена: возвращено 2, пропущено (изменено после применения) 1")
        lines = self._lines(run)
        self.assertFalse(lines[(self.p_city.id, "phone")].applied)
        self.assertFalse(lines[(self.p_city.id, "mobile")].applied)
        self.assertTrue(lines[(self.p_by.id, "phone")].applied)
        with self.assertRaises(UserError):
            run.action_rollback()

    def test_rollback_needs_an_applied_run(self):
        run = self._preview(self.active_partners)
        with self.assertRaises(UserError):
            run.action_rollback()

    # --- охват и пакеты -----------------------------------------------
    def test_archived_contacts_follow_the_flag(self):
        with_archived = self._run_for(self.all_partners)
        with_archived.action_compute_sync()
        self.assertCounters(with_archived, n_processed=7, total_changed=4)
        line = self._lines(with_archived)[(self.p_arch.id, "phone")]
        self.assertEqual(line.new_value, "+7 (3435) 12-34-56")

        without = self._run_for(self.all_partners, include_archived=False)
        without.action_compute_sync()
        self.assertCounters(without, n_processed=6, total_changed=3)
        self.assertNotIn((self.p_arch.id, "phone"), self._lines(without))

        with_archived.action_apply_selected()
        self.assertEqual(self._phones()[self.p_arch.id], ("+7 (3435) 12-34-56", False))
        self.assertFalse(self.p_arch.active)

    def test_compute_goes_in_batches(self):
        run = self._run_for(self.active_partners, batch_size=2)
        seen = []
        while run._compute_batch():
            seen.append((run.n_processed, run.last_id))
        self.assertEqual([processed for processed, _last in seen], [2, 4, 6])
        self.assertEqual([last for _processed, last in seen],
                         [self.p_same.id, self.p_multi.id, self.p_by.id])
        self.assertCounters(run, total_changed=3, total_skipped=4, n_ok_same=1)
        self.assertEqual(len(run.line_ids), 3)

    def test_selected_scope_without_ids_touches_nothing(self):
        run = self.Run.create({"scope": "selected"})
        self.assertEqual(run._domain(), [("id", "=", 0)])
        run.action_compute_sync()
        self.assertEqual(run.state, "previewed")
        self.assertCounters(run, n_processed=0, total_changed=0, total_skipped=0)
        self.assertFalse(run.line_ids)

    # --- журнал -------------------------------------------------------
    def test_view_lines_action(self):
        run = self._preview(self.active_partners)
        action = run.action_view_lines()
        self.assertEqual(action["res_model"], "phone.format.run.line")
        self.assertEqual(self.Line.search(action["domain"]), run.line_ids)

    def test_lines_are_removed_with_the_run(self):
        run = self._preview(self.active_partners)
        line_ids = run.line_ids.ids
        self.assertTrue(line_ids)
        run.unlink()
        self.assertFalse(self.Line.browse(line_ids).exists())


@tagged("post_install", "-at_install")
class TestBackgroundRun(RunCase):
    """Охват «Вся база» и метод планировщика."""

    def _expected_triggers(self, before):
        # Odoo не ставит немедленный запуск выключенному заданию.
        return before + (1 if self.env.ref(CRON_XMLID).sudo().active else 0)

    def test_scheduled_action_definition(self):
        cron = self.env.ref(CRON_XMLID)
        self.assertEqual(cron.model_id.model, "phone.format.run")
        self.assertEqual(cron.state, "code")
        self.assertEqual(cron.code, "model._cron_process()")

    def test_cron_with_empty_queue_is_a_no_op(self):
        self.assertFalse(self.Run.search([("state", "in", ("computing", "applying"))]))
        runs = self.Run.search_count([])
        before = self._phones()
        self.assertIsNone(self.Run._cron_process())
        self.env.ref(CRON_XMLID).ir_actions_server_id.run()
        self.assertEqual(self.Run.search_count([]), runs)
        self.assertEqual(self._phones(), before)

    def test_cron_computes_a_pending_run(self):
        before = self._phones()
        run = self._run_for(self.active_partners, batch_size=1)
        run.state = "computing"
        self.env.ref(CRON_XMLID).ir_actions_server_id.run()
        self.assertEqual(run.state, "previewed")
        self.assertTrue(run.date_done)
        self.assertCounters(run, n_processed=6, total_changed=3, total_skipped=4)
        self.assertEqual(self._phones(), before)

    def test_wizard_for_whole_base_starts_background_run(self):
        before = self._phones()
        triggers = self._cron_triggers()
        action = self.Wizard.create({"scope": "all"}).action_run()
        run = self.Run.browse(action["res_id"])
        self.assertEqual(run.scope, "all")
        self.assertEqual(run.state, "computing")
        self.assertTrue(run.date_start)
        self.assertFalse(run.partner_domain)
        self.assertFalse(run.line_ids)
        self.assertEqual(self._cron_triggers(), self._expected_triggers(triggers))
        self.assertEqual(self._phones(), before)

        # охват — все контакты, у которых заполнен телефон или мобильный
        found = set(self.Partner.with_context(active_test=False).search(run._domain()).ids)
        with_phones = self.all_partners - self.p_none
        self.assertTrue(set(with_phones.ids) <= found)
        self.assertNotIn(self.p_none.id, found)

        # Дальше работает планировщик. Курсор ставим перед тестовыми контактами:
        # они созданы последними, так что обходится только их хвост базы.
        run.last_id = min(self.all_partners.ids) - 1
        self.Run._cron_process()
        self.assertEqual(run.state, "previewed")
        self.assertTrue(run.date_done)
        self.assertCounters(run, n_processed=7, total_changed=4, total_skipped=4, n_ok_same=1)
        self.assertEqual(self._phones(), before)

    def test_large_apply_goes_to_background(self):
        before = self._phones()
        run = self._preview(self.active_partners)
        triggers = self._cron_triggers()
        with patch.object(phone_format_run, "_SYNC_APPLY_MAX", 1), \
                patch.object(phone_format_run, "_APPLY_CHUNK", 2):
            result = run.action_apply_selected()
            self.assertEqual(result["tag"], "display_notification")
            self.assertEqual(run.state, "applying")
            self.assertCounters(run, total_applied=0)
            self.assertEqual(self._phones(), before)
            self.assertEqual(self._cron_triggers(), self._expected_triggers(triggers))
            self.Run._cron_process()
        self.assertEqual(run.state, "applied")
        self.assertTrue(run.date_applied)
        self.assertCounters(run, total_applied=3)
        after = self._phones()
        self.assertEqual(after[self.p_city.id], ("+7 (495) 000-00-00", "+7 (912) 000-00-00"))
        self.assertEqual(after[self.p_by.id], ("+375 17 000-00-00", False))

    def test_cron_marks_failed_run_and_goes_on(self):
        broken = self._run_for(self.active_partners)
        healthy = self._run_for(self.p_city)
        (broken | healthy).write({"state": "computing"})
        original = type(self.Run)._compute_batch

        def flaky(run):
            if run.id == broken.id:
                raise RuntimeError("сбой расчёта")
            return original(run)

        with patch.object(type(self.Run), "_compute_batch", flaky), \
                self.assertLogs(_RUN_LOGGER, level="ERROR"):
            self.Run._cron_process()
        self.assertEqual(broken.state, "failed")
        self.assertIn("сбой расчёта", broken.note)
        self.assertEqual(healthy.state, "previewed")
        self.assertCounters(healthy, n_processed=1, total_changed=2)
