# -*- coding: utf-8 -*-
# Copyright 2026 Sergey Pozdnyak (Альфа π)
# License LGPL-3.
"""Справочник телефонных кодов РФ + движок форматирования +7 (код) …"""
import re

from odoo import api, fields, models, tools

try:
    import phonenumbers
except ImportError:  # pragma: no cover
    phonenumbers = None

# Несколько РАЗНЫХ номеров в одном поле (запятая/точка-с-запятой/слэш/два +).
_RE_MULTI = re.compile(r"[,;]|/|\+.*\+", re.S)
# Добавочный в конце строки: «доб. 477», «вн. 282», «(доб.0477)», «ext 12».
_RE_EXT = re.compile(
    r"[\(\s]*(?:доб(?:авочн\w*)?|вн|доп|ext|x)\.?\s*[№#:]?\s*(\d{1,6})\)?\s*$",
    re.IGNORECASE)
_RE_LETTER = re.compile(r"[A-Za-zА-Яа-яЁё]")


class PhoneAreaCode(models.Model):
    _name = "phone.area.code"
    _description = "Телефонный код города/региона (РФ)"
    _order = "code"
    _rec_name = "code"

    code = fields.Char(string="Код", required=True, index=True)
    code_len = fields.Integer(string="Длина кода", compute="_compute_lens", store=True)
    subscriber_len = fields.Integer(string="Длина номера", compute="_compute_lens", store=True)
    kind = fields.Selection(
        [("geographic", "Городской"), ("mobile", "Мобильный"), ("service", "Служебный")],
        string="Тип", default="geographic")
    # Страна кода — встроенный справочник res.country. Default = Россия.
    # Справочник нужен честный по стране (модуль ставится в разные базы) и под
    # расширение нормализатора на новые государства. На форматтер НЕ влияет —
    # маршрутизация RU/прочее идёт по libphonenumber.region_code_for_number.
    country_id = fields.Many2one(
        "res.country", string="Страна", index=True,
        default=lambda self: self.env.ref("base.ru", raise_if_not_found=False))
    # Связь с нативным регионом (имя — из базы, где стоит модуль). В сами
    # res.country.state / res.city НИЧЕГО не пишем (overlay со связями).
    region_id = fields.Many2one(
        "res.country.state", string="Регион",
        domain="[('country_id.code', '=', 'RU')]", index=True)
    region = fields.Char(string="Регион (текст)")
    city = fields.Char(string="Город (справочно)")
    active = fields.Boolean(default=True)

    _sql_constraints = [("code_uniq", "unique(code)", "Такой код уже есть в справочнике.")]

    @api.depends("code")
    def _compute_lens(self):
        for r in self:
            n = len(r.code or "")
            r.code_len = n
            r.subscriber_len = (10 - n) if n else 0

    # ------------------------------------------------------------------
    # Кэш множеств кодов по длине (инвалидируется при правке справочника)
    # ------------------------------------------------------------------
    @tools.ormcache()
    def _code_sets(self):
        buckets = {3: set(), 4: set(), 5: set()}
        mobile = set()
        for rec in self.sudo().search_read([("active", "=", True)], ["code", "kind"]):
            c = rec["code"]
            if len(c) in buckets:
                buckets[len(c)].add(c)
            if rec["kind"] == "mobile":
                mobile.add(c)
        return (frozenset(buckets[5]), frozenset(buckets[4]),
                frozenset(buckets[3]), frozenset(mobile))

    def _invalidate_code_sets(self):
        # Инвалидация ormcache. clear_cache на самой ormcache-обёртке существует
        # во всех версиях; в Odoo 16 у Registry нет clear_cache().
        # NB: чистит локальный воркер; на мультиворкере правки справочника
        # подхватятся после перезагрузки воркеров (для редкого справочника ок).
        type(self)._code_sets.clear_cache(self)

    @api.model_create_multi
    def create(self, vals_list):
        recs = super().create(vals_list)
        self._invalidate_code_sets()
        return recs

    def write(self, vals):
        res = super().write(vals)
        self._invalidate_code_sets()
        return res

    def unlink(self):
        res = super().unlink()
        self._invalidate_code_sets()
        return res

    # ------------------------------------------------------------------
    # Движок форматирования
    # ------------------------------------------------------------------
    @staticmethod
    def _group_sub(sub):
        n = len(sub)
        if n == 7:
            return f"{sub[:3]}-{sub[3:5]}-{sub[5:]}"
        if n == 6:
            return f"{sub[:2]}-{sub[2:4]}-{sub[4:]}"
        if n == 5:
            return f"{sub[0]}-{sub[1:3]}-{sub[3:]}"
        return sub

    def _format_national(self, nat10):
        """10 цифр нац. номера -> формат или None, если код не опознан.

        Единый вид для всех типов (городские, мобильные, служебные):
        +7 (код) номер — код в скобках, реальная длина кода 3/4/5.
        """
        if len(nat10) != 10:
            return None
        s5, s4, s3, _mobile = self._code_sets()
        if nat10[:5] in s5:
            length = 5
        elif nat10[:4] in s4:
            length = 4
        elif nat10[:3] in s3:
            length = 3
        else:
            return None
        code = nat10[:length]
        sub = self._group_sub(nat10[length:])
        return f"+7 ({code}) {sub}"

    @staticmethod
    def _region_hint(region):
        """Код страны карточки -> регион libphonenumber или None (если чужой)."""
        if not region or phonenumbers is None:
            return None
        code = str(region).strip().upper()
        return code if code in phonenumbers.SUPPORTED_REGIONS else None

    def _parse_number(self, s, region=None):
        """Разобрать номер цепочкой попыток -> (номер, правило) или (None, False).

        Порядок (он же — шкала доверия для ревью прогона):
          1) explicit_plus — код страны есть в самом номере, подсказка не нужна;
          2) card_country — разбор в стране карточки (лечит зарубежный номер
             без кода страны: «8 017 000-00-00» на белорусской карточке);
          3) ru_default  — Россия по умолчанию, прежнее поведение модуля.
        Попытка принимается, только если номер ВАЛИДЕН.

        Ступени «угадать страну по цифрам без плюса» здесь НЕТ и быть не должно
        (была в 16.0.6.0.0, снята в 16.0.6.1.0 по итогам сухого прогона). На
        живых данных догадка неотличимо мешает верное с ложным: номер с кодом
        другой страны без плюса опознаётся верно, но российский городской номер
        с лишней цифрой или со вторым номером в скобках так же уверенно
        «опознаётся» как номер чужой страны. Цена ошибки высокая: форматтер
        зовётся и из формы, то есть номер уехал бы в чужую страну при обычном
        сохранении карточки.
        Карточки без страны остаются нетронутыми — это осознанный хвост.
        """
        attempts = []
        if s.startswith("+"):
            attempts.append((s, None, "explicit_plus"))
        hint = self._region_hint(region)
        if hint and hint != "RU":
            attempts.append((s, hint, "card_country"))
        attempts.append((s, "RU", "ru_default"))
        for text, reg, rule in attempts:
            try:
                p = phonenumbers.parse(text, reg)
            except phonenumbers.NumberParseException:
                continue
            if phonenumbers.is_valid_number(p):
                return p, rule
        return None, False

    def format_ru(self, raw, region=None):
        """Произвольная строка -> (status, value, rule).

        status: ok | invalid | unknown_code | multi | letters | empty
        region: код страны КАРТОЧКИ (res.country.code) — в каком регионе
        разбирать номер без кода страны. Не задан -> Россия, как раньше.
        rule: какая ступень разбора сработала (см. _parse_number) или False.
        Маршрутизация формата по стране самого номера:
          * RU -> наш формат +7 (код) … по таблице кодов (реальная длина кода);
          * остальные страны (вкл. KZ в общей зоне +7, UZ, GE, BY и весь хвост)
            -> родной INTERNATIONAL libphonenumber (он для них корректен).
        Для ok value — отформатированный номер (с «доб. N», если был добавочный).
        """
        s = (raw or "").strip()
        if not s:
            return "empty", "", False
        if _RE_MULTI.search(s):
            return "multi", raw, False
        ext = ""
        m = _RE_EXT.search(s)
        if m:
            ext = m.group(1)
            s = s[:m.start()].strip().rstrip("(").strip()
        if _RE_LETTER.search(s):
            return "letters", raw, False
        if phonenumbers is None:
            return "invalid", raw, False
        p, rule = self._parse_number(s, region)
        if p is None:
            return "invalid", raw, False
        if phonenumbers.region_code_for_number(p) == "RU":
            nat = str(p.national_number)
            if len(nat) != 10:
                return "invalid", raw, False
            base = self._format_national(nat)
            if base is None:
                return "unknown_code", "+7" + nat, rule
            return "ok", (f"{base} доб. {ext}" if ext else base), rule
        # Не-Россия (вкл. KZ в зоне +7) — родной формат libphonenumber.
        intl = phonenumbers.format_number(
            p, phonenumbers.PhoneNumberFormat.INTERNATIONAL)
        return "ok", (f"{intl} доб. {ext}" if ext else intl), rule
