# -*- coding: utf-8 -*-
# Copyright 2026 Sergey Pozdnyak (Альфа π)
# License LGPL-3.
import json

from odoo import api, fields, models
from odoo.exceptions import UserError


class PhoneNormalizeWizard(models.TransientModel):
    _name = "phone.normalize.wizard"
    _description = "Мастер нормализации телефонов"

    scope = fields.Selection(
        [("selected", "Выделенные контакты"), ("all", "Вся база контактов")],
        string="Охват", default="selected", required=True)
    partner_ids = fields.Many2many(
        "res.partner", string="Контакты",
        help="Контакты для нормализации (для охвата «Выделенные контакты»).")
    include_archived = fields.Boolean(string="Включая архивные", default=True)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        ctx_ids = self.env.context.get("active_ids")
        if ctx_ids and self.env.context.get("active_model") == "res.partner":
            res["scope"] = "selected"
            res["partner_ids"] = [(6, 0, ctx_ids)]
        return res

    def action_run(self):
        """Создать операцию и выполнить ПРОВЕРКУ (расчёт без записи в базу).
        Запись выполняется отдельно — кнопкой «Применить отмеченные» на
        форме результата."""
        self.ensure_one()
        partner_domain = False
        if self.scope == "selected":
            if not self.partner_ids:
                raise UserError(
                    "Выберите контакты в поле «Контакты» или смените охват "
                    "на «Вся база контактов».")
            partner_domain = json.dumps(self.partner_ids.ids)
        run = self.env["phone.format.run"].create({
            "scope": self.scope,
            "include_archived": self.include_archived,
            "batch_size": 500,
            "partner_domain": partner_domain,
            "name": f"Нормализация {fields.Datetime.now().strftime('%Y-%m-%d %H:%M')}",
        })
        if self.scope == "selected":
            run.action_compute_sync()          # считаем сразу, форма откроется заполненной
        else:
            # большой объём — фоновый расчёт; date_start ставим здесь (для «Вся база»)
            run.write({"state": "computing", "date_start": fields.Datetime.now()})
            run._trigger_cron()
        return {
            "type": "ir.actions.act_window",
            "res_model": "phone.format.run",
            "res_id": run.id,
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "current",
        }
