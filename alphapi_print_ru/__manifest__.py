# -*- coding: utf-8 -*-
{
    'name': 'Russian Print Forms: Payment Invoice and Service Act',
    'summary': 'Russian-style payment invoice and service acceptance act, next to the standard Odoo reports',
    'description': """
Russian-style documents for sales and invoicing, added next to the standard reports:

- Payment invoice («Счёт на оплату») from a sales order: recipient bank details box,
  tax ID, order lines, amount in words, payment purpose, signature.
- Service acceptance act («Акт сдачи-приёмки оказанных услуг») from a posted customer
  invoice: both parties with details, basis, service lines, amount in words, signatures.

Built for a self-employed contractor (professional income tax, no VAT): both documents
state that VAT is not applicable, and the standard invoice title becomes «Акт №».

Adds:

- res.bank.corr_account: correspondent account of the bank;
- res.company.signature_image: signature facsimile;
- res.company.print_logo / print_tagline: raster logo and tagline for the header
  (the PDF engine does not print SVG logos reliably);
- sale.order.partner_bank_id: which bank account to print;
- sale.order.invoice_issue_date: invoice date that does not change on reposting.

The amount in words uses num2words with Russian plural forms.
""",
    'version': '18.0.1.15.1',
    'category': 'Sales/Sales',
    'author': 'Альфа π (Sergey Pozdnyak)',
    'maintainer': 'tech@alfapi.ru',
    'website': 'https://alfapi.ru',
    'license': 'LGPL-3',
    'depends': ['sale', 'account'],
    'data': [
        'views/res_bank_views.xml',
        'views/res_company_views.xml',
        'views/sale_order_views.xml',
        'report/paperformat.xml',
        'report/report_layout_ru.xml',
        'report/report_saleorder_ru.xml',
        'report/report_act_ru.xml',
        'report/report_actions.xml',
        'report/report_invoice_title.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
}
