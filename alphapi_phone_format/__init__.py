# -*- coding: utf-8 -*-
# Copyright 2026 Sergey Pozdnyak (Альфа π)
# License LGPL-3.
import json
import logging
import os

from odoo import api, SUPERUSER_ID

from . import models
from . import wizard

_logger = logging.getLogger(__name__)


def post_init_hook(cr, registry):
    """Засеять справочник кодов из data/codes_ru.json (идемпотентно по code)."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    path = os.path.join(os.path.dirname(__file__), "data", "codes_ru.json")
    with open(path, encoding="utf-8") as f:
        recs = json.load(f)
    Code = env["phone.area.code"]
    existing = set(Code.with_context(active_test=False).search([]).mapped("code"))
    to_create = [{"code": r["code"], "kind": r.get("kind", "geographic")}
                 for r in recs if r["code"] not in existing]
    if to_create:
        Code.create(to_create)
    _logger.info("alphapi_phone_format: засеяно кодов %s (всего в json %s)",
                 len(to_create), len(recs))
