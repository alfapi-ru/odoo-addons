# -*- coding: utf-8 -*-
from odoo import fields, models

from .ru_format import image_raw, image_src, is_svg, split_tagline, svg_inline


class ResCompany(models.Model):
    """Готового места под факсимиле в Odoo Community нет: поле подписи приходит
    с модулем Sign (Enterprise) и предназначено для подписания документов, а не
    для печатной формы. Держим своё."""

    _inherit = 'res.company'

    signature_image = fields.Image(
        string='Факсимиле подписи',
        max_width=1200,
        max_height=600,
        help='PNG с прозрачным фоном, без расшифровки ФИО — она печатается '
             'рядом текстом. Выводится над линией подписи в счёте на оплату.',
    )
    print_logo = fields.Image(
        string='Логотип для печатных форм',
        max_width=1600,
        max_height=400,
        help='Растровый логотип (PNG) для шапки счёта и акта. Основной логотип '
             'компании — SVG, и wkhtmltopdf его не печатает; на сайте он при '
             'этом нужен, поэтому подменять его нельзя. Пусто — в шапку '
             'подставляется основной логотип, SVG при этом встраивается в '
             'разметку напрямую.',
    )
    print_tagline = fields.Char(
        string='Слоган в печатных формах',
        help='Печатается справа от логотипа в шапке счёта и акта. '
             'Перенос строки — символ «|». Пусто — шапка не печатается.',
    )

    def _rq_header_data(self):
        """Шапка печатных форм: строки слогана и логотип.

        Слоган — единственный выключатель шапки: пусто — шапки нет, логотип
        не ищется. Логотип: сначала растровый print_logo (надёжно печатается
        wkhtmltopdf), иначе штатный logo — растр как data-URI, SVG инлайном.
        Логотипа нет — печатается только слоган, бланк не ломается.
        """
        self.ensure_one()
        lines = split_tagline(self.print_tagline)
        data = {'show': bool(lines), 'tagline_lines': lines, 'logo_src': '', 'logo_svg': ''}
        if not lines:
            return data
        if self.print_logo:
            data['logo_src'] = image_src(self.print_logo)
            return data
        if self.logo:
            raw = image_raw(self.logo)
            if is_svg(raw):
                data['logo_svg'] = svg_inline(raw)
            elif raw:
                data['logo_src'] = image_src(self.logo)
        return data
