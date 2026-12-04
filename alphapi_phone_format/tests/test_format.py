# -*- coding: utf-8 -*-
# Copyright 2026 Sergey Pozdnyak (Альфа π)
# License LGPL-3.
"""Движок форматирования phone.area.code.format_ru: что он делает с номером."""
from unittest.mock import patch

import phonenumbers

from odoo.tests import tagged

from odoo.addons.alphapi_phone_format.models import phone_area_code

from .common import PhoneFormatCase


@tagged("post_install", "-at_install")
class TestFormatRu(PhoneFormatCase):

    def assertFormatted(self, raw, expected, rule=None, region=None):
        status, value, got_rule = self.Area.format_ru(raw, region=region)
        self.assertEqual((status, value), ("ok", expected), "вход: %r" % (raw,))
        if rule:
            self.assertEqual(got_rule, rule, "вход: %r" % (raw,))

    def assertSkipped(self, raw, status, region=None):
        """Номер не форматируется: статус, исходная строка как есть, без правила."""
        self.assertEqual(
            self.Area.format_ru(raw, region=region), (status, raw, False),
            "вход: %r" % (raw,))

    # --- российские номера --------------------------------------------
    def test_library_alone_does_not_show_the_code(self):
        """Исходная задача: библиотека phonenumbers группирует российский номер
        как 3-3-2-2 при любой длине кода города."""
        number = phonenumbers.parse("+7 34350 1-23-45", None)
        self.assertEqual(
            phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.INTERNATIONAL),
            "+7 343 501-23-45")
        self.assertFormatted("+7 34350 1-23-45", "+7 (34350) 1-23-45")

    def test_mobile(self):
        expected = "+7 (912) 000-00-00"
        self.assertFormatted("89120000000", expected, "ru_default")
        self.assertFormatted("8 912 000-00-00", expected, "ru_default")
        self.assertFormatted("8(912)000-00-00", expected, "ru_default")
        self.assertFormatted("912 000 00 00", expected, "ru_default")
        self.assertFormatted("+7 912 000 00 00", expected, "explicit_plus")

    def test_city_code_of_three_digits(self):
        self.assertFormatted("8 (495) 000-00-00", "+7 (495) 000-00-00", "ru_default")
        self.assertFormatted("8 343 123-45-67", "+7 (343) 123-45-67", "ru_default")
        self.assertFormatted("+7 495 123 45 67", "+7 (495) 123-45-67", "explicit_plus")

    def test_city_code_of_four_digits(self):
        self.assertFormatted("8 3435 12-34-56", "+7 (3435) 12-34-56", "ru_default")
        self.assertFormatted("8 (8442) 12-34-56", "+7 (8442) 12-34-56", "ru_default")

    def test_city_code_of_five_digits(self):
        self.assertFormatted("8 34350 1-23-45", "+7 (34350) 1-23-45", "ru_default")
        self.assertFormatted("8 (84457) 1-23-45", "+7 (84457) 1-23-45", "ru_default")

    def test_code_is_taken_from_directory_not_from_brackets(self):
        """Как бы пользователь ни расставил скобки и дефисы, код берётся из
        справочника: длина кода не угадывается по записи номера."""
        self.assertFormatted("8 (343) 501-23-45", "+7 (34350) 1-23-45")
        self.assertFormatted("8 (343) 512-34-56", "+7 (3435) 12-34-56")
        self.assertFormatted("8 (3431) 23-45-67", "+7 (343) 123-45-67")

    def test_service_code(self):
        self.assertFormatted("8 800 000-00-00", "+7 (800) 000-00-00", "ru_default")

    def test_leading_eight_seven_and_no_prefix(self):
        expected = "+7 (495) 000-00-00"
        self.assertFormatted("8 495 000-00-00", expected, "ru_default")
        self.assertFormatted("8-495-000-00-00", expected, "ru_default")
        self.assertFormatted("8(495)0000000", expected, "ru_default")
        self.assertFormatted("8 495 000.00.00", expected, "ru_default")
        self.assertFormatted("7 495 000-00-00", expected, "ru_default")
        self.assertFormatted("(495) 000-00-00", expected, "ru_default")
        self.assertFormatted("  8 (495) 000-00-00  ", expected, "ru_default")

    def test_normalized_number_is_stable(self):
        """Уже нормализованный номер повторное форматирование не меняет."""
        for value in (
                "+7 (912) 000-00-00",
                "+7 (495) 000-00-00",
                "+7 (343) 123-45-67",
                "+7 (3435) 12-34-56",
                "+7 (34350) 1-23-45",
                "+7 (800) 000-00-00",
                "+7 (495) 000-00-00 доб. 123",
                "+375 17 000-00-00",
                "+49 30 123456"):
            self.assertFormatted(value, value, "explicit_plus")

    def test_shorter_code_can_be_resplit_by_longer_one(self):
        """Следствие правила «самый длинный код»: номер кода «3435», абонентская
        часть которого начинается с нуля, совпадает с началом кода «34350»
        и делится по нему."""
        self.assertFormatted("+7 (3435) 00-00-00", "+7 (34350) 0-00-00")

    # --- добавочный ---------------------------------------------------
    def test_extension(self):
        expected = "+7 (495) 000-00-00 доб. 123"
        self.assertFormatted("8 (495) 000-00-00 доб. 123", expected)
        self.assertFormatted("8 (495) 000-00-00 доб.123", expected)
        self.assertFormatted("8 (495) 000-00-00 (доб. 123)", expected)
        self.assertFormatted("8 (495) 000-00-00 добавочный 123", expected)
        self.assertFormatted("8 (495) 000-00-00 вн. 123", expected)
        self.assertFormatted("8 (495) 000-00-00 доп 123", expected)
        self.assertFormatted("+7 495 000-00-00 ext 123", expected)
        self.assertFormatted("+7 495 000-00-00 x123", expected)
        self.assertFormatted("8 (495) 000-00-00 ДОБ № 123", expected)

    def test_extension_keeps_leading_zero(self):
        self.assertFormatted("8 (495) 000-00-00 (доб.0123)", "+7 (495) 000-00-00 доб. 0123")

    def test_extension_on_foreign_number(self):
        self.assertFormatted("+49 (30) 12-34-56 доб. 12", "+49 30 123456 доб. 12")

    def test_extension_word_without_digits_is_letters(self):
        self.assertSkipped("8 (495) 000-00-00 доб.", "letters")

    # --- то, что модуль не трогает ------------------------------------
    def test_empty(self):
        for raw in ("", None, False, "   "):
            self.assertEqual(self.Area.format_ru(raw), ("empty", "", False))

    def test_garbage_is_invalid(self):
        self.assertSkipped("12345", "invalid")
        self.assertSkipped("8 495 000-00-0", "invalid")      # цифрой меньше
        self.assertSkipped("8 495 000-00-000", "invalid")    # цифрой больше
        self.assertSkipped("+7 000 000-00-00", "invalid")    # такого кода нет в плане нумерации
        self.assertSkipped("---", "invalid")

    def test_letters(self):
        self.assertSkipped("не звонить", "letters")
        self.assertSkipped("8 (495) 000-00-00 секретарь", "letters")
        self.assertSkipped("тел. 8 (495) 000-00-00", "letters")

    def test_several_numbers_in_one_field(self):
        self.assertSkipped("8 (495) 000-00-00, 8 (495) 123-45-67", "multi")
        self.assertSkipped("8 (495) 000-00-00; 8 (495) 123-45-67", "multi")
        self.assertSkipped("8 (495) 000-00-00 / 123-45-67", "multi")
        self.assertSkipped("+7 495 000-00-00 +7 495 123-45-67", "multi")

    def test_unknown_code(self):
        """Российский номер верен, но его кода нет в справочнике: статус
        unknown_code, значение — цифры без оформления. Код добавили — номер
        форматируется."""
        self._drop_codes("939", "9390", "93900")
        self.assertEqual(
            self.Area.format_ru("+7 939 000-00-00"),
            ("unknown_code", "+79390000000", "explicit_plus"))
        self.assertEqual(
            self.Area.format_ru("8 939 000-00-00"),
            ("unknown_code", "+79390000000", "ru_default"))
        self._ensure_code("939", kind="mobile")
        self.assertFormatted("+7 939 000-00-00", "+7 (939) 000-00-00")

    def test_without_phonenumbers_everything_is_invalid(self):
        with patch.object(phone_area_code, "phonenumbers", None):
            self.assertSkipped("8 (495) 000-00-00", "invalid")
            self.assertIsNone(self.Area._region_hint("RU"))

    # --- другие страны ------------------------------------------------
    def test_foreign_number_gets_library_format(self):
        """Номер другой страны не пропускается: он получает международный
        формат библиотеки phonenumbers (статус ok)."""
        self.assertFormatted("+375 17 000-00-00", "+375 17 000-00-00", "explicit_plus")
        self.assertFormatted("+375 (17) 0000000", "+375 17 000-00-00", "explicit_plus")
        self.assertFormatted("+49 (30) 12-34-56", "+49 30 123456", "explicit_plus")

    def test_kazakhstan_shares_plus_seven_but_not_the_format(self):
        """Казахстан делит с Россией код страны +7. Его номера идут в формате
        библиотеки, без скобок, хотя код «701» есть в справочнике."""
        number = phonenumbers.parse("+7 701 000 00 00", None)
        self.assertEqual(phonenumbers.region_code_for_number(number), "KZ")
        expected = phonenumbers.format_number(
            number, phonenumbers.PhoneNumberFormat.INTERNATIONAL)
        self.assertNotIn("(", expected)
        self.assertFormatted("+7 701 000 00 00", expected, "explicit_plus")
        self.assertFormatted("8 701 000 00 00", expected, "ru_default")

    def test_number_without_country_code_uses_card_country(self):
        """Номер без кода страны: сначала страна карточки, потом Россия."""
        self.assertFormatted(
            "8 017 000-00-00", "+375 17 000-00-00", "card_country", region="BY")
        self.assertFormatted(
            "8 017 000-00-00", "+375 17 000-00-00", "card_country", region="by")
        # без страны карточки тот же номер разбирается как российский — и не проходит
        self.assertSkipped("8 017 000-00-00", "invalid")
        self.assertSkipped("8 017 000-00-00", "invalid", region="RU")

    def test_russian_number_on_foreign_card(self):
        """Российский номер на зарубежной карточке: в стране карточки он
        неверен, срабатывает ступень «Россия по умолчанию»."""
        self.assertFormatted(
            "8 (495) 000-00-00", "+7 (495) 000-00-00", "ru_default", region="BY")
        self.assertFormatted(
            "+7 495 000-00-00", "+7 (495) 000-00-00", "explicit_plus", region="BY")

    def test_unknown_region_is_ignored(self):
        self.assertFormatted(
            "8 (495) 000-00-00", "+7 (495) 000-00-00", "ru_default", region="XX")
        self.assertFormatted(
            "8 (495) 000-00-00", "+7 (495) 000-00-00", "ru_default", region=False)
        self.assertIsNone(self.Area._region_hint("XX"))
        self.assertIsNone(self.Area._region_hint(None))
        self.assertEqual(self.Area._region_hint(" by "), "BY")
