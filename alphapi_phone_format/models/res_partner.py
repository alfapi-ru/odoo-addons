# -*- coding: utf-8 -*-
# Copyright 2026 Sergey Pozdnyak (Альфа π)
# License LGPL-3.
import logging

from odoo import models

_logger = logging.getLogger(__name__)


class ResPartner(models.Model):
    _inherit = "res.partner"

    def _phone_region(self, country=None):
        """Код страны для разбора номера: явный аргумент -> страна карточки ->
        страна компании. На мульти-рекордсете self.country_id падает, поэтому
        карточку спрашиваем только когда запись одна."""
        rec_country = country
        if not rec_country and len(self) == 1:
            rec_country = self.country_id
        if not rec_country:
            rec_country = self.env.company.country_id
        return rec_country.code if rec_country else None

    def _phone_format(self, number, country=None, company=None, force_format="E164"):
        """Российский формат +7 (код) … для человекочитаемого пути (форма).

        Только force_format='INTERNATIONAL' (так зовёт _onchange_phone_validation).
        E164-вызовы (в т.ч. расчёт phone_sanitized для дедупа) уходят в super().
        Номер без кода страны разбираем в стране КАРТОЧКИ — иначе зарубежный
        номер невалиден «как российский» и остаётся корявым.
        Любая ошибка форматтера НЕ должна блокировать сохранение контакта —
        мягкий fallback на штатное форматирование.
        """
        if force_format == "INTERNATIONAL" and number:
            try:
                status, value, _rule = self.env["phone.area.code"].format_ru(
                    number, region=self._phone_region(country))
                if status == "ok":
                    return value
            except Exception:  # noqa: BLE001 — formatting must never break the form
                _logger.exception("alphapi_phone_format: format_ru failed for %r", number)
        return super()._phone_format(
            number, country=country, company=company, force_format=force_format)

    def action_normalize_phones(self):
        """Серверное действие со списка контактов: открыть мастер с выбранными
        (мастер предзаполнит partner_ids из active_ids через default_get)."""
        return {
            "type": "ir.actions.act_window",
            "name": "Нормализация телефонов",
            "res_model": "phone.normalize.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"active_model": "res.partner", "active_ids": self.ids},
        }
