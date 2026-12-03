# -*- coding: utf-8 -*-
from odoo import api, fields, models


class PurchaseOrderLine(models.Model):
    _inherit = "purchase.order.line"

    account_id = fields.Many2one(
        comodel_name="account.account",
        string="Счёт",
        compute="_compute_account_id",
        store=True,
        readonly=False,
        check_company=True,
        domain="[('deprecated', '=', False),"
               " ('account_type', 'not in', ('asset_receivable', 'liability_payable'))]",
        help="Счёт учёта затрат, который встанет на строке поступления по этой строке заказа.\n"
             "Подставляется по продукту (явный счёт продукта, иначе счёт его категории) — "
             "тот же счёт подставило бы само поступление. Можно исправить руками.\n"
             "Внимание: при смене продукта в строке счёт пересчитывается заново, "
             "и ручной выбор сбрасывается.",
    )

    @api.depends("product_id", "company_id", "order_id.fiscal_position_id")
    def _compute_account_id(self):
        """Тот же расчёт, что и у строки поступления (account.move.line._compute_account_id):
        счёт продукта, иначе счёт категории, с учётом фискальной позиции и компании строки."""
        for line in self:
            if not line.product_id:
                line.account_id = False
                continue
            accounts = line.with_company(line.company_id).product_id.product_tmpl_id.get_product_accounts(
                fiscal_pos=line.order_id.fiscal_position_id
            )
            line.account_id = accounts.get("expense") or False

    def _prepare_account_move_line(self, move=False):
        """Проброс счёта со строки заказа в строку поступления.

        Накрывает оба пути создания: кнопку «Создать счёт» на заказе
        (purchase.order.action_create_invoice) и автозаполнение заказа со стороны
        поступления (account.move._onchange_purchase_auto_complete)."""
        res = super()._prepare_account_move_line(move=move)
        if self.account_id:
            res["account_id"] = self.account_id.id
        return res
