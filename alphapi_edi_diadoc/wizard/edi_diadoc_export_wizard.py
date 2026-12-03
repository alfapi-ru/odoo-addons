# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
import base64
import io
import zipfile

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class EdiDiadocExportWizard(models.TransientModel):
    _name = "edi.diadoc.export.wizard"
    _description = "Экспорт УПД 5.03 в Контур.Диадок"

    move_ids = fields.Many2many("account.move", string="Счета", readonly=True)
    xml_file = fields.Binary(string="Файл к скачиванию", readonly=True, attachment=False)
    xml_filename = fields.Char(readonly=True)
    validation_message = fields.Text(string="Результат", readonly=True)

    # ------------------------------------------------------------- entry point
    @api.model
    def run_for_moves(self, move_ids):
        """Сгенерировать УПД сразу (без промежуточного окна).
        Всё ок → скачивание файла; есть пропуски → окно со сводкой и кнопкой скачать."""
        wiz = self.create({"move_ids": [(6, 0, list(move_ids))]})
        return wiz._generate()

    def _generate(self):
        self.ensure_one()
        self._check_enabled()
        if not self.move_ids:
            raise UserError(_(
                "Не выбрано ни одного счёта.\n\n"
                "Откройте счёт реализации или отметьте нужные счета галками в списке, "
                "затем «Действия» (⚙) → «Сформировать УПД 5.03 (Диадок)»."))
        builder = self.env["edi.diadoc.builder"]
        results, errors = [], []
        for move in self.move_ids:
            if move.move_type != "out_invoice" or move.state != "posted":
                errors.append(_("%s — пропущен (не проведённый счёт реализации)")
                              % (move.display_name or move.name))
                continue
            try:
                xml_bytes, filename, _errs = builder.build_upd_xml(move, {})
                results.append((filename, xml_bytes))
            except UserError as exc:
                errors.append("%s — %s" % (move.name or move.display_name,
                                           exc.args[0] if exc.args else exc))

        if not results:
            raise UserError(_(
                "Не удалось сформировать ни одного УПД. Причины по каждому счёту "
                "ниже — устраните их и повторите:\n\n%s")
                % "\n".join("• " + e for e in errors))

        if len(results) == 1:
            out_name, payload = results[0]
        else:
            payload = self._zip(results)
            out_name = "UPD_Diadoc_%s.zip" % fields.Date.context_today(self).strftime("%Y%m%d")

        self.write({
            "xml_file": base64.b64encode(payload),
            "xml_filename": out_name,
            "validation_message": self._summary(results, errors),
        })
        # Есть пропуски — показать окно со сводкой и кнопкой скачать; иначе — сразу файл.
        return self._reopen() if errors else self.action_download()

    # --------------------------------------------------------------- download
    def action_download(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_url",
            "url": "/web/content?model=%s&id=%s&field=xml_file&filename_field=xml_filename&download=true"
                   % (self._name, self.id),
            "target": "self",
        }

    def _reopen(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    # ---------------------------------------------------------------- helpers
    def _check_enabled(self):
        enabled = str(self.env["ir.config_parameter"].sudo().get_param(
            "alphapi_edi_diadoc.enabled")).lower() in ("1", "true")
        if not enabled:
            raise UserError(_(
                "Функция «ЭДО Контур.Диадок» пока выключена.\n\n"
                "Она формирует из счёта реализации электронный УПД (формат ФНС 5.03) "
                "для отправки контрагенту через Контур.Диадок.\n\n"
                "Как включить: Настройки → Общие настройки → Бухгалтерский учёт → раздел «ЭДО Контур.Диадок "
                "(УПД 5.03)» → отметьте «Включить ЭДО Контур.Диадок» и сохраните. "
                "Там же укажите идентификатор ящика Диадока и подписанта. "
                "Нужны права администратора."))

    def _zip(self, results):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for filename, xml_bytes in results:
                zf.writestr(filename, xml_bytes)
        return buf.getvalue()

    def _summary(self, results, errors):
        if len(results) == 1:
            head = _("Готово: УПД сформирован и прошёл проверку по XSD 5.03.")
        else:
            head = _("Готово: сформировано документов — %s (в ZIP-архиве).") % len(results)
        lines = [head, _("Скачайте файл и загрузите в Диадок. Файл не переименовывать.")]
        if errors:
            lines.append(_("Пропущено: %s") % len(errors))
            lines.extend("— " + e for e in errors)
        return "\n".join(lines)
