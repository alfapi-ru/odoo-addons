# -*- coding: utf-8 -*-
"""Настройка названий состояний договора (цветных точек).

Пять состояний с фиксированными цветами: красный — не подписан, жёлтый —
подписан без оригинала, зелёный — действует, синий — не действует, серый —
в работе. Названия хранятся в ir.config_parameter и подставляются в selection
через fields_get модели договора.
"""
from odoo import api, fields, models


class AlphapiContractLegendSettings(models.TransientModel):
    _name = "alphapi.contract.legend.settings"
    _description = "Договоры: названия состояний"

    status_off_track = fields.Char(string="🔴 Красный", required=True)
    status_at_risk = fields.Char(string="🟡 Жёлтый", required=True)
    status_on_track = fields.Char(string="🟢 Зелёный", required=True)
    status_on_hold = fields.Char(string="🔵 Синий", required=True)
    status_to_define = fields.Char(string="⚪ Серый", required=True)

    _KEYS = ("off_track", "at_risk", "on_track", "on_hold", "to_define")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        labels = self.env["alphapi.contract"]._status_labels()
        for key in self._KEYS:
            res["status_%s" % key] = labels[key]
        return res

    def action_save(self):
        self.ensure_one()
        set_param = self.env["ir.config_parameter"].sudo().set_param
        for key in self._KEYS:
            set_param("alphapi_contract.status_%s" % key,
                      self["status_%s" % key] or "")
        return {"type": "ir.actions.act_window_close"}
