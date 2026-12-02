# -*- coding: utf-8 -*-
from odoo import fields, models


class ResBank(models.Model):
    """В штатной res.bank есть БИК, но нет корреспондентского счёта,
    а в российском бланке счёта он обязателен."""

    _inherit = 'res.bank'

    corr_account = fields.Char(
        string='Корр. счёт',
        size=20,
        help='Корреспондентский счёт банка в РКЦ Банка России. '
             'Печатается в шапке счёта на оплату.',
    )
