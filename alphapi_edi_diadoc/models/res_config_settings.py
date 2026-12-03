# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
from odoo import api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    # Контакт компании — для домена выбора подписанта (только «свои» люди).
    edi_company_partner_id = fields.Many2one(
        related="company_id.partner_id", string="Контакт компании", readonly=True)

    # --- Главный тумблер фичи (глобально) ---
    edi_diadoc_enabled = fields.Boolean(
        string="Включить ЭДО Контур.Диадок",
        config_parameter="alphapi_edi_diadoc.enabled",
        help="Пока выключено — кнопка генерации УПД на счёте скрыта.",
    )

    # --- Реквизиты/подписант продавца (per-company, через res.company) ---
    edi_sender_edo_id = fields.Char(
        related="company_id.x_edi_sender_edo_id", readonly=False,
        string="Идентификатор ящика ЭДО (Диадок)",
    )
    edi_signer_partner_id = fields.Many2one(
        related="company_id.x_edi_signer_partner_id", readonly=False,
        string="Подписант ЭДО",
    )
    edi_signer_position = fields.Char(
        related="company_id.x_edi_signer_position", readonly=False,
        string="Должность подписанта",
    )
    edi_signer_auth_mode = fields.Selection(
        related="company_id.x_edi_signer_auth_mode", readonly=False,
        string="Способ подтверждения полномочий",
    )

    @api.onchange("edi_signer_partner_id")
    def _onchange_edi_signer_partner_id(self):
        """Должность подтягиваем из карточки выбранного контакта (поле «Должность»).
        Пользователь может переопределить вручную после выбора."""
        if self.edi_signer_partner_id and self.edi_signer_partner_id.function:
            self.edi_signer_position = self.edi_signer_partner_id.function

    # --- Глобальные значения по умолчанию для генерации ---
    edi_default_oper_content = fields.Char(
        string="Содержание операции (по умолчанию)",
        config_parameter="alphapi_edi_diadoc.oper_content",
        default="Услуги оказаны в полном объеме",
        help="Атрибут СодОпер блока передачи (СвПродПер).",
    )
    edi_default_oper_type = fields.Char(
        string="Вид операции (по умолчанию)",
        config_parameter="alphapi_edi_diadoc.oper_type",
        default="Продажа",
        help="Атрибут ВидОпер блока передачи (СвПродПер).",
    )

    # --- Импорт входящих УПД: счёт для строк без правила разнесения ---
    edi_import_fallback_account_id = fields.Many2one(
        related="company_id.x_edi_import_fallback_account_id", readonly=False,
        string="Счёт для нераспознанных строк входящих УПД",
    )
