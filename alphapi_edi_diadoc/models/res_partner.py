# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# Внешние поля КПП: если база уже хранит КПП в одном из них (локализация или
# сторонняя сборка), своё поле модуля на форме не показываем — иначе их два.
EXTERNAL_KPP_FIELDS = ("iec", "kpp")
# Шаблон КПП из схемы ФНС (тип «КППТип»): 9 знаков, 5-й и 6-й — цифра или
# заглавная латинская буква, первые два — не «00».
KPP_RE = re.compile(r"([0-9][1-9]|[1-9][0-9])[0-9]{2}[0-9A-Z]{2}[0-9]{3}")


class ResPartner(models.Model):
    """КПП контрагента для УПД — только там, где его больше негде хранить.

    В чистой Odoo поля КПП нет. Билдер (edi.diadoc.builder._edi_requisites)
    читает внешнее поле (iec или kpp), если оно есть в базе, и своё x_edi_kpp —
    только если внешнего нет; тогда же своё поле показывается на форме.
    """
    _inherit = "res.partner"

    x_edi_kpp = fields.Char(
        string="КПП (для ЭДО)",
        help="КПП организации, 9 знаков. Нужен для УПД: у юрлица без КПП "
             "выгрузка останавливается. У индивидуального предпринимателя КПП "
             "не бывает. Поле показывается и используется, только если в базе "
             "нет другого поля КПП (например, из российской локализации).",
    )
    x_edi_kpp_visible = fields.Boolean(
        string="Показывать поле КПП модуля ЭДО",
        compute="_compute_x_edi_kpp_visible",
        help="Служебное: поле «КПП (для ЭДО)» показывается, только если в базе "
             "нет внешнего поля КПП.",
    )

    @api.depends()
    def _compute_x_edi_kpp_visible(self):
        visible = not any(name in self._fields for name in EXTERNAL_KPP_FIELDS)
        for partner in self:
            partner.x_edi_kpp_visible = visible

    @api.constrains("x_edi_kpp")
    def _check_x_edi_kpp(self):
        """Формат проверяется при вводе: иначе ошибка всплыла бы только при
        выгрузке УПД, техническим сообщением схемы."""
        for partner in self:
            value = partner.x_edi_kpp
            if value and not KPP_RE.fullmatch(value):
                raise ValidationError(_(
                    "КПП «%(kpp)s» у контрагента «%(name)s» записан неверно: "
                    "КПП — это 9 знаков без пробелов, например 770101001.") % {
                        "kpp": value, "name": partner.display_name})
