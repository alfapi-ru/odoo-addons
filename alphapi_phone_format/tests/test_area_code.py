# -*- coding: utf-8 -*-
# Copyright 2026 Sergey Pozdnyak (Альфа π)
# License LGPL-3.
"""Справочник кодов: загрузка из JSON, длины, самый длинный подходящий код."""
import os

from psycopg2 import IntegrityError

from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.alphapi_phone_format import post_init_hook

from .common import MODULE_DIR, PhoneFormatCase, load_json


@tagged("post_install", "-at_install")
class TestAreaCodeDirectory(PhoneFormatCase):

    def _all_codes(self):
        return self.Area.with_context(active_test=False).search([])

    # --- файлы данных -------------------------------------------------
    def test_json_files_are_consistent(self):
        """codes_ru.json: уникальные коды в 3–5 цифр трёх типов;
        area_code_links.json (если файл есть) описывает ровно те же коды."""
        codes = load_json("codes_ru.json")
        values = [rec["code"] for rec in codes]
        self.assertTrue(values)
        self.assertEqual(len(values), len(set(values)))
        for rec in codes:
            self.assertRegex(rec["code"], r"^\d{3,5}$")
            self.assertIn(rec["kind"], ("geographic", "mobile", "service"))
        self.assertEqual({len(v) for v in values}, {3, 4, 5})
        # area_code_links.json модуль не загружает и в открытую копию не
        # входит: без файла проверка пропускается, с файлом — выполняется.
        if os.path.exists(os.path.join(MODULE_DIR, "data", "area_code_links.json")):
            links = load_json("area_code_links.json")
            self.assertEqual(set(links), set(values))
            for link in links.values():
                self.assertEqual(set(link), {"region_name", "city"})

    def test_directory_is_seeded_on_install(self):
        """После установки в справочнике есть каждый код из codes_ru.json."""
        in_json = {rec["code"] for rec in load_json("codes_ru.json")}
        in_db = set(self._all_codes().mapped("code"))
        self.assertFalse(in_json - in_db)

    def test_seeding_is_idempotent(self):
        """Повторный вызов загрузчика ничего не добавляет и не падает на
        уникальности кода."""
        before = len(self._all_codes())
        post_init_hook(self.env.cr, self.registry)
        self.assertEqual(len(self._all_codes()), before)

    def test_seeding_restores_missing_codes(self):
        """Загрузчик добавляет только недостающие коды: тип берёт из JSON,
        страну — по умолчанию (Россия)."""
        self.Area.search([("code", "in", ("34350", "912", "800"))]).unlink()
        before = len(self._all_codes())
        post_init_hook(self.env.cr, self.registry)
        self.assertEqual(len(self._all_codes()), before + 3)
        restored = {rec.code: rec for rec in self.Area.search(
            [("code", "in", ("34350", "912", "800"))])}
        self.assertEqual(restored["34350"].kind, "geographic")
        self.assertEqual(restored["912"].kind, "mobile")
        self.assertEqual(restored["800"].kind, "service")
        self.assertEqual(restored["34350"].country_id, self.ru)
        self.assertTrue(restored["34350"].active)

    def test_seeding_skips_archived_codes(self):
        """Архивный код считается существующим: загрузчик не создаёт дубль."""
        self._drop_codes("34350")
        before = len(self._all_codes())
        post_init_hook(self.env.cr, self.registry)
        self.assertEqual(len(self._all_codes()), before)

    # --- поля ---------------------------------------------------------
    def test_lengths_are_computed_from_code(self):
        """Длина кода и длина абонентского номера: вместе всегда 10 цифр."""
        for code, code_len, sub_len in (("343", 3, 7), ("3435", 4, 6), ("34350", 5, 5)):
            rec = self.Area.search([("code", "=", code)])
            self.assertEqual(len(rec), 1, code)
            self.assertEqual((rec.code_len, rec.subscriber_len), (code_len, sub_len), code)
        rec = self.Area.create({"code": "00000"})
        self.assertEqual((rec.code_len, rec.subscriber_len), (5, 5))
        rec.code = "000"
        self.assertEqual((rec.code_len, rec.subscriber_len), (3, 7))

    def test_new_code_defaults(self):
        rec = self.Area.create({"code": "00000"})
        self.assertEqual(rec.kind, "geographic")
        self.assertEqual(rec.country_id, self.ru)
        self.assertTrue(rec.active)
        self.assertEqual(rec.display_name, "00000")

    def test_code_is_unique(self):
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.cr.savepoint():
            self.Area.create({"code": "495"})

    # --- поиск кода ---------------------------------------------------
    def test_code_sets_are_split_by_length(self):
        """Кэш справочника: три множества по длине кода и множество мобильных."""
        s5, s4, s3, mobile = self.Area._code_sets()
        self.assertIn("34350", s5)
        self.assertIn("3435", s4)
        self.assertIn("343", s3)
        self.assertIn("912", s3)
        self.assertIn("912", mobile)
        self.assertNotIn("495", mobile)
        self.assertTrue(all(len(code) == 5 for code in s5))
        self.assertTrue(all(len(code) == 4 for code in s4))
        self.assertTrue(all(len(code) == 3 for code in s3))

    def test_codes_of_other_lengths_are_ignored(self):
        """Код короче трёх или длиннее пяти цифр в разбор не попадает."""
        self.Area.create([{"code": "00"}, {"code": "000000"}])
        s5, s4, s3, _mobile = self.Area._code_sets()
        for bucket in (s5, s4, s3):
            self.assertFalse({"00", "000000"} & bucket)
        self.assertIsNone(self.Area._format_national("000000" + "1234"))

    def test_longest_match_wins(self):
        """Три номера с одним началом «343» получают коды разной длины: код
        берётся из справочника — самый длинный из подходящих."""
        fmt = self.Area._format_national
        self.assertEqual(fmt("34350" + "12345"), "+7 (34350) 1-23-45")
        self.assertEqual(fmt("3435" + "123456"), "+7 (3435) 12-34-56")
        self.assertEqual(fmt("343" + "1234567"), "+7 (343) 123-45-67")

    def test_code_comes_from_directory_not_from_digits(self):
        """Одни и те же десять цифр делятся по-разному в зависимости от того,
        какие коды действуют в справочнике (и кэш следует за правками)."""
        fmt = self.Area._format_national
        national = "34350" + "12345"
        self.assertEqual(fmt(national), "+7 (34350) 1-23-45")
        self._drop_codes("34350")
        self.assertEqual(fmt(national), "+7 (3435) 01-23-45")
        self._drop_codes("3435")
        self.assertEqual(fmt(national), "+7 (343) 501-23-45")
        self._drop_codes("343")
        self.assertIsNone(fmt(national))
        self.Area.with_context(active_test=False).search(
            [("code", "=", "3435")]).active = True
        self.assertEqual(fmt(national), "+7 (3435) 01-23-45")

    def test_cache_follows_create_and_unlink(self):
        fmt = self.Area._format_national
        national = "00000" + "12345"
        self.assertIsNone(fmt(national))
        rec = self.Area.create({"code": "00000"})
        self.assertEqual(fmt(national), "+7 (00000) 1-23-45")
        rec.unlink()
        self.assertIsNone(fmt(national))

    def test_national_number_must_have_ten_digits(self):
        fmt = self.Area._format_national
        self.assertIsNone(fmt("495" + "000000"))
        self.assertIsNone(fmt("495" + "00000000"))
        self.assertIsNone(fmt(""))

    def test_subscriber_grouping(self):
        group = self.Area._group_sub
        self.assertEqual(group("1234567"), "123-45-67")
        self.assertEqual(group("123456"), "12-34-56")
        self.assertEqual(group("12345"), "1-23-45")
        self.assertEqual(group("1234"), "1234")
