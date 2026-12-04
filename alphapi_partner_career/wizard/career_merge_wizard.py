# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak) <tech@alfapi.ru>
# License LGPL-3.
from odoo import fields, models
from odoo.exceptions import UserError


class CareerMergeWizard(models.TransientModel):
    """Мастер «Связать карточки как карьеру (смена работы)».

    Берёт набор уже существующих карточек одного человека (2..N, можно архивные)
    и сшивает их в одну карьерную цепочку: актуальную оставляет активной, прочие
    архивирует. Сама логика — res.partner._career_link_existing (единый источник).
    """
    _name = "alphapi.career.merge.wizard"
    _description = "Связать карточки как карьеру одного человека"

    partner_ids = fields.Many2many(
        "res.partner",
        string="Карточки одного человека",
        context={"active_test": False},
        help="Все карточки этого физического человека по разным местам работы. "
             "Можно добавлять и архивные.",
    )
    current_partner_id = fields.Many2one(
        "res.partner",
        string="Актуальная карточка",
        context={"active_test": False},
        help="Карточка текущего места работы — останется активной, прочие архивируются.",
    )
    transition_date = fields.Date(
        string="Дата перехода",
        default=fields.Date.context_today,
        help="Конец работы на прежнем месте и начало на актуальном "
             "(ставится только в пустые поля дат).",
    )

    def action_confirm(self):
        self.ensure_one()
        if not self.current_partner_id:
            raise UserError("Укажи актуальную карточку (текущее место работы).")
        if self.current_partner_id not in self.partner_ids:
            raise UserError("Актуальная карточка должна быть среди связываемых карточек.")
        root = self.partner_ids._career_link_existing(
            self.current_partner_id, transition_date=self.transition_date)
        return {
            "type": "ir.actions.act_window",
            "name": "Карьера",
            "res_model": "res.partner",
            "view_mode": "tree,form",
            "domain": [("career_root_id", "=", root.id)],
            "context": {"active_test": False},
        }
