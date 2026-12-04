# -*- coding: utf-8 -*-
"""Пометка существующих заказов при установке.

Все уже подтверждённые заказы (sale/done) имеют осознанную дату — закрепляем её сразу.
Иначе первый же сброс в черновик после установки ещё раз перештамповал бы дату:
признак поднимается только при подтверждении, а эти заказы подтверждены давно.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def post_init_pin_confirmed_orders(cr, registry):
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute(
        """
        UPDATE sale_order
           SET date_order_pinned = TRUE
         WHERE state IN ('sale', 'done')
           AND COALESCE(date_order_pinned, FALSE) = FALSE
        """
    )
    _logger.info(
        "alphapi_sale_order_date: дата закреплена у %s подтверждённых заказов", cr.rowcount
    )
    env["sale.order"].invalidate_model(["date_order_pinned"])
