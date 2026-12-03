# -*- coding: utf-8 -*-
import logging

from odoo import api, SUPERUSER_ID

from . import models

_logger = logging.getLogger(__name__)


def fix_service_purchase_method(env):
    """Вылечить карточки-услуги, у которых контроль счетов «по полученному».

    У услуги qty_received сам не заполняется, поэтому такое значение наглухо
    закрывает создание поступления с заказа. Идемпотентно по построению:
    повторный запуск ничего не найдёт. Складские товары домен не захватывает —
    для них 'receive' штатен."""
    stuck = env["product.template"].with_context(active_test=False).search([
        ("type", "=", "service"),
        ("purchase_method", "=", "receive"),
    ])
    if not stuck:
        _logger.info("alphapi_purchase_account: услуг с контролем 'receive' не найдено")
        return
    stuck.write({"purchase_method": "purchase"})
    _logger.info(
        "alphapi_purchase_account: контроль счетов 'receive' -> 'purchase' "
        "у %s карточек-услуг, ids=%s", len(stuck), stuck.ids,
    )


def post_init_hook(cr, registry):
    """Свежая установка аддона на базу, где карточки уже заведены."""
    fix_service_purchase_method(api.Environment(cr, SUPERUSER_ID, {}))
