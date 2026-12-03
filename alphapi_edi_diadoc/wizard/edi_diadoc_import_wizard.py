# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""Визард импорта входящих УПД 5.03 (Диадок) в черновики поступлений.

Двухшаговый (как визард импорта участников в соседних аддонах):
«Предпросмотр» разбирает загруженные файлы и заполняет таблицу строк
(`edi.diadoc.import.line`) — dry-run, в базу ничего не пишет, только считает
прогноз, включая счёт для строк без правила разнесения, который можно
поправить отдельно по каждому файлу. «Импортировать» проходит по строкам со
статусом «К импорту» и создаёт по каждой черновик поступления. Результат —
ВСЕГДА черновик (проведение — руками, после проверки). Один плохой файл не
срывает обработку остальных: ошибки/пропуски видны в статусе и сообщении
своей строки.

Ключевые методы (`_check_enabled`, `_check_addressed_to_us_or_raise`,
`_find_partner_or_raise`, `_find_duplicate`, `_default_journal`,
`_default_fallback_account`, `_create_move`) переиспользуются декодером
штатной кнопки «Загрузить» (models/account_move.py) и строкой предпросмотра
(wizard/edi_diadoc_import_line.py) — там они вызываются на пустом recordset
модели, поэтому ни один из них не полагается на поля конкретной записи
визарда, только на параметры и self.env.
"""
import base64
import io
import logging
import re
import zipfile

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools import html_escape

_logger = logging.getLogger(__name__)


class EdiDiadocImportWizard(models.TransientModel):
    _name = "edi.diadoc.import.wizard"
    _description = "Импорт входящих УПД 5.03 из Контур.Диадока"

    attachment_ids = fields.Many2many(
        "ir.attachment", string="Файлы УПД (.xml или .zip)",
        help="Один или несколько XML-файлов УПД 5.03. Можно загрузить .zip — "
             "модуль распакует вложенные .xml.")
    journal_count = fields.Integer(
        string="Журналов закупок", compute="_compute_journal_count",
        help="Служебное поле для видимости выбора журнала: показывать поле "
             "«Журнал закупок» смысла нет, если он в базе один.")
    journal_id = fields.Many2one(
        "account.journal", string="Журнал закупок",
        domain=[("type", "=", "purchase")],
        default=lambda self: self._default_journal())
    fallback_account_id = fields.Many2one(
        "account.account", string="Счёт по умолчанию для новых файлов",
        domain=lambda self: [("company_id", "=", self.env.company.id),
                             ("deprecated", "=", False)],
        default=lambda self: self._default_fallback_account(),
        help="Подставляется как счёт для нераспознанных строк каждому вновь "
             "разобранному файлу на «Предпросмотре». Для конкретного файла "
             "счёт можно изменить прямо в таблице результатов — правка не "
             "затрагивает остальные файлы. Своё значение по умолчанию для "
             "всех загрузок — Настройки → Общие настройки → Бухгалтерский "
             "учёт → «ЭДО Контур.Диадок».")
    line_ids = fields.One2many(
        "edi.diadoc.import.line", "wizard_id", string="Файлы")
    state = fields.Selection(
        [("draft", "draft"), ("previewed", "previewed"), ("imported", "imported")],
        default="draft")
    result_html = fields.Html(string="Итог", readonly=True, sanitize=False)

    @api.depends("journal_id")
    def _compute_journal_count(self):
        count = self.env["account.journal"].search_count([("type", "=", "purchase")])
        for wizard in self:
            wizard.journal_count = count

    # ------------------------------------------------------------------
    # Кнопки
    # ------------------------------------------------------------------
    def action_preview(self):
        self.ensure_one()
        self._check_enabled()
        if self.state == "imported":
            raise UserError(_(
                "Этот визард уже импортирован. Чтобы обработать новые файлы, "
                "откройте пункт меню «Импорт УПД из Диадока» заново."))
        if not self.attachment_ids:
            raise UserError(_(
                "Не выбрано ни одного файла. Загрузите XML УПД (или .zip с "
                "несколькими файлами внутри)."))
        lines = self._build_lines()
        self._detect_pairs(lines)
        self.write({"state": "previewed"})
        self.result_html = self._render_summary()
        return self._reopen()

    def action_import(self):
        self.ensure_one()
        self._check_enabled()
        # «Ошибка» тоже берём: пользователь мог поправить счёт или завести
        # контрагента и нажать «Импортировать» повторно — заново загружать
        # файлы для этого не нужно.
        to_import = self.line_ids.filtered(lambda l: l.status in ("ok", "error"))
        if not to_import:
            raise UserError(_(
                "Нет ни одной строки к импорту. Если файлы поменялись, "
                "нажмите «Обновить предпросмотр»."))
        for line in to_import:
            line._import_one()
        # «Импортировано» — только когда разбирать больше нечего. Если часть
        # строк упала в ошибку, визард остаётся в предпросмотре: пользователь
        # правит счёт (или заводит контрагента) и повторяет импорт, не
        # перезагружая всю пачку заново.
        unfinished = self.line_ids.filtered(lambda l: l.status not in ("done", "skip"))
        self.write({"state": "previewed" if unfinished else "imported"})
        self.result_html = self._render_summary()
        return self._reopen()

    def _reopen(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    # ------------------------------------------------------------------
    # Построение строк предпросмотра
    # ------------------------------------------------------------------
    def _build_lines(self):
        """Разбирает все загруженные файлы и (пере)создаёт line_ids. Счёт,
        уже выставленный пользователем для файла на предыдущем предпросмотре,
        сохраняется (сопоставление — по имени файла)."""
        self.ensure_one()
        kept_accounts = {
            line.filename: line.account_id.id
            for line in self.line_ids if line.filename and line.account_id}
        self.line_ids.unlink()

        Line = self.env["edi.diadoc.import.line"]
        default_account = self.fallback_account_id or self._default_fallback_account()
        lines = Line
        for source, filename, xml_bytes in self._iter_files():
            vals = self._parse_for_line(filename, xml_bytes, source)
            account_id = kept_accounts.get(filename) or (
                default_account.id if default_account else False)
            vals["account_id"] = account_id
            vals["wizard_id"] = self.id
            if (vals.get("status") == "ok" and vals.get("fallback_count")
                    and not account_id):
                # Прогноз не должен обещать импорт, который заведомо не
                # пройдёт: без счёта такая строка упадёт в ошибку.
                vals["status"] = "error"
                extra = _(
                    "В документе есть строки без правила разнесения, а счёт "
                    "для них не указан — выберите его в колонке «Счёт для "
                    "строк без правила».")
                vals["message"] = ("%s\n%s" % (vals["message"], extra)) if vals.get("message") else extra
            lines |= Line.create(vals)
        return lines

    def _iter_files(self):
        """(attachment_или_False, filename, xml_bytes) для каждого файла к
        разбору. Плоские XML — сам вложенный attachment (потом переприкрепляем
        к созданному move). Записи внутри .zip — attachment=False (после
        импорта прикладываем НОВЫМ вложением; исходный .zip не трогаем — в нём
        могут быть вперемешку успешные и неуспешные документы)."""
        result = []
        for attachment in self.attachment_ids:
            raw = attachment.raw or b""
            name = attachment.name or "upd.xml"
            if name.lower().endswith(".zip"):
                try:
                    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                        entries = [n for n in zf.namelist() if n.lower().endswith(".xml")]
                        if not entries:
                            result.append((attachment, name, raw))
                            continue
                        for entry in entries:
                            result.append((False, entry, zf.read(entry)))
                except zipfile.BadZipFile:
                    result.append((attachment, name, raw))
            else:
                result.append((attachment, name, raw))
        return result

    def _parse_for_line(self, filename, xml_bytes, source_attachment):
        """Разбор одного файла в набор значений для create() строки
        предпросмотра. Ничего не пишет в account.move — только читает.
        Никогда не бросает исключение наружу — все проблемы попадают в
        status/message строки, чтобы один плохой файл не сорвал разбор
        остальных."""
        vals = {
            "filename": filename,
            "attachment_id": source_attachment.id if source_attachment else False,
            "xml_data": base64.b64encode(xml_bytes),
            "status": "error",
            "message": False,
        }
        try:
            parsed = self.env["edi.diadoc.parser"].parse_upd_xml(xml_bytes)
        except UserError as exc:
            vals["message"] = self._err_text(exc)
            return vals

        vals.update({
            "doc_number": parsed["number"],
            "doc_date": parsed["date"],
            "seller_name": parsed["seller"].get("name"),
            "amount_total": parsed["total_amount"],
            "line_count": len(parsed["lines"]),
            "doc_function": parsed["function"],
        })

        def _append(text):
            vals["message"] = ("%s\n%s" % (vals["message"], text)) if vals.get("message") else text

        if parsed.get("xsd_warnings"):
            _append(_(
                "Не прошёл проверку по схеме ФНС 5.03 (%s предупреждений) — "
                "обычно не критично для черновика.") % len(parsed["xsd_warnings"]))

        try:
            self._check_addressed_to_us_or_raise(parsed)
            partner = self._find_partner_or_raise(parsed["seller"])
        except UserError as exc:
            _append(self._err_text(exc))
            return vals
        vals["partner_id"] = partner.id

        dup = self._find_duplicate(partner, parsed)
        if dup:
            vals["status"] = "skip"
            _append(_(
                "Пропущено: этот документ уже занесён — «%s» (%s, %.2f ₽). "
                "Открыть: Финансы → Поставщики → Поступления, поиск по «%s».") % (
                dup.display_name,
                _("проведён") if dup.state == "posted" else _("черновик"),
                dup.amount_total, dup.ref or dup.display_name))
            return vals

        Rule = self.env["edi.diadoc.import.rule"]
        matched = fallback = 0
        for line in parsed["lines"]:
            if Rule.find_product(line["name"]):
                matched += 1
            else:
                fallback += 1
        vals["matched_count"] = matched
        vals["fallback_count"] = fallback

        journal = self.journal_id or self._default_journal()
        if not journal:
            _append(_("Не найден журнал закупок — укажите его в визарде вручную."))
            return vals

        vals["status"] = "ok"
        return vals

    def _detect_pairs(self, lines):
        """Пара ДОП/СЧФДОП (например, №101 и №1001): тот же продавец + та же дата +
        тот же итог + другой номер — не блокирует, только помечает
        предупреждением. Проверяем и среди загружаемых файлов, и против уже
        существующих поступлений."""
        ok_lines = lines.filtered(
            lambda l: l.status == "ok" and l.seller_name and l.doc_date
            and l.amount_total is not None)
        for idx, a in enumerate(ok_lines):
            for b in ok_lines[idx + 1:]:
                if (a.seller_name == b.seller_name and a.doc_date == b.doc_date
                        and abs((a.amount_total or 0) - (b.amount_total or 0)) < 0.01
                        and a.doc_number != b.doc_number):
                    a._add_message(_(
                        "Возможно, это тот же документ, что и «УПД №%s» — "
                        "другой номер, тот же продавец/дата/сумма.") % b.doc_number)
                    b._add_message(_(
                        "Возможно, это тот же документ, что и «УПД №%s» — "
                        "другой номер, тот же продавец/дата/сумма.") % a.doc_number)

        Move = self.env["account.move"]
        for line in ok_lines:
            if not line.partner_id:
                continue
            commercial_id = line.partner_id.commercial_partner_id.id
            existing = Move.search([
                ("move_type", "in", ("in_invoice", "in_refund")),
                ("commercial_partner_id", "=", commercial_id),
                ("invoice_date", "=", line.doc_date),
            ])
            for m in existing:
                same_amount = abs((m.amount_total or 0) - (line.amount_total or 0)) < 0.01
                already_this_one = (line.doc_number or "") in (m.ref or "")
                if same_amount and not already_this_one:
                    line._add_message(_(
                        "Возможно, это тот же документ, что и уже занесённый "
                        "«%s» (другой номер, тот же продавец/дата/сумма).")
                        % m.display_name)

    # ------------------------------------------------------------------
    # Общая логика (переиспользуется декодером штатной кнопки «Загрузить»
    # и строкой предпросмотра edi.diadoc.import.line)
    # ------------------------------------------------------------------
    @api.model
    def _check_enabled(self):
        enabled = str(self.env["ir.config_parameter"].sudo().get_param(
            "alphapi_edi_diadoc.enabled")).lower() in ("1", "true")
        if not enabled:
            raise UserError(_(
                "Функция «ЭДО Контур.Диадок» пока выключена.\n\n"
                "Включите её в Настройки → Общие настройки → Бухгалтерский учёт → раздел «ЭДО "
                "Контур.Диадок (УПД 5.03)» → «Включить ЭДО Контур.Диадок»."))

    @api.model
    def _check_addressed_to_us_or_raise(self, parsed):
        company = self.env.company
        buyer_vat = (parsed["buyer"].get("vat") or "").strip()
        if buyer_vat and company.vat and buyer_vat != (company.vat or "").strip():
            raise UserError(_(
                "Документ адресован не нам: ИНН покупателя в файле — %s, ИНН "
                "нашей организации — %s.") % (buyer_vat, company.vat))

    @api.model
    def _find_partner(self, seller):
        """recordset(1) — найден однозначно; False — не найден; None —
        несколько кандидатов, уточнить по КПП не удалось.

        Сначала ищем среди организаций, затем — среди любых карточек с этим
        ИНН (в базе он часто стоит на карточке-контакте, а не на юрлице), от
        найденной берём головную организацию. Так модуль не подталкивает
        заводить новых контрагентов поверх существующих.
        """
        vat = (seller.get("vat") or "").strip()
        if not vat:
            return False
        Partner = self.env["res.partner"]
        partners = Partner.search([("vat", "=", vat), ("is_company", "=", True)])
        if not partners:
            loose = Partner.search([("vat", "=", vat)])
            partners = loose.mapped("commercial_partner_id")
        if len(partners) > 1 and seller.get("kpp"):
            refined = partners.filtered(
                lambda p: self.env["edi.diadoc.builder"]._edi_requisites(p)["kpp"]
                == seller["kpp"].strip())
            if refined:
                partners = refined
        if not partners:
            return False
        if len(partners) > 1:
            return None
        return partners

    @api.model
    def _find_partner_or_raise(self, seller):
        partner = self._find_partner(seller)
        if partner is False:
            raise UserError(_(
                "Контрагент с ИНН %s не найден.\n\nСначала проверьте, нет ли "
                "его карточки под другим написанием названия: Контакты → "
                "поиск по «%s». Если карточка есть, но без ИНН — впишите ИНН "
                "в неё, это лучше, чем заводить вторую. Если карточки нет — "
                "создайте контрагента и укажите ИНН %s.")
                % (seller.get("vat"), seller.get("name") or seller.get("vat"),
                   seller.get("vat")))
        if partner is None:
            raise UserError(_(
                "Найдено несколько контрагентов с ИНН %s — уточните КПП / "
                "объедините дубли карточек.") % seller.get("vat"))
        return partner

    @api.model
    def _find_duplicate(self, partner, parsed):
        """(а) точный дубль — по edi_upd_file_id; (б) эвристика — поступление
        того же контрагента с той же датой документа, в ref которого встречается
        номер УПД.

        Формат даты в ref НЕ проверяем: документы заносились и вручную, и
        разными способами («УПД №1002 от 31.05.2026» против «… от 2026-05-31»),
        и привязка к одному написанию пропустила бы дубль проведённого
        поступления.
        """
        Move = self.env["account.move"]
        if parsed["id_file"]:
            exact = Move.search([("edi_upd_file_id", "=", parsed["id_file"])], limit=1)
            if exact:
                return exact
        candidates = Move.search([
            ("move_type", "in", ("in_invoice", "in_refund")),
            ("commercial_partner_id", "=", partner.commercial_partner_id.id),
            ("invoice_date", "=", parsed["date"]),
        ])
        # Границы вокруг номера: «№1001» не должен совпасть с «№10015».
        pattern = re.compile(r"№\s*%s(\D|$)" % re.escape(parsed["number"]))
        for move in candidates:
            if pattern.search(move.ref or ""):
                return move
        return Move

    @api.model
    def _default_journal(self):
        return self.env["account.journal"].search([("type", "=", "purchase")], limit=1)

    @api.model
    def _default_fallback_account(self):
        """Счёт для строк без правила разнесения: сначала — настройка
        компании (Настройки → Общие настройки → Бухгалтерский учёт → ЭДО
        Контур.Диадок), затем — счёт «90.02» (обычно бухгалтерия сюда относит
        прямые расходы), затем — «26», запасной путь на случай, если в базе
        такого плана счетов нет."""
        company = self.env.company
        if company.x_edi_import_fallback_account_id:
            return company.x_edi_import_fallback_account_id
        Account = self.env["account.account"]
        account = Account.search(
            [("code", "=", "90.02"), ("company_id", "=", company.id)], limit=1)
        if account:
            return account
        return Account.search([("code", "=", "26"), ("company_id", "=", company.id)], limit=1)

    @api.model
    def _line_qty_price(self, line):
        """(количество, цена, наименование) для строки поступления.

        Сумма строки в поступлении обязана совпасть с УПД до копейки. Если
        цена за единицу не делится нацело (например 100.00 ₽ за 3 шт.),
        сохраняем сумму: количество 1, цена = сумма строки, а исходное
        количество переносим в наименование — иначе накопленные округления
        уводят итог документа от УПД.
        """
        name = line["name"] or _("Товар/услуга")
        qty = line["quantity"] or 1.0
        gross = line["gross"]
        if qty == 1.0:
            return 1.0, gross, name
        price_unit = round(gross / qty, 2)
        if abs(price_unit * qty - gross) < 0.005:
            return qty, price_unit, name
        qty_txt = ("%d" % qty) if float(qty).is_integer() else ("%g" % qty)
        return 1.0, gross, _("%s (количество по документу: %s)") % (name, qty_txt)

    @api.model
    def _create_move(self, parsed, partner, journal, fallback_account):
        """Создаёт черновик in_invoice по разобранному УПД. Бросает UserError
        при расхождении итогов; откат создаётся не здесь — вызывающая сторона
        оборачивает вызов в savepoint (см. edi.diadoc.import.line._import_one)."""
        Rule = self.env["edi.diadoc.import.rule"]
        line_vals = []
        for line in parsed["lines"]:
            qty, price_unit, name = self._line_qty_price(line)
            vals = {
                "name": name,
                "quantity": qty,
                "price_unit": price_unit,
                # УСН: закупочных налогов в базе нет, цена уже с НДС по данным УПД.
                "tax_ids": [(6, 0, [])],
            }
            product = Rule.find_product(line["name"])
            if product:
                vals["product_id"] = product.id
            elif fallback_account:
                vals["account_id"] = fallback_account.id
            line_vals.append((0, 0, vals))

        ref = _("УПД №%s от %s (Диадок)") % (parsed["number"], parsed["date"].strftime("%Y-%m-%d"))
        narration = _(
            "Импортировано из входящего УПД 5.03 (Диадок). Функция документа: "
            "%s. Идентификатор файла: %s.") % (parsed["function"], parsed["id_file"])
        move = self.env["account.move"].create({
            "move_type": "in_invoice",
            "partner_id": partner.id,
            "journal_id": journal.id,
            "invoice_date": parsed["date"],
            "ref": ref,
            "narration": narration,
            "edi_upd_file_id": parsed["id_file"],
            "invoice_line_ids": line_vals,
        })

        tolerance = max(0.02, 0.01 * len(parsed["lines"]))
        if abs(move.amount_total - parsed["total_amount"]) > tolerance:
            got, expected = move.amount_total, parsed["total_amount"]
            # Откат делает savepoint вызывающей стороны; здесь только сообщаем.
            raise UserError(_(
                "Итог созданного черновика (%.2f ₽) разошёлся с итогом УПД "
                "№%s (%.2f ₽) — похоже на ошибку округления построчных сумм. "
                "Документ не сохранён.\n\nЧто делать: занесите поступление "
                "вручную либо сверьте построчные суммы в исходном XML.")
                % (got, parsed["number"], expected))
        return move

    @staticmethod
    def _err_text(exc):
        return exc.args[0] if exc.args else str(exc)

    # ------------------------------------------------------------------
    # Краткий итог (детали — в таблице line_ids)
    # ------------------------------------------------------------------
    def _render_summary(self):
        self.ensure_one()
        e = html_escape
        lines = self.line_ids
        total = len(lines)
        skipped = lines.filtered(lambda l: l.status in ("skip", "error"))
        if self.state == "imported":
            done = lines.filtered(lambda l: l.status == "done")
            head = _("Импорт выполнен")
            summary = _("Файлов: %d. Импортировано: %d. Пропущено/с ошибкой: %d.") % (
                total, len(done), len(skipped))
        else:
            ok = lines.filtered(lambda l: l.status == "ok")
            head = _("Предпросмотр (в базу ничего не записано)")
            summary = _("Файлов: %d. К импорту: %d. Пропущено/с ошибкой: %d.") % (
                total, len(ok), len(skipped))
        parts = ["<div>", "<h4>%s</h4>" % e(head), "<p>%s</p>" % e(summary)]
        if self.state != "imported":
            parts.append(
                "<p style='color:#888'>%s</p>"
                % e(_("Подробности — по каждому файлу в таблице ниже. Запись "
                      "произойдёт по кнопке «Импортировать».")))
        parts.append("</div>")
        return "".join(parts)
