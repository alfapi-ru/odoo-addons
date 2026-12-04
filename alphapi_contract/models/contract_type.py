# -*- coding: utf-8 -*-
"""Справочник видов договоров = конструктор номера.

Вид договора определяет:
- короткий код, который подставляется внутрь номера (как «П» в «110-П-08-2026»);
- маску, по которой номер собирается из счётчика и даты;
- (в планах) шаблон печатной формы по умолчанию.

Плейсхолдеры маски: {n} — сквозной годовой счётчик направления,
{code} — код вида, {mm}/{yyyy}/{yy} — месяц/год создания.
"""
from odoo import api, fields, models


class AlphapiContractType(models.Model):
    _name = "alphapi.contract.type"
    _description = "Вид договора"
    _order = "sequence, name"

    name = fields.Char(
        string="Вид договора",
        required=True,
        help="Человеческое название вида: «Партнёрский», «Конференция», "
        "«Реклама»… Показывается в карточке договора и в фильтрах реестра.",
    )
    code = fields.Char(
        string="Код в номере",
        help="Короткий код, который встаёт внутрь номера договора вместо {code}: "
        "П, К, Р… Ровно как в привычных номерах «110-П-08-2026». "
        "Если код не заполнен, номер собирается без него: «110-08-2026».",
    )
    direction = fields.Selection(
        [("out", "Исходящие"), ("in", "Входящие"), ("any", "Любое")],
        string="Где доступен",
        default="any",
        required=True,
        help="В каком реестре можно выбрать этот вид: только в исходящих, "
        "только во входящих или в обоих.",
    )
    number_mask = fields.Char(
        string="Шаблон номера",
        default="{n}-{code}-{mm}-{yyyy}",
        required=True,
        help="Как собирается номер договора. Кубики: {n} — порядковый номер "
        "(сквозной за год, свой счётчик у исходящих и входящих), {code} — код "
        "вида, {mm} — месяц, {yyyy} — год (или {yy} — две цифры). "
        "Стандартный шаблон {n}-{code}-{mm}-{yyyy} даёт «110-П-08-2026».",
    )
    number_preview = fields.Char(
        string="Пример номера",
        compute="_compute_number_preview",
        help="Как будет выглядеть номер договора этого вида, созданного сегодня.",
    )
    sequence = fields.Integer(string="Порядок", default=10)
    active = fields.Boolean(default=True)

    @api.depends("code", "number_mask")
    def _compute_number_preview(self):
        today = fields.Date.context_today(self)
        for rec in self:
            try:
                preview = (rec.number_mask or "{n}-{code}-{mm}-{yyyy}").format(
                    n=12,
                    code=rec.code or "",
                    mm="%02d" % today.month,
                    yyyy="%d" % today.year,
                    yy="%02d" % (today.year % 100),
                )
                rec.number_preview = preview.replace("--", "-")
            except (KeyError, IndexError, ValueError):
                rec.number_preview = "⚠ ошибка в шаблоне — допустимы {n} {code} {mm} {yyyy} {yy}"
