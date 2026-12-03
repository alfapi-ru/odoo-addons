# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""Одна строка предпросмотра импорта УПД — один разобранный файл.

Создаётся визардом (`edi.diadoc.import.wizard.action_preview`) и живёт до
закрытия окна визарда (TransientModel, ondelete=cascade на wizard_id). Счёт
для строк без правила разнесения (`account_id`) — единственное поле, которое
редактирует пользователь; всё остальное — прогноз/результат разбора, только
для чтения.
"""
import base64
import logging

from odoo import fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

STATUS_SELECTION = [
    ("ok", "К импорту"),
    ("skip", "Пропущен"),
    ("error", "Ошибка"),
    ("done", "Импортирован"),
]


class EdiDiadocImportLine(models.TransientModel):
    _name = "edi.diadoc.import.line"
    _description = "Строка предпросмотра импорта УПД (Диадок) — один файл"
    _order = "id"

    wizard_id = fields.Many2one(
        "edi.diadoc.import.wizard", required=True, ondelete="cascade")
    attachment_id = fields.Many2one(
        "ir.attachment", string="Вложение",
        help="Исходный ir.attachment визарда — заполнено только для плоских "
             "файлов; для файлов, извлечённых из .zip, пусто (после импорта "
             "исходный XML прикладывается новым вложением).")
    filename = fields.Char(string="Файл")
    xml_data = fields.Binary(
        string="Исходный XML", attachment=False,
        help="Байты файла (base64), сохранённые на шаге предпросмотра, чтобы "
             "на импорте не перечитывать .zip заново.")

    doc_number = fields.Char(string="Номер", readonly=True)
    doc_date = fields.Date(string="Дата", readonly=True)
    seller_name = fields.Char(string="Поставщик", readonly=True)
    partner_id = fields.Many2one("res.partner", string="Контрагент", readonly=True)
    doc_function = fields.Char(string="Функция документа", readonly=True)
    line_count = fields.Integer(string="Строк", readonly=True)
    matched_count = fields.Integer(string="По правилу", readonly=True)
    fallback_count = fields.Integer(string="Без правила", readonly=True)
    currency_id = fields.Many2one(
        "res.currency", string="Валюта",
        default=lambda self: self.env.company.currency_id)
    amount_total = fields.Monetary(
        string="Сумма", readonly=True, currency_field="currency_id")

    account_id = fields.Many2one(
        "account.account", string="Счёт для строк без правила",
        # Только счета своей организации и не архивные: чужой счёт уедет в
        # строку документа и упрётся в проверку компании уже при создании.
        domain=lambda self: [("company_id", "=", self.env.company.id),
                             ("deprecated", "=", False)],
        help="Куда отнести строки ЭТОГО файла, для которых нет правила в "
             "справочнике «Правила импорта УПД (Диадок)». Заполняется "
             "значением по умолчанию из визарда/настроек, можно изменить для "
             "конкретного файла перед импортом.")

    status = fields.Selection(STATUS_SELECTION, string="Статус", readonly=True, default="ok")
    message = fields.Text(string="Сообщение", readonly=True)
    move_id = fields.Many2one("account.move", string="Созданный документ", readonly=True)

    # ------------------------------------------------------------------
    def _add_message(self, text):
        self.ensure_one()
        self.message = ("%s\n%s" % (self.message, text)) if self.message else text

    def _import_one(self):
        """Создаёт черновик поступления по этой строке. Никогда не бросает
        исключение наружу — проблема ложится в status/message, чтобы один
        плохой файл не сорвал импорт остальных строк визарда."""
        self.ensure_one()
        Wizard = self.env["edi.diadoc.import.wizard"]
        xml_bytes = base64.b64decode(self.xml_data or b"")
        try:
            parsed = self.env["edi.diadoc.parser"].parse_upd_xml(xml_bytes)
            Wizard._check_addressed_to_us_or_raise(parsed)
            partner = Wizard._find_partner_or_raise(parsed["seller"])

            # Повторная проверка дублей: между «Предпросмотром» и
            # «Импортировать» такой же документ мог появиться — штатной
            # кнопкой «Загрузить», другим пользователем или в этой же пачке.
            dup = Wizard._find_duplicate(partner, parsed)
            if dup:
                self.status = "skip"
                self.message = _(
                    "Пропущено при импорте: документ уже занесён — «%s» (%s, "
                    "%.2f ₽). Открыть: Финансы → Поставщики → Поступления, "
                    "поиск по «%s».") % (
                    dup.display_name,
                    _("проведён") if dup.state == "posted" else _("черновик"),
                    dup.amount_total, dup.ref or dup.display_name)
                return

            Rule = self.env["edi.diadoc.import.rule"]
            fallback_count = sum(
                1 for line in parsed["lines"] if not Rule.find_product(line["name"]))
            if fallback_count and not self.account_id:
                self.status = "error"
                self.message = _(
                    "В документе есть строки без правила разнесения, а счёт "
                    "для них не указан — заполните колонку «Счёт для строк "
                    "без правила» и повторите импорт.")
                return

            journal = self.wizard_id.journal_id or Wizard._default_journal()
            if not journal:
                self.status = "error"
                self.message = _(
                    "Не найден журнал закупок — укажите его в визарде вручную.")
                return

            with self.env.cr.savepoint():
                move = Wizard._create_move(parsed, partner, journal, self.account_id)
        except UserError as exc:
            self.status = "error"
            self.message = Wizard._err_text(exc)
            return
        except Exception:  # noqa: BLE001 — один плохой файл не рвёт пачку
            _logger.exception(
                "alphapi_edi_diadoc: сбой создания поступления по «%s»", self.filename)
            self.status = "error"
            self.message = _(
                "Непредвиденная ошибка при создании поступления. Занесите "
                "этот документ вручную и передайте администратору имя файла "
                "— подробности записаны в журнал сервера.")
            return

        self.status = "done"
        self.move_id = move.id
        self.message = _("Импортировано: %s") % move.display_name

        # Подшивка файла — уже после того, как документ зафиксирован: сам
        # документ ценнее вложения, поэтому сбой здесь не отменяет импорт и
        # тем более не рвёт остальные строки пачки.
        try:
            with self.env.cr.savepoint():
                self._attach_source(move, xml_bytes)
        except Exception:  # noqa: BLE001
            _logger.exception(
                "alphapi_edi_diadoc: не удалось подшить файл «%s» к документу %s",
                self.filename, move.display_name)
            self._add_message(_(
                "Документ создан, но исходный файл к нему не подшился — "
                "приложите «%s» к документу вручную.") % self.filename)

    def _attach_source(self, move, xml_bytes):
        """Исходный XML — на созданное поступление. Плоский файл переприкрепляем
        (переносим res_model/res_id на тот же ir.attachment, как штатный
        механизм); запись из .zip — новым вложением."""
        self.ensure_one()
        if self.attachment_id:
            self.attachment_id.write({
                "res_model": "account.move",
                "res_id": move.id,
                "name": self.filename,
            })
        else:
            self.env["ir.attachment"].create({
                "name": self.filename,
                "datas": base64.b64encode(xml_bytes),
                "res_model": "account.move",
                "res_id": move.id,
                "mimetype": "application/xml",
            })
