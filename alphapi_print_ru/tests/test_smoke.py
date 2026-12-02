# -*- coding: utf-8 -*-
"""Smoke: шапка печатных форм и данные акта собираются без ошибок.

Сам PDF (wkhtmltopdf) здесь не рендерится — проверяем детерминированный
каркас: словари для шаблонов и отсев чужих типов документов.
"""
import base64
import io

from PIL import Image

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import UserError
from odoo.tests import tagged

from ..models.ru_format import (
    fio_short, fmt_amount, partner_signer, signer_short, split_tagline, svg_inline,
)

SVG = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" width="172" height="40"><rect width="8" height="8" fill="#f60"/></svg>'
# Штатный логотип этой базы: viewBox есть, width/height нет — без размеров
# инлайн-SVG растягивается на ширину ячейки.
SVG_VIEWBOX_ONLY = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 172 40" stroke-width="2"><rect width="8" height="8"/></svg>'
SVG_FULL = b'<svg xmlns="http://www.w3.org/2000/svg" width="344" height="80" viewBox="0 0 172 40"><rect width="8" height="8"/></svg>'


@tagged('post_install', '-at_install')
class TestPrintRu(AccountTestInvoicingCommon):

    def test_header_tagline_is_the_switch(self):
        company = self.env.company
        company.print_tagline = False
        self.assertFalse(company._rq_header_data()['show'])

        company.print_tagline = ' Первая строка слогана | example.com '
        header = company._rq_header_data()
        self.assertTrue(header['show'])
        self.assertEqual(header['tagline_lines'],
                         ['Первая строка слогана', 'example.com'])

    def test_header_logo_fallback(self):
        company = self.env.company
        company.print_tagline = 'Альфа π'
        company.print_logo = False
        company.logo = base64.b64encode(SVG)
        header = company._rq_header_data()
        self.assertFalse(header['logo_src'])
        self.assertTrue(str(header['logo_svg']).startswith('<svg'))
        self.assertNotIn('<?xml', str(header['logo_svg']))

        # Растровый print_logo имеет приоритет над штатным SVG.
        buf = io.BytesIO()
        Image.new('RGBA', (16, 16), (255, 102, 0, 255)).save(buf, 'PNG')
        company.print_logo = base64.b64encode(buf.getvalue())
        header = company._rq_header_data()
        self.assertTrue(header['logo_src'].startswith('data:image/png;base64,'))
        self.assertFalse(header['logo_svg'])

    def test_act_data(self):
        move = self.init_invoice('out_invoice', partner=self.partner_a,
                                 invoice_date='2026-09-08', products=self.product_a)
        data = move._ru_act_data()
        self.assertEqual(data['lines_count'], 1)
        self.assertEqual(data['date'], '8 сентября 2026 г.')
        self.assertEqual(data['amount_total'], fmt_amount(move.amount_total))
        self.assertTrue(data['amount_words'].endswith(('копейка', 'копейки', 'копеек')))
        self.assertIn('header', data)

    def test_svg_inline_sizes(self):
        # viewBox без width/height -> дописаны размеры шапки по пропорции;
        # stroke-width на корне за width не принимается.
        text = str(svg_inline(SVG_VIEWBOX_ONLY))
        self.assertIn(' width="155" height="36"', text)
        self.assertIn('stroke-width="2"', text)
        self.assertTrue(text.startswith('<svg'))
        self.assertTrue(text.endswith('</svg>'))
        # width/height без viewBox -> дописан viewBox, чтобы CSS масштабировал,
        # а не обрезал.
        text = str(svg_inline(SVG))
        self.assertIn('viewBox="0 0 172 40"', text)
        self.assertEqual(text.count('width="172"'), 1)
        # Всё есть — ничего не трогаем.
        self.assertEqual(str(svg_inline(SVG_FULL)), SVG_FULL.decode())
        # Не SVG -> пусто.
        self.assertEqual(svg_inline(b'<html>no</html>'), '')

    def test_act_refuses_vendor_bill(self):
        bill = self.init_invoice('in_invoice', partner=self.partner_a,
                                 invoice_date='2026-09-08', products=self.product_a,
                                 post=True)
        with self.assertRaisesRegex(UserError, 'только по счёту покупателю'):
            self.env['report.alphapi_print_ru.report_act_ru']._get_report_values(bill.ids)

    def test_act_refuses_not_posted(self):
        report = self.env['report.alphapi_print_ru.report_act_ru']
        draft = self.init_invoice('out_invoice', partner=self.partner_a,
                                  invoice_date='2026-09-08', products=self.product_a)
        self.assertEqual(draft.state, 'draft')
        with self.assertRaisesRegex(UserError, 'без номера \\(черновик\\)'):
            report._get_report_values(draft.ids)

        posted = self.init_invoice('out_invoice', partner=self.partner_a,
                                   invoice_date='2026-09-08', products=self.product_a,
                                   post=True)
        values = report._get_report_values(posted.ids)
        self.assertEqual(values['docs'], posted)

        posted.button_cancel()
        self.assertEqual(posted.state, 'cancel')
        with self.assertRaisesRegex(UserError, 'только по проведённому счёту.*\\(отменён\\)'):
            report._get_report_values(posted.ids)

    def test_helpers(self):
        self.assertEqual(split_tagline(None), [])
        self.assertEqual(split_tagline('a||b|'), ['a', 'b'])
        Partner = self.env['res.partner']
        ip = Partner.new({'name': 'ИП Иванов Иван Иванович', 'is_company': True})
        self.assertEqual(signer_short(ip), 'Иванов И.И.')
        ooo = Partner.new({'name': 'ООО Ромашка', 'is_company': True})
        self.assertEqual(signer_short(ooo), '')
        self.assertEqual(fio_short(' Сидорова  Анна Сергеевна '), 'Сидорова А.С.')
        self.assertEqual(fio_short('Иванов'), 'Иванов')
        # Без полей подписанта — как раньше: у ИП расшифровка из названия.
        self.assertEqual(partner_signer(ip), ('', 'Иванов И.И.'))
        if 'contract_signer_name' in Partner._fields:   # стоит модуль договоров с полями подписанта
            ooo = Partner.new({'name': 'ООО Ромашка', 'is_company': True,
                               'contract_signer_name': 'Сидорова Анна Сергеевна',
                               'contract_signer_position': 'Директор'})
            self.assertEqual(partner_signer(ooo), ('Директор', 'Сидорова А.С.'))
