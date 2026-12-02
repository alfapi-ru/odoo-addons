# -*- coding: utf-8 -*-
"""Данные для бланка «Акт сдачи-приёмки оказанных услуг» по счёту покупателю."""
from odoo import api, models
from odoo.exceptions import UserError

from .ru_format import (
    amount_in_words, fmt_amount, fmt_date, fmt_qty, image_src, partner_signer,
    party_line, short_name, uom_short,
)


def _act_line_name(line):
    """Текст строки акта. Odoo 18, создавая счёт из заказа, приклеивает перед
    текстом строки название продукта («Консультационные услуги. …»),
    а в заказе и в счёте на оплату его нет. Если строку акта руками не меняли
    (её текст кончается текстом строки заказа) — печатаем текст заказа,
    иначе ручную правку как есть."""
    name = (line.name or '').replace('\n', ' ').strip()
    sale_name = (line.sale_line_ids[:1].name or '').replace('\n', ' ').strip()
    if sale_name and name.endswith(sale_name):
        name = sale_name
    return name or line.product_id.display_name or ''


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _ru_act_data(self):
        """Готовые строки для акта — вызывается один раз из шаблона."""
        self.ensure_one()
        supplier = self.company_id.partner_id
        # Реквизиты (ИНН, адрес) лежат на юрлице, а partner_id счёта может быть
        # контактным лицом — поднимаемся до коммерческого партнёра.
        customer = self.partner_id.commercial_partner_id or self.partner_id
        lines = self.invoice_line_ids.filtered(lambda line: line.display_type == 'product')

        rows = [{
            'index': index,
            'name': _act_line_name(line),
            'qty': fmt_qty(line.quantity),
            'uom': uom_short(line.product_uom_id),
            'price': fmt_amount(line.price_unit),
            'subtotal': fmt_amount(line.price_subtotal),
        } for index, line in enumerate(lines, start=1)]

        # Отчёт пускает сюда только проведённый счёт (см. ReportActRu), у него
        # номер и дата есть всегда; запасные значения — на прямой вызов из кода.
        number = self.name if self.name and self.name != '/' else 'б/н'

        # Основание: договор из заказа (поле «Ссылка клиента», как в счёте на
        # оплату) + номер счёта — «Договор № 12/2026 от 01.06.2026, счёт №00008».
        orders = self.line_ids.sale_line_ids.order_id
        basis = list(dict.fromkeys(
            order.client_order_ref.strip() for order in orders
            if (order.client_order_ref or '').strip()))
        origin = (self.invoice_origin or '').strip()
        if origin:
            basis.append(origin[:1].lower() + origin[1:] if basis else origin)

        customer_position, customer_short = partner_signer(customer)
        return {
            'number': number,
            # invoice_date — тип Date, хранится без времени, перевод пояса не нужен.
            'date': fmt_date(self.invoice_date or self.date),
            'supplier': supplier,
            'supplier_line': party_line(supplier),
            'supplier_short': short_name(supplier),
            'signature_src': image_src(self.company_id.signature_image),
            'customer': customer,
            'customer_line': party_line(customer),
            'customer_position': customer_position,
            'customer_short': customer_short,
            'origin': ', '.join(basis),
            'rows': rows,
            'lines_count': len(rows),
            'amount_total': fmt_amount(self.amount_total),
            'amount_untaxed': fmt_amount(self.amount_untaxed),
            'amount_words': amount_in_words(self.amount_total),
            'header': self.company_id._rq_header_data(),
        }


STATE_LABELS = {'draft': 'черновик', 'cancel': 'отменён'}


def _move_label(move):
    """Как назвать документ в сообщении об отказе: у черновика имени нет
    (name = '/'), поэтому — «черновик без номера», у остальных — номер."""
    number = move.name if move.name and move.name != '/' else 'без номера'
    state = STATE_LABELS.get(move.state)
    return '%s (%s)' % (number, state) if state else number


class ReportActRu(models.AbstractModel):
    """Отчёт вешается на account.move целиком, а акт есть только у ПРОВЕДЁННОГО
    счёта покупателю. Отсев здесь, а не в шаблоне: UserError из
    _get_report_values доходит до пользователя чистым сообщением, а не
    обёрнутым QWebException.

    Состояние проверяется отдельно от типа: у отменённого счёта номер
    сохраняется, и без проверки выходил чистый «Акт № 2026/00006» по
    аннулированному документу; у черновика печатались «б/н» и учётная дата,
    и бумага выглядела настоящей."""

    _name = 'report.alphapi_print_ru.report_act_ru'
    _description = 'Акт сдачи-приёмки оказанных услуг (данные отчёта)'

    @api.model
    def _get_report_values(self, docids, data=None):
        moves = self.env['account.move'].browse(docids)
        wrong_type = moves.filtered(lambda move: move.move_type != 'out_invoice')
        if wrong_type:
            raise UserError(
                'Акт сдачи-приёмки печатается только по счёту покупателю. '
                'Не подходит: %s' % ', '.join(_move_label(move) for move in wrong_type)
            )
        not_posted = moves.filtered(lambda move: move.state != 'posted')
        if not_posted:
            raise UserError(
                'Акт сдачи-приёмки печатается только по проведённому счёту. '
                'Не проведён: %s' % ', '.join(_move_label(move) for move in not_posted)
            )
        return {
            'doc_ids': docids,
            'doc_model': 'account.move',
            'docs': moves,
        }
