# -*- coding: utf-8 -*-
"""Данные для российского бланка «Счёт на оплату».

Форматирование (суммы, сумма прописью, дата словами, склейка реквизитов)
живёт в ru_format.py и общее с актом; здесь только сборка словаря для шаблона.
"""
from odoo import api, fields, models

from .ru_format import (
    amount_in_words, fmt_amount, fmt_date, fmt_qty, image_src, local_date,
    party_line, short_name, uom_short,
)


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    partner_bank_id = fields.Many2one(
        'res.partner.bank',
        string='Счёт для оплаты',
        default=lambda self: self._default_partner_bank_id(),
        domain="[('partner_id', '=', company_partner_id)]",
        help='Банковский счёт, реквизиты которого печатаются в счёте на оплату.',
    )
    invoice_issue_date = fields.Date(
        string='Дата счёта',
        default=lambda self: local_date(self, fields.Datetime.now()),
        help='Дата, которая печатается в бланке счёта. Ставится при создании '
             'заказа и больше не меняется сама: подтверждение и перепроведение '
             'её не трогают. Правится руками, если счёт выставляется задним '
             'числом. Пусто — печатается дата заказа.',
    )
    company_partner_id = fields.Many2one(
        'res.partner',
        string='Контрагент компании',
        related='company_id.partner_id',
        help='Служебное поле: ограничивает выбор счёта своими счетами.',
    )

    @api.model
    def _default_partner_bank_id(self):
        company = self.env.company
        return self.env['res.partner.bank'].search(
            [('partner_id', '=', company.partner_id.id)], order='sequence, id', limit=1,
        )

    def _ru_print_data(self):
        """Готовые строки для бланка — вызывается один раз из шаблона."""
        self.ensure_one()
        supplier = self.company_id.partner_id
        bank_account = self.partner_bank_id
        bank = bank_account.bank_id
        lines = self.order_line.filtered(lambda line: not line.display_type)

        number = ''.join(char for char in (self.name or '') if char.isdigit())
        bank_name = bank.name or ''
        if bank.city:
            bank_name = '%s, г. %s' % (bank_name, bank.city)

        # Отчёт рендерится в контексте английского языка, поэтому единица измерения
        # приходила как «Hours». Имя единицы берём по-русски явно.
        rows = [{
            'index': index,
            'name': (line.name or '').replace('\n', ' ').strip(),
            'qty': fmt_qty(line.product_uom_qty),
            'uom': uom_short(line.product_uom),
            'price': fmt_amount(line.price_unit),
            'subtotal': fmt_amount(line.price_subtotal),
        } for index, line in enumerate(lines, start=1)]

        return {
            'number': number or (self.name or ''),
            # Дата счёта фиксируется при создании и не зависит от перепроведения;
            # у заказов, заведённых до появления поля, падаем на дату заказа.
            'date': fmt_date(self.invoice_issue_date
                             or local_date(self, self.date_order)),
            'supplier': supplier,
            'supplier_line': party_line(supplier),
            'supplier_short': short_name(supplier),
            'signature_src': image_src(self.company_id.signature_image),
            'customer_line': party_line(self.partner_id),
            'bank_name': bank_name,
            'bic': bank.bic or '',
            'corr_account': bank.corr_account or '',
            'acc_number': bank_account.acc_number or '',
            'inn': supplier.vat or '',
            'kpp': '—',
            'rows': rows,
            'lines_count': len(rows),
            'amount_total': fmt_amount(self.amount_total),
            'amount_untaxed': fmt_amount(self.amount_untaxed),
            'amount_words': amount_in_words(self.amount_total),
            'header': self.company_id._rq_header_data(),
        }
