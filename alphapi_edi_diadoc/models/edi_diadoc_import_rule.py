# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
from odoo import api, fields, models


class EdiDiadocImportRule(models.Model):
    """Пополняемый справочник разнесения строк входящего УПД по продуктам.

    Правило разнесения — по ключевым словам: первое совпадение (без учёта
    регистра, подстрока в наименовании строки УПД) побеждает по возрастанию
    «Приоритета». Строка без совпадения уходит на счёт «по умолчанию» —
    он указывается в визарде импорта (wizard/edi_diadoc_import_wizard.py).

    Записи справочника заводятся вручную после установки/деплоя (продукты не
    имеют устойчивого external id, поэтому data-фикстур с готовыми правилами в
    модуле нет — см. README, раздел «Импорт входящих УПД»).
    """
    _name = "edi.diadoc.import.rule"
    _description = "Правило разнесения строк входящего УПД (Диадок)"
    _order = "sequence, id"

    sequence = fields.Integer(string="Приоритет", default=10)
    keyword = fields.Char(
        string="Ключевое слово", required=True,
        help="Подстрока для поиска в наименовании товара/услуги строки УПД, "
             "без учёта регистра (например «авиабилет»).")
    product_id = fields.Many2one(
        "product.product", string="Продукт", required=True,
        help="Строка с совпавшим ключевым словом получит этот продукт — счёт "
             "и аналитика подтянутся из его категории/distribution model.")
    active = fields.Boolean(default=True)

    @api.model
    def find_product(self, line_name):
        """Первое совпадение по ключевому слову -> product.product (пустой
        recordset, если совпадений нет — строка идёт на fallback-счёт)."""
        name_l = (line_name or "").lower()
        if not name_l:
            return self.env["product.product"]
        rules = self.search([("active", "=", True)], order="sequence, id")
        for rule in rules:
            if rule.keyword and rule.keyword.lower() in name_l:
                return rule.product_id
        return self.env["product.product"]
