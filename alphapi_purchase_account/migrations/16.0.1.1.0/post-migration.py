# -*- coding: utf-8 -*-
from odoo import api, SUPERUSER_ID

from odoo.addons.alphapi_purchase_account import fix_service_purchase_method


def migrate(cr, version):
    """Обновление уже установленного аддона: вылечить существующие карточки.

    post_init_hook при upgrade не срабатывает — он только для install, —
    поэтому лечение существующих услуг с контролем «по полученному» живёт
    здесь. Пустой version означает свежую установку: там отработает hook."""
    if not version:
        return
    fix_service_purchase_method(api.Environment(cr, SUPERUSER_ID, {}))
