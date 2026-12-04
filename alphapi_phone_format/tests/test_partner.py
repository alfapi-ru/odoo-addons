# -*- coding: utf-8 -*-
# Copyright 2026 Sergey Pozdnyak (Альфа π)
# License LGPL-3.
"""Где срабатывает нормализация на карточке контакта.

По коду модуля: формат держит res.partner._phone_format для вида
INTERNATIONAL, а его зовут штатные onchange полей «Телефон» и «Мобильный»
(форма контакта). create() и write() модуль не переопределяет.
"""
from unittest.mock import patch

from odoo.tests import tagged

from .common import PhoneFormatCase

_PARTNER_LOGGER = "odoo.addons.alphapi_phone_format.models.res_partner"


@tagged("post_install", "-at_install")
class TestPartnerPhone(PhoneFormatCase):

    def _typed(self, field, value, **vals):
        """Значение поля после того, как его ввели в форме (сработал onchange)."""
        record = self.Partner.new(dict({"name": "Контакт в форме", field: value}, **vals))
        getattr(record, "_onchange_%s_validation" % field)()
        return record[field]

    # --- форма: поля phone и mobile -----------------------------------
    def test_onchange_formats_phone(self):
        self.assertEqual(self._typed("phone", "8 (495) 000-00-00"), "+7 (495) 000-00-00")
        self.assertEqual(self._typed("phone", "8 3435 12-34-56"), "+7 (3435) 12-34-56")
        self.assertEqual(self._typed("phone", "8 34350 1-23-45"), "+7 (34350) 1-23-45")
        self.assertEqual(
            self._typed("phone", "8 (495) 000-00-00 доб. 123"), "+7 (495) 000-00-00 доб. 123")

    def test_onchange_formats_mobile(self):
        self.assertEqual(self._typed("mobile", "89120000000"), "+7 (912) 000-00-00")
        self.assertEqual(self._typed("mobile", "8 343 123-45-67"), "+7 (343) 123-45-67")

    def test_onchange_does_not_depend_on_card_country_for_russian_number(self):
        for country in (False, self.ru.id, self.by.id):
            self.assertEqual(
                self._typed("phone", "8 (495) 000-00-00", country_id=country),
                "+7 (495) 000-00-00")

    def test_onchange_uses_card_country_for_number_without_country_code(self):
        self.assertEqual(
            self._typed("phone", "8 017 000-00-00", country_id=self.by.id),
            "+375 17 000-00-00")
        self.assertEqual(
            self._typed("mobile", "8 017 000-00-00", country_id=self.by.id),
            "+375 17 000-00-00")

    def test_onchange_leaves_what_cannot_be_formatted(self):
        """Мусор и буквы остаются как введены."""
        for raw in ("12345", "не звонить"):
            self.assertEqual(self._typed("phone", raw, country_id=self.ru.id), raw)
            self.assertEqual(self._typed("mobile", raw, country_id=self.ru.id), raw)

    def test_onchange_unknown_code_falls_back_to_standard_format(self):
        """Кода нет в справочнике — номер получает штатный формат Odoo."""
        self._drop_codes("939", "9390", "93900")
        self.assertEqual(
            self._typed("mobile", "8 939 000-00-00", country_id=self.ru.id),
            "+7 939 000-00-00")

    def test_onchange_on_empty_field(self):
        self.assertFalse(self._typed("phone", False))
        self.assertFalse(self._typed("mobile", ""))

    # --- _phone_format ------------------------------------------------
    def test_phone_format_only_overrides_international(self):
        """Вид E164 (он же вид по умолчанию) уходит в ядро без изменений."""
        partner = self._person("Контакт для E164", country_id=self.ru.id)
        raw = "8 (495) 000-00-00"
        self.assertEqual(
            partner._phone_format(raw, force_format="INTERNATIONAL"), "+7 (495) 000-00-00")
        self.assertEqual(partner._phone_format(raw, force_format="E164"), "+74950000000")
        self.assertEqual(partner._phone_format(raw), "+74950000000")

    def test_phone_format_explicit_country_wins(self):
        partner = self._person("Контакт с явной страной", country_id=self.ru.id)
        self.assertEqual(
            partner._phone_format(
                "8 017 000-00-00", country=self.by, force_format="INTERNATIONAL"),
            "+375 17 000-00-00")

    def test_phone_format_on_several_records(self):
        """На наборе из нескольких карточек метод не падает (страна карточки
        тогда не спрашивается)."""
        partners = self._person("Первый контакт набора") | self._person("Второй контакт набора")
        self.assertEqual(
            partners._phone_format("8 (495) 000-00-00", force_format="INTERNATIONAL"),
            "+7 (495) 000-00-00")
        self.assertEqual(
            self.Partner._phone_format("8 (495) 000-00-00", force_format="INTERNATIONAL"),
            "+7 (495) 000-00-00")

    def test_phone_region(self):
        company_code = self.env.company.country_id.code or None
        with_country = self._person("Контакт со страной", country_id=self.by.id)
        without_country = self._person("Контакт без страны")
        self.assertEqual(with_country._phone_region(), "BY")
        self.assertEqual(with_country._phone_region(self.ru), "RU")
        self.assertEqual(without_country._phone_region(), company_code)
        self.assertEqual((with_country | without_country)._phone_region(), company_code)

    def test_formatter_error_does_not_block_the_form(self):
        """Сбой движка не мешает сохранить карточку: в журнал пишется ошибка,
        номер получает штатный формат."""
        partner = self._person("Контакт для сбоя", country_id=self.ru.id)
        area_cls = type(self.Area)
        with patch.object(area_cls, "format_ru", side_effect=RuntimeError("сбой")), \
                self.assertLogs(_PARTNER_LOGGER, level="ERROR") as logs:
            value = partner._phone_format("8 (495) 000-00-00", force_format="INTERNATIONAL")
        self.assertEqual(value, "+7 495 000-00-00")
        self.assertIn("format_ru failed", logs.output[0])

    def test_formatted_value_is_still_understood_by_the_core(self):
        """Номер в виде модуля ядро по-прежнему разбирает: очищенный номер
        (E164) для поиска и рассылок получается тот же, с добавочным и без."""
        partner = self._person(
            "Контакт для очищенного номера", country_id=self.ru.id,
            phone="+7 (34350) 1-23-45", mobile="+7 (495) 000-00-00 доб. 123")
        self.assertEqual(partner.phone_get_sanitized_number("phone"), "+73435012345")
        self.assertEqual(partner.phone_get_sanitized_number("mobile"), "+74950000000")

    # --- запись мимо формы --------------------------------------------
    def test_orm_create_and_write_keep_the_value_as_is(self):
        """create() и write() модуль не трогает: номер, записанный мимо формы
        (импорт, API, код), хранится как пришёл — до мастера нормализации."""
        partner = self._person(
            "Контакт из импорта", phone="8 (495) 000-00-00", mobile="89120000000")
        self.assertEqual(partner.phone, "8 (495) 000-00-00")
        self.assertEqual(partner.mobile, "89120000000")
        partner.write({"phone": "8 343 123-45-67", "mobile": "8 912 000-00-00"})
        self.assertEqual(partner.phone, "8 343 123-45-67")
        self.assertEqual(partner.mobile, "8 912 000-00-00")

    # --- вход в мастер со списка контактов ----------------------------
    def test_action_normalize_phones_opens_wizard_for_selection(self):
        partners = self._person("Первый выбранный") | self._person("Второй выбранный")
        action = partners.action_normalize_phones()
        self.assertEqual(action["res_model"], "phone.normalize.wizard")
        self.assertEqual(action["target"], "new")
        self.assertEqual(action["context"]["active_model"], "res.partner")
        self.assertEqual(action["context"]["active_ids"], partners.ids)

    def test_server_action_is_bound_to_contact_list(self):
        server_action = self.env.ref("alphapi_phone_format.action_server_normalize_partners")
        self.assertEqual(server_action.binding_model_id.model, "res.partner")
        self.assertEqual(server_action.binding_view_types, "list")
        self.assertEqual(server_action.groups_id, self.env.ref("base.group_system"))
        partners = self._person("Контакт для действия")
        action = server_action.with_context(
            active_model="res.partner", active_ids=partners.ids, active_id=partners.id).run()
        self.assertEqual(action["res_model"], "phone.normalize.wizard")
        self.assertEqual(action["context"]["active_ids"], partners.ids)
