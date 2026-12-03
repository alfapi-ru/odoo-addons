# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""Разбор входящего УПД формата ФНС 5.03 (Функция СЧФДОП/ДОП/СЧФ).

Зеркало билдера (models/edi_diadoc_builder.py): те же теги и атрибуты, но на
чтение. Используется визардом импорта (wizard/edi_diadoc_import_wizard.py) и
декодером штатной кнопки «Загрузить» (models/account_move.py).
"""
import datetime
import logging

from odoo import api, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

try:
    from lxml import etree
except ImportError:  # pragma: no cover
    etree = None

# Поддерживаем только актуальный формат — 5.01/5.02 отклоняются понятной ошибкой.
SUPPORTED_VERS_FORM = "5.03"
SUPPORTED_FUNCTIONS = ("СЧФДОП", "ДОП", "СЧФ")
# Допуск на округление построчных сумм против итога документа (копейка на строку,
# но не меньше 2 копеек — на случай единственной строки).
_ROUNDING_TOLERANCE_PER_LINE = 0.01


class EdiDiadocParser(models.AbstractModel):
    """Сервис разбора входящего XML УПД 5.03 в плоский словарь."""
    _name = "edi.diadoc.parser"
    _description = "Разбор входящего УПД 5.03 для Контур.Диадок"

    # ------------------------------------------------------------------ public
    @api.model
    def parse_upd_xml(self, xml_bytes):
        """xml_bytes — БАЙТЫ (не str: кодировка windows-1251 берётся из декларации
        внутри файла, декодировать заранее нельзя).

        Возвращает словарь:
            id_file, function, number, date (datetime.date),
            seller/buyer = {name, vat, kpp},
            lines = [{line_no, name, quantity, gross, net, rate_text}],
            total_untaxed, total_amount, xsd_warnings (список строк, не блокер).

        Бросает UserError с понятным текстом при неподдерживаемом формате,
        отсутствии обязательных элементов или расхождении контрольных сумм.
        """
        if etree is None:
            raise UserError(_(
                "Не получится разобрать УПД: на сервере нет библиотеки Python "
                "«lxml».\n\nОбратитесь к администратору сервера."))
        try:
            root = etree.fromstring(xml_bytes)
        except Exception as exc:
            raise UserError(_(
                "Файл не распознан как XML (ошибка разбора: %s).") % exc)

        if root.tag != "Файл":
            raise UserError(_(
                "Файл не похож на формализованный XML ФНС (корневой элемент "
                "«%s», ожидался «Файл»).") % root.tag)

        vers_form = root.get("ВерсФорм") or ""
        if vers_form != SUPPORTED_VERS_FORM:
            raise UserError(_(
                "Формат %s не поддерживается — поддерживается только версия "
                "%s (Функция СЧФДОП/ДОП/СЧФ).")
                % (vers_form or "?", SUPPORTED_VERS_FORM))

        doc = root.find("Документ")
        if doc is None:
            raise UserError(_("В файле нет обязательного элемента «Документ»."))
        function = doc.get("Функция") or ""
        if function not in SUPPORTED_FUNCTIONS:
            raise UserError(_(
                "Функция документа «%s» не поддерживается. Поддерживаются: %s.")
                % (function or "?", ", ".join(SUPPORTED_FUNCTIONS)))

        svf = doc.find("СвСчФакт")
        if svf is None:
            raise UserError(_(
                "В файле нет обязательного элемента «СвСчФакт» (номер и дата "
                "документа)."))
        number = (svf.get("НомерДок") or "").strip()
        date_str = svf.get("ДатаДок") or ""
        doc_date = self._parse_date(date_str)
        if not number or not doc_date:
            raise UserError(_(
                "Не удалось прочитать номер или дату документа "
                "(СвСчФакт: НомерДок=«%s», ДатаДок=«%s»).") % (number, date_str))

        seller = self._parse_party(svf.find("СвПрод"))
        buyer = self._parse_party(svf.find("СвПокуп"))
        if seller.get("unsupported"):
            raise UserError(_(
                "Не удалось прочитать реквизиты продавца: %s. Поддерживаются "
                "продавцы-организации (блок «СвЮЛУч») и индивидуальные "
                "предприниматели (блок «СвИП»).") % seller["unsupported"])
        if buyer.get("unsupported"):
            raise UserError(_(
                "Не удалось прочитать реквизиты покупателя: %s. Поддерживаются "
                "покупатели-организации (блок «СвЮЛУч») и индивидуальные "
                "предприниматели (блок «СвИП»).") % buyer["unsupported"])

        tabl = doc.find("ТаблСчФакт")
        if tabl is None:
            raise UserError(_(
                "В файле нет обязательного элемента «ТаблСчФакт» (табличная "
                "часть документа)."))
        lines = [self._parse_line(tov, idx)
                 for idx, tov in enumerate(tabl.findall("СведТов"), start=1)]
        if not lines:
            raise UserError(_(
                "В табличной части документа нет ни одной строки («СведТов»)."))

        vsego = tabl.find("ВсегоОпл")
        if vsego is None:
            raise UserError(_(
                "В файле нет обязательного элемента «ВсегоОпл» (итоги "
                "документа)."))
        total_untaxed = self._parse_float(vsego.get("СтТовБезНДСВсего"))
        total_amount = self._parse_float(vsego.get("СтТовУчНалВсего"))
        if total_amount is None:
            raise UserError(_(
                "Не удалось прочитать итог документа (ВсегоОпл/"
                "СтТовУчНалВсего=«%s»).") % vsego.get("СтТовУчНалВсего"))

        lines_sum = sum(l["gross"] for l in lines)
        tolerance = max(0.02, _ROUNDING_TOLERANCE_PER_LINE * len(lines))
        if abs(lines_sum - total_amount) > tolerance:
            raise UserError(_(
                "Сумма строк документа (%.2f ₽) не совпадает с итогом "
                "«ВсегоОпл» (%.2f ₽) — расхождение больше допустимого "
                "округления. Проверьте исходный файл.") % (lines_sum, total_amount))

        xsd_warnings = self._validate_xsd_soft(root)

        return {
            "id_file": root.get("ИдФайл") or "",
            "function": function,
            "number": number,
            "date": doc_date,
            "seller": seller,
            "buyer": buyer,
            "lines": lines,
            "total_untaxed": total_untaxed,
            "total_amount": total_amount,
            "xsd_warnings": xsd_warnings,
        }

    # ------------------------------------------------------------------ parts
    def _parse_party(self, node):
        """СвПрод / СвПокуп -> {name, vat, kpp}. Поддерживаем ветки «СвЮЛУч»
        (организация) и «СвИП» (индивидуальный предприниматель: ИНН из 12 цифр,
        КПП у ИП не бывает, имя собираем из ФИО). Иностранные лица и физлица
        без статуса ИП (СвИнНеУч/СвФЛУч) вне объёма — в «unsupported» кладём
        человекочитаемое описание для текста ошибки."""
        def _unsupported(why):
            return {"name": None, "vat": None, "kpp": None, "unsupported": why}

        if node is None:
            return _unsupported(_("в документе нет блока с реквизитами"))
        idsv = node.find("ИдСв")
        if idsv is None:
            return _unsupported(_("в документе нет блока «ИдСв»"))
        ul = idsv.find("СвЮЛУч")
        if ul is not None:
            return {
                "name": (ul.get("НаимОрг") or "").strip(),
                "vat": (ul.get("ИННЮЛ") or "").strip(),
                "kpp": (ul.get("КПП") or "").strip(),
            }
        ip = idsv.find("СвИП")
        if ip is not None:
            fio = ip.find("ФИО")
            fio_text = " ".join(
                p for p in (
                    (fio.get("Фамилия") or "").strip(),
                    (fio.get("Имя") or "").strip(),
                    (fio.get("Отчество") or "").strip(),
                ) if p) if fio is not None else ""
            return {
                "name": ("ИП %s" % fio_text).strip(),
                "vat": (ip.get("ИННФЛ") or "").strip(),
                "kpp": "",
            }
        if idsv.find("СвФЛУч") is not None:
            return _unsupported(_(
                "участник оформлен как физлицо без статуса ИП (блок «СвФЛУч»)"))
        if idsv.find("СвИнНеУч") is not None:
            return _unsupported(_(
                "участник оформлен как иностранное лицо (блок «СвИнНеУч»)"))
        return _unsupported(_("в блоке «ИдСв» нет известных модулю сведений"))

    def _parse_line(self, tov, idx):
        name = (tov.get("НаимТов") or "").strip()
        gross = self._parse_float(tov.get("СтТовУчНал")) or 0.0
        net = self._parse_float(tov.get("СтТовБезНДС")) or 0.0
        qty_raw = tov.get("КолТов")
        # Строки без КолТов (услуги) — количество 1.
        quantity = (self._parse_float(qty_raw) if qty_raw else None) or 1.0
        return {
            "line_no": tov.get("НомСтр") or str(idx),
            "name": name,
            "quantity": quantity,
            "gross": gross,
            "net": net,
            "rate_text": tov.get("НалСт") or "",
        }

    # --------------------------------------------------------------- helpers
    def _parse_date(self, value):
        try:
            return datetime.datetime.strptime((value or "").strip(), "%d.%m.%Y").date()
        except ValueError:
            return None

    def _parse_float(self, value):
        if value in (None, ""):
            return None
        try:
            return float(str(value).replace(",", "."))
        except ValueError:
            return None

    def _validate_xsd_soft(self, root):
        """XSD-валидация — только ПРЕДУПРЕЖДЕНИЕ, не блокер: входящие файлы
        бывают с отклонениями, которые Диадок пропускает. Переиспользуем
        валидатор билдера (Фаза 1), не копируем схему повторно."""
        try:
            return self.env["edi.diadoc.builder"]._validate_xsd(root)
        except Exception as exc:  # защитный пояс: проверка не должна ронять импорт
            _logger.warning(
                "alphapi_edi_diadoc: XSD-проверка входящего УПД сорвалась: %s", exc)
            return [str(exc)]
