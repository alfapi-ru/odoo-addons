# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""Сборщик исходящего УПД формата ФНС 5.03 (Функция СЧФДОП) из account.move.

Никаких зашитых реквизитов: все данные продавца, покупателя, подписанта и сумм
берутся из Odoo (res.company / res.partner / account.move / настройки модуля).
В коде — только КОНСТАНТЫ ФОРМАТА (версия, КНД, наименования по приказу ФНС) и
классификаторные коды, не зависящие от клиента.
"""
import logging
import re
import uuid

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.modules.module import get_manifest, get_module_resource

_logger = logging.getLogger(__name__)

try:
    from lxml import etree
except ImportError:  # pragma: no cover
    etree = None

# --- Константы формата ФНС 5.03 (Приказ № ЕД-7-26/970@ в ред. № ЕД-7-26/1032@) ---
VERS_FORM = "5.03"
KND = "1115131"
FUNKCIYA = "СЧФДОП"
NAIM_DOK_OPR = "Универсальный передаточный документ"
PO_FAKT_HZ = ("Документ об отгрузке товаров (выполнении работ), передаче "
              "имущественных прав (документ об оказании услуг)")
XSD_FILENAME = "ON_NSCHFDOPPR_1_997_01_05_03_05.xsd"
ENCODING = "windows-1251"

# Классификаторные константы (не клиентские данные)
OKV_BY_CURRENCY = {"RUB": ("643", "Российский рубль")}
# Ставка НДС (account.tax.amount) -> текст НалСт по формату 5.03
VAT_RATE_TEXT = {0.0: "0%", 5.0: "5%", 7.0: "7%", 10.0: "10%",
                 18.0: "18%", 20.0: "20%", 22.0: "22%"}
# Строка 8 — ДопСвФХЖ1/@ИдГосКон: по XSD 5.03 строка от 20 до 25 символов
# (длина идентификатора государственного контракта).
GOS_KON_MIN_LEN = 20
GOS_KON_MAX_LEN = 25
# Поля реквизитов контрагента/компании по порядку предпочтения: берём первое
# непустое из тех, что есть в модели. КПП: «iec» (сторонняя сборка), «kpp»
# (открытая локализация l10n_ru_doc), «x_edi_kpp» (своё поле модуля). ОКПО
# собственного поля не имеет — нет поля в базе, значит атрибут не выводится.
OWN_KPP_FIELD = "x_edi_kpp"
KPP_FIELDS = ("iec", "kpp", OWN_KPP_FIELD)
OKPO_FIELDS = ("okpo",)


class EdiDiadocBuilder(models.AbstractModel):
    """Сервис генерации XML-УПД. Вызывается из визарда (и из транспорта в Фазе 2)."""
    _name = "edi.diadoc.builder"
    _description = "Сборщик УПД 5.03 для Контур.Диадок"

    # ------------------------------------------------------------------ public
    @api.model
    def build_upd_xml(self, move, options=None):
        """Собрать УПД по счёту. Возвращает (xml_bytes_cp1251, filename, errors).

        errors — список строк XSD-валидации (пустой = валидно). Если XSD-файл не
        приложен, валидация пропускается, в errors добавляется предупреждение.
        """
        if etree is None:
            raise UserError(_(
                "Не получится сформировать УПД: на сервере нет библиотеки Python "
                "«lxml» (нужна для сборки и проверки XML).\n\n"
                "Что делать: обратитесь к администратору сервера — обычно lxml уже "
                "входит в поставку Odoo; при необходимости установить «pip install lxml»."))
        options = options or {}
        self._check_move(move)

        sender_id, recipient_id, id_file = self._make_file_id(move, options)
        root = self._build_tree(move, options, id_file)

        errors = self._validate_xsd(root)
        if errors and not options.get("ignore_xsd_errors"):
            raise UserError(_(
                "УПД сформирован, но не прошёл проверку по схеме ФНС 5.03 — Диадок "
                "такой файл не примет.\n\n"
                "Обычная причина — незаполненные или некорректные реквизиты в счёте "
                "или карточках продавца/покупателя. Проверьте перечисленное ниже и "
                "повторите:\n\n%s") % "\n".join("• " + e for e in errors[:20]))

        xml_bytes = etree.tostring(
            root, encoding=ENCODING, xml_declaration=True, pretty_print=True)
        # Контроль: cp1251-байты должны корректно парситься обратно
        etree.fromstring(xml_bytes)
        return xml_bytes, id_file + ".xml", errors

    # ----------------------------------------------------------------- guards
    def _check_move(self, move):
        if move.move_type != "out_invoice":
            raise UserError(_(
                "УПД формируется только из счёта реализации (исходящий счёт "
                "покупателю). Документ «%s» — другого типа.\n\n"
                "Откройте нужный счёт в разделе Финансы → Покупатели → Реализации.")
                % move.display_name)
        if move.state != "posted":
            raise UserError(_(
                "Счёт «%s» ещё не проведён. УПД оформляется по проведённому счёту "
                "(чтобы номер и суммы были окончательными).\n\n"
                "Нажмите «Подтвердить» на счёте и повторите.") % move.name)
        cur = (move.currency_id.name or "").upper()
        if cur not in OKV_BY_CURRENCY:
            raise UserError(_(
                "Валюта счёта — %s, а текущая версия модуля формирует УПД только "
                "в рублях (RUB). Документы в другой валюте пока не поддерживаются.")
                % cur)
        partner = move.commercial_partner_id
        if not partner.vat:
            raise UserError(_(
                "У покупателя «%s» не указан ИНН — он обязателен для УПД.\n\n"
                "Откройте карточку контрагента и заполните поле «ИНН» "
                "(вкладка «Реквизиты»).") % partner.display_name)
        if not move.company_id.vat:
            raise UserError(_(
                "У вашей организации-продавца не указан ИНН — он обязателен для УПД.\n\n"
                "Заполните его в Настройки → Пользователи и компании → Компании."))

    def _check_basis_complete(self, move, name, number, date):
        """Основание передачи заполнено частично — формат такого не принимает."""
        missing = []
        if not name:
            missing.append(_("наименование документа"))
        if not number:
            missing.append(_("номер"))
        if not date:
            missing.append(_("дата"))
        if not missing:
            return
        raise UserError(_(
            "В основании передачи по реализации «%s» заполнено не всё: не "
            "хватает %s. Формат ФНС требует наименование, номер и дату "
            "документа-основания сразу — иначе Диадок файл не примет.\n\n"
            "Где поправить: откройте реализацию → вкладка «Прочая информация» "
            "→ блок «Основание передачи (УПД)». Обычно основание — счёт на "
            "оплату, по которому клиент платил. Если основания нет вовсе — "
            "очистите все три поля, тогда в УПД уйдёт признак «без документа-"
            "основания».") % (move.display_name, ", ".join(missing)))

    # ------------------------------------------------------------ реквизиты
    @api.model
    def _edi_requisites(self, record):
        """КПП и ОКПО записи res.partner или res.company: {"kpp": str, "okpo": str}.

        Единая точка чтения: ни один другой метод модуля не обращается к полям
        КПП/ОКПО напрямую. По каждому реквизиту перебираются поля из KPP_FIELDS /
        OKPO_FIELDS по порядку, берётся первое НЕПУСТОЕ среди существующих в
        модели (`_fields`); ни одного — пустая строка. Для компании сначала
        читаются поля самой res.company, затем её партнёр (partner_id). Наследник
        может переопределить метод, если реквизиты хранятся иначе.

        Своё поле x_edi_kpp читается, только если у модели нет внешнего поля
        КПП: там, где внешнее поле есть, своё на форме скрыто, и значение из
        невидимого поля в налоговый документ попадать не должно.
        """
        records = [record]
        if record._name == "res.company" and record.partner_id:
            records.append(record.partner_id)
        result = {}
        for key, names in (("kpp", KPP_FIELDS), ("okpo", OKPO_FIELDS)):
            result[key] = ""
            for rec in records:
                present = [n for n in names if n in rec._fields]
                if key == "kpp" and any(n != OWN_KPP_FIELD for n in present):
                    present = [n for n in present if n != OWN_KPP_FIELD]
                for name in present:
                    value = str(rec[name] or "").strip()
                    if value:
                        result[key] = value
                        break
                if result[key]:
                    break
        return result

    # --------------------------------------------------------------- file id
    def _make_file_id(self, move, options):
        company = move.company_id
        sender_id = (company.x_edi_sender_edo_id or "").strip()
        if not sender_id:
            raise UserError(_(
                "Не указан идентификатор вашего ящика ЭДО в Диадоке — без него "
                "нельзя сформировать корректное имя файла УПД.\n\n"
                "Это код вида «2BM-ИНН-КПП-...», его можно посмотреть в реквизитах "
                "ящика в Контур.Диадоке.\n\n"
                "Где указать: Настройки → Общие настройки → Бухгалтерский учёт → раздел «ЭДО Контур.Диадок "
                "(УПД 5.03)» → поле «Идентификатор ящика ЭДО (Диадок)»."))
        partner = move.commercial_partner_id
        recipient_id = (options.get("recipient_edo_id") or "").strip()
        if not recipient_id:
            # Заглушка для ручной загрузки: получатель выбирается в вебе Диадока.
            kpp = self._edi_requisites(partner)["kpp"]
            recipient_id = "2BM-%s-%s" % (partner.vat, kpp) if kpp else "2BM-%s" % partner.vat
        # Имя файла обмена ФНС допускает только латиницу/цифры/_/- — чистим ввод.
        sender_id = self._sanitize_id(sender_id)
        recipient_id = self._sanitize_id(recipient_id)
        date_part = fields.Date.context_today(self).strftime("%Y%m%d")
        guid = options.get("guid") or uuid.uuid4().hex
        id_file = "ON_NSCHFDOPPR_%s_%s_%s_%s" % (recipient_id, sender_id, date_part, guid)
        if len(id_file) > 255:
            raise UserError(_(
                "Имя файла УПД получилось слишком длинным (более 255 символов) — "
                "Диадок такой не примет.\n\n"
                "Сократите идентификаторы ящиков ЭДО: «Идентификатор ящика ЭДО» "
                "в настройках компании и/или поле «ID получателя в Диадоке» в окне "
                "формирования."))
        return sender_id, recipient_id, id_file

    @staticmethod
    def _sanitize_id(value):
        return re.sub(r"[^A-Za-z0-9_-]", "", value or "")

    # ----------------------------------------------------------------- tree
    def _build_tree(self, move, options, id_file):
        company = move.company_id
        E = etree.Element
        now = fields.Datetime.context_timestamp(self, fields.Datetime.now())

        vers_prog = "alphapi_edi_diadoc %s" % (
            get_manifest("alphapi_edi_diadoc").get("version") or "")
        root = E("Файл", ИдФайл=id_file, ВерсФорм=VERS_FORM, ВерсПрог=vers_prog)

        doc = E("Документ", КНД=KND, Функция=FUNKCIYA, ПоФактХЖ=PO_FAKT_HZ,
                НаимДокОпр=NAIM_DOK_OPR,
                ДатаИнфПр=now.strftime("%d.%m.%Y"),
                ВремИнфПр=now.strftime("%H.%M.%S"),
                НаимЭконСубСост=self._subj_name(company))
        root.append(doc)

        # --- СвСчФакт ---
        # Порядок элементов строго по XSD 5.03:
        #   [ИспрДок] → СвПрод → [ГрузОт] → [ГрузПолуч] → [СвПРД] → [ДокПодтвОтгрНом]
        #   → СвПокуп → ДенИзм → [ДопСвФХЖ1] → [ИнфПолФХЖ1]
        # ГрузОт/ГрузПолуч (строки 3/4) при оказании услуг не выводим — Диадок
        # печатает в этих строках прочерк.
        svf = E("СвСчФакт", НомерДок=move.name or "", ДатаДок=self._d(move.invoice_date))
        doc.append(svf)
        svf.append(self._party_node("СвПрод", company.partner_id, company,
                                    is_company_party=True))
        # Строка 5: К платёжно-расчётному документу (по авансам, полученным до счёта)
        for prd in self._payment_doc_nodes(move):
            svf.append(prd)
        # Строка 5а: документ об отгрузке — для УПД это сам документ (наим./№/дата)
        svf.append(E("ДокПодтвОтгрНом",
                     РеквНаимДок=NAIM_DOK_OPR,
                     РеквНомерДок=(move.name or "")[:255],
                     РеквДатаДок=self._d(move.invoice_date)))
        svf.append(self._party_node("СвПокуп", move.commercial_partner_id, None))
        okv_code, okv_name = OKV_BY_CURRENCY[(move.currency_id.name or "").upper()]
        svf.append(E("ДенИзм", КодОКВ=okv_code, НаимОКВ=okv_name, КурсВал="1.00"))
        # Дополнительные сведения ФХЖ (ДопСвФХЖ1) — по XSD сразу после ДенИзм,
        # не более одного элемента. Содержимое дают наследники через две точки
        # расширения: _build_dop_sv_fhzh (например, строка 5б — ссылки на
        # счета-фактуры на аванс) и _gov_contract_ident (строка 8, ниже).
        for node in self._build_dop_sv_fhzh(move):
            svf.append(node)
        # Строка 8: идентификатор госконтракта — атрибут ИдГосКон того же
        # ДопСвФХЖ1. Пустой идентификатор — узел не трогаем и не создаём.
        gos_kon = self._gov_contract_ident_checked(move)
        if gos_kon:
            dop = svf.find("ДопСвФХЖ1")
            if dop is None:
                dop = E("ДопСвФХЖ1")
                den_izm = svf.find("ДенИзм")
                svf.insert(svf.index(den_izm) + 1, dop)
            dop.set("ИдГосКон", gos_kon)

        # --- ТаблСчФакт ---
        tabl = E("ТаблСчФакт")
        doc.append(tabl)
        self._build_table(tabl, move)

        # --- СвПродПер (передача + подписант-как-лицо передачи) ---
        doc.append(self._build_transfer(move, options))

        # --- Подписант ---
        doc.append(self._build_signer(move, options))
        return root

    def _build_dop_sv_fhzh(self, move):
        """Хук: узлы ДопСвФХЖ1 для СвСчФакт. По умолчанию — пустой список.

        Возвращает список элементов lxml (по XSD — не больше одного ДопСвФХЖ1).
        Наследник, которому нужно дописать сведения, сначала зовёт super() и,
        если ДопСвФХЖ1 уже есть, дополняет его, а не создаёт второй.
        """
        return []

    def _gov_contract_ident(self, move):
        """Хук: идентификатор госконтракта для строки 8 (ДопСвФХЖ1/@ИдГосКон).
        По умолчанию — пустая строка.

        Точка расширения для наследников, у которых есть источник идентификатора
        (например, реестр договоров). Возвращает строку; пустая — атрибут не
        выводится и лишний ДопСвФХЖ1 не создаётся. Узел и атрибут ставит сам
        сборщик: найдёт ДопСвФХЖ1 среди узлов _build_dop_sv_fhzh или создаст
        его сразу после ДенИзм, а длину сверит с XSD (_gov_contract_ident_checked).
        """
        return ""

    def _gov_contract_ident_checked(self, move):
        """Идентификатор строки 8 из хука, сверенный с ограничением XSD 5.03.

        Длина атрибута ИдГосКон по схеме — от 20 до 25 символов. Обрезать
        длинный и дополнять короткий нельзя: в налоговом документе окажется
        чужой идентификатор (у текста «№ … от <дата>» обрезка срезала бы дату).
        Поэтому значение вне границ останавливает выгрузку с объяснением, где
        поправить, — так же, как незаполненные реквизиты основания.
        """
        ident = " ".join((self._gov_contract_ident(move) or "").split())
        if not ident:
            return ""
        if GOS_KON_MIN_LEN <= len(ident) <= GOS_KON_MAX_LEN:
            return ident
        raise UserError(_(
            "Идентификатор государственного контракта для строки 8 по реализации "
            "«%(move)s» — «%(ident)s» (%(length)s симв.). Формат ФНС 5.03 "
            "(атрибут ИдГосКон) принимает от %(min)s до %(max)s символов — Диадок "
            "такой файл не примет.\n\n"
            "Что делать: проверьте идентификатор в документе-источнике "
            "(обычно — договор с заказчиком): укажите идентификатор госконтракта "
            "из договора. Если строку 8 для этого покупателя заполнять не нужно — "
            "уберите идентификатор в источнике, тогда строка 8 уйдёт пустой.") % {
                "move": move.display_name, "ident": ident, "length": len(ident),
                "min": GOS_KON_MIN_LEN, "max": GOS_KON_MAX_LEN,
        })

    def _subj_name(self, company):
        return "%s, ИНН/КПП %s/%s" % (
            company.partner_id.name or company.name, company.vat or "",
            self._edi_requisites(company)["kpp"])

    # ------------------------------------------------------ платёжно-расчётный
    def _payment_doc_nodes(self, move):
        """Строка 5 УПД (СвПРД): по авансам, полученным ДО даты счёта.

        Строка 5 счёта-фактуры заполняется только при предоплате: берём
        сопоставленные с этим счётом входящие платежи с датой не позже даты
        счёта. Для каждого — отдельный элемент СвПРД (в формате допускается
        несколько). Оплата, пришедшая после счёта, авансом не является и в
        строку 5 не попадает (там остаётся прочерк).

        Сам отбор — account.move._edi_upd_advance_payments(): тот же метод зовёт
        печатная форма УПД, поэтому бумага и XML показывают одни и те же платежи.

        Номер платёжного поручения плательщика (атрибут НомерПРД) берём из поля
        платежа x_edi_payment_doc_number. Если оно не заполнено — НомерПРД не
        выводим (в строке 5 остаются дата и сумма, номер бухгалтер дозаполнит на
        платеже): ставить в налоговый документ внутренний номер платежа Odoo,
        который не совпадает с реальным № ПП клиента, нельзя.

        Ограничение: видны только авансы, оформленные как account.payment; аванс,
        сматченный со счётом напрямую строкой выписки (без платежа), в строку 5
        не попадёт.
        """
        E = etree.Element
        nodes = []
        for pay in move._edi_upd_advance_payments():
            pay_date = fields.Date.to_date(pay.date) if pay.date else None
            number = (pay.x_edi_payment_doc_number or "").strip()
            attrs = {}
            if number:
                attrs["НомерПРД"] = number[:30]
            if pay_date:
                attrs["ДатаПРД"] = pay_date.strftime("%d.%m.%Y")
            attrs["СуммаПРД"] = self._money(pay.amount)
            nodes.append(E("СвПРД", **attrs))
        return nodes

    def _reconciled_inbound_payments(self, move):
        """Входящие платежи, сопоставленные со счётом. Основной путь — штатный
        помощник account.move; при его отсутствии — обход сопоставленных
        проводок по дебиторскому счёту."""
        Payment = self.env["account.payment"]
        payments = Payment
        if hasattr(move, "_get_reconciled_payments"):
            try:
                payments = move._get_reconciled_payments()
            except Exception:  # pragma: no cover
                _logger.exception("alphapi_edi_diadoc: _get_reconciled_payments упал")
                payments = Payment
        if not payments:
            recv = move.line_ids.filtered(
                lambda l: l.account_id.account_type == "asset_receivable")
            partials = recv.mapped("matched_credit_ids") + recv.mapped("matched_debit_ids")
            counter_amls = (partials.mapped("credit_move_id")
                            + partials.mapped("debit_move_id")) - recv
            pay_moves = counter_amls.mapped("move_id")
            if pay_moves:
                payments = Payment.search([("move_id", "in", pay_moves.ids)])
        return payments.filtered(lambda p: p.payment_type == "inbound")

    # --------------------------------------------------------------- parties
    def _party_node(self, tag, partner, company, is_company_party=False):
        """СвПрод / СвПокуп. Реквизиты — из res.partner/res.company, без хардкода."""
        E = etree.Element
        node = E(tag)
        own = bool(is_company_party and company)
        main = company if own else partner.commercial_partner_id
        okpo = (self._edi_requisites(main)["okpo"]
                or self._edi_requisites(partner)["okpo"])
        if okpo:
            node.set("ОКПО", okpo)
        idsv = E("ИдСв")
        node.append(idsv)
        vat = (company.vat if own else partner.vat) or ""
        kpp = self._edi_requisites(company if own else partner)["kpp"]
        name = (company.partner_id.name or company.name) if own else partner.name
        if len(vat) == 12:
            # ИНН из 12 цифр — индивидуальный предприниматель: ветка СвИП
            # (ИННФЛ + ФИО), КПП у ИП не бывает, даже если вписан в карточку.
            ip = E("СвИП", ИННФЛ=vat)
            ip.append(self._fio_el(self._split_ip_fio(name)))
            idsv.append(ip)
        else:
            if not kpp and re.fullmatch(r"\d{10}", vat):
                # По XSD КПП необязателен, но если задан — ровно 9 знаков; у
                # юрлица он есть всегда. Пустое значение не опускаем молча
                # (налоговый документ) и не отдаём lxml: останавливаем выгрузку.
                if own:
                    where = _(
                        "Где указать: Настройки → Пользователи и компании → "
                        "Компании → ваша организация, поле «КПП»; если такого "
                        "поля в карточке компании нет — в карточке контрагента "
                        "вашей организации (Контакты).")
                    who = _("у вашей организации-продавца «%s»") % (name or "")
                else:
                    where = _(
                        "Где указать: карточка контрагента (Контакты), поле «КПП».")
                    who = _("у контрагента «%s»") % (name or "")
                raise UserError(_(
                    "Не указан КПП %(who)s (ИНН %(vat)s) — для организации он "
                    "обязателен в УПД, Диадок файл без него не примет.\n\n"
                    "%(where)s\n\n"
                    "Если это индивидуальный предприниматель, ИНН должен быть из "
                    "12 цифр (у ИП КПП нет) — проверьте ИНН.") % {
                        "who": who, "vat": vat, "where": where})
            ul = E("СвЮЛУч", НаимОрг=name or "", ИННЮЛ=vat, КПП=kpp)
            idsv.append(ul)
        # Адрес — свободным текстом (АдрИнф), сборка из полей Odoo
        src = company.partner_id if (is_company_party and company) else partner
        node.append(self._addr_node(src))
        return node

    def _addr_node(self, partner):
        E = etree.Element
        adres = E("Адрес")
        state_name = (partner.state_id.name or "").split(" (")[0]  # убрать суффикс "(RU)"
        parts = [partner.zip, state_name, partner.city,
                 partner.street, partner.street2]
        text = ", ".join(p for p in parts if p) or (partner.country_id.name or "")
        country = partner.country_id
        adres.append(E("АдрИнф", КодСтр=(country.l10n_ru_code if hasattr(country, "l10n_ru_code") else None) or "643",
                       НаимСтран=(country.name or "РОССИЯ"), АдрТекст=text[:1000]))
        return adres

    # ----------------------------------------------------------------- table
    def _build_table(self, tabl, move):
        E = etree.Element
        lines = move.invoice_line_ids.filtered(lambda l: l.display_type == "product")
        if not lines:
            raise UserError(_(
                "В счёте «%s» нет ни одной товарной строки (есть только разделы/"
                "примечания), поэтому в УПД нечего включить.\n\n"
                "Добавьте в счёт строки с товарами или услугами и повторите.")
                % move.name)
        n = 0
        for line in lines:
            n += 1
            rate_text = self._vat_text(line)
            net = self._money(line.price_subtotal)
            gross = self._money(line.price_total)
            tax_sum = self._money(line.price_total - line.price_subtotal)
            attrs = {"НомСтр": str(n), "НаимТов": line.name or "",
                     "СтТовБезНДС": net, "НалСт": rate_text, "СтТовУчНал": gross}
            uom = line.product_uom_id
            okei = (uom.x_okei_code or "").strip() if uom else ""
            if okei:  # товарная строка — добавляем единицу/количество/цену
                attrs["ОКЕИ_Тов"] = okei
                attrs["НаимЕдИзм"] = uom.name or ""
                attrs["КолТов"] = self._qty(line.quantity)
                attrs["ЦенаТов"] = self._money(
                    line.price_subtotal / line.quantity if line.quantity else 0.0)
            tov = E("СведТов", **attrs)
            akciz = E("Акциз"); akciz.append(self._text_el("БезАкциз", "без акциза"))
            tov.append(akciz)
            sn = E("СумНал")
            if rate_text == "без НДС":
                sn.append(self._text_el("БезНДС", "без НДС"))
            else:
                sn.append(self._text_el("СумНал", tax_sum))
            tov.append(sn)
            tabl.append(tov)
        # ВсегоОпл
        total_attrs = {"СтТовБезНДСВсего": self._money(move.amount_untaxed),
                       "СтТовУчНалВсего": self._money(move.amount_total)}
        vsego = E("ВсегоОпл", **total_attrs)
        snv = E("СумНалВсего")
        if self._money(move.amount_tax) == "0.00":
            snv.append(self._text_el("БезНДС", "без НДС"))
        else:
            snv.append(self._text_el("СумНал", self._money(move.amount_tax)))
        vsego.append(snv)
        tabl.append(vsego)

    def _vat_text(self, line):
        taxes = line.tax_ids.filtered(lambda t: t.amount_type == "percent")
        if not taxes:
            return "без НДС"
        amount = taxes[0].amount
        return VAT_RATE_TEXT.get(float(amount), "без НДС")

    # -------------------------------------------------------------- transfer
    def _build_transfer(self, move, options=None):
        E = etree.Element
        ICP = self.env["ir.config_parameter"].sudo()
        oper_content = ICP.get_param("alphapi_edi_diadoc.oper_content",
                                     "Услуги оказаны в полном объеме")
        oper_type = ICP.get_param("alphapi_edi_diadoc.oper_type", "Продажа")
        spp = E("СвПродПер")
        per = E("СвПер", СодОпер=oper_content, ВидОпер=oper_type,
                ДатаПер=self._d(move.invoice_date))
        spp.append(per)
        # Основание передачи (графа [8] печатной формы): реквизиты документа,
        # по которому шла отгрузка — как правило, счёта на оплату. Берём три
        # поля реализации: наименование, номер, дату (по XSD все три
        # обязательны, передать основание без номера или без даты нельзя).
        # Поля пустые — по формату есть штатный признак «без документа-
        # основания», выдумывать основание не нужно.
        basis_name = (move.x_edi_basis_doc_name or "").strip()
        basis_number = (move.x_edi_basis_doc_number or "").strip()
        basis_date = move.x_edi_basis_doc_date
        if basis_name or basis_number or basis_date:
            self._check_basis_complete(move, basis_name, basis_number, basis_date)
            per.append(E("ОснПер", РеквНаимДок=basis_name[:255],
                         РеквНомерДок=basis_number[:255],
                         РеквДатаДок=self._d(basis_date)))
        else:
            per.append(self._text_el("БезДокОснПер", "1"))
        # Лицо передачи — работник организации-продавца (ФИО + должность, без ИННФЛ)
        signer = self._resolve_signer(move, options)
        slp = E("СвЛицПер")
        rab = E("РабОргПрод", Должность=signer["position"])
        rab.append(self._fio_el(signer["fio"]))
        slp.append(rab)
        per.append(slp)
        return spp

    # ---------------------------------------------------------------- signer
    def _build_signer(self, move, options=None):
        E = etree.Element
        signer = self._resolve_signer(move, options)
        node = E("Подписант", Должн=signer["position"],
                 СпосПодтПолном=signer["auth_mode"])
        node.append(self._fio_el(signer["fio"]))
        return node

    def _resolve_signer(self, move, options=None):
        """Подписант: 1) переопределение из визарда; 2) поле модуля на компании;
        3) мост к стороннему механизму уполномоченных лиц; иначе ошибка."""
        options = options or {}
        company = move.company_id
        auth_mode = company.x_edi_signer_auth_mode or "1"

        # 1) переопределение из визарда
        if options.get("signer_partner_id"):
            partner = self.env["res.partner"].browse(options["signer_partner_id"])
            position = (options.get("signer_position") or partner.function or "").strip()
            if not position:
                raise UserError(_(
                    "Не указана должность подписанта «%s» — она обязательна в УПД "
                    "(например, «Генеральный директор»).\n\n"
                    "Заполните должность в карточке контакта (поле «Должность») "
                    "или в Настройки → Общие настройки → Бухгалтерский учёт → «ЭДО Контур.Диадок» → поле "
                    "«Должность подписанта».") % partner.display_name)
            return {"fio": self._split_fio(partner.name), "position": position,
                    "auth_mode": auth_mode}

        partner = company.x_edi_signer_partner_id
        position = (company.x_edi_signer_position or "").strip()

        if not partner and "res.company.authorized.person" in self.env:
            ap = self._external_authorized_person(company)
            if ap:
                partner = ap.partner_id
                position = position or ap.function or (
                    ap.person_role_id.name if ap.person_role_id else "")
        if not partner:
            raise UserError(_(
                "Не указано, кто подписывает УПД от лица продавца — это обязательный "
                "реквизит документа.\n\n"
                "Где указать: Настройки → Общие настройки → Бухгалтерский учёт → раздел «ЭДО Контур.Диадок "
                "(УПД 5.03)» → поле «Подписант». Выберите контакт, у которого имя "
                "записано как «Фамилия Имя [Отчество]».\n\n"
                "Если в базе настроены уполномоченные лица для отчёта УПД, "
                "подписант подтянется из них — проверьте эту настройку."))
        if not position:
            position = (partner.function or "").strip()
        if not position:
            raise UserError(_("Не указана должность подписанта «%s».") % partner.display_name)
        return {"fio": self._split_fio(partner.name), "position": position,
                "auth_mode": auth_mode}

    def _external_authorized_person(self, company):
        """Мягкий мост: уполномоченное лицо из стороннего механизма (модель
        res.company.authorized.person) для отчёта УПД, без жёсткой зависимости."""
        Model = self.env["res.company.authorized.person"].sudo()
        persons = Model.search([("company_id", "=", company.id)])
        # сначала — привязанные к отчёту УПД
        for ap in persons:
            rep = ap.report_id
            rname = (rep.name or "") if rep else ""
            if "упд" in rname.lower() or "передаточ" in rname.lower():
                return ap
        # затем — роль «директор»
        for ap in persons:
            role = (ap.person_role_id.name or "") if ap.person_role_id else ""
            if "директор" in role.lower():
                return ap
        return persons[:1] or False

    # --------------------------------------------------------------- helpers
    def _split_ip_fio(self, name):
        """ФИО предпринимателя из названия карточки контрагента: срезаем
        префикс «ИП» / «Индивидуальный предприниматель», остальное — «Фамилия
        Имя [Отчество]» (УПД хранит ФИО ИП раздельно, поля НаимОрг у ИП нет)."""
        clean = (name or "").replace("\xa0", " ").strip()
        low = clean.lower()
        for prefix in ("индивидуальный предприниматель ", "ип "):
            if low.startswith(prefix):
                clean = clean[len(prefix):].strip()
                break
        tokens = clean.split()
        if len(tokens) < 2 or not all(t.replace("-", "").isalpha() for t in tokens[:2]):
            raise UserError(_(
                "Не получилось разобрать ФИО предпринимателя из названия "
                "карточки «%s»: УПД хранит фамилию, имя и отчество ИП "
                "раздельно.\n\n"
                "Назовите карточку контрагента «ИП Фамилия Имя Отчество» "
                "(отчество — при наличии) и повторите. Если это организация — "
                "проверьте ИНН в карточке: у юрлиц он из 10 цифр.") % name)
        return (tokens[0], tokens[1], tokens[2] if len(tokens) >= 3 else None)

    def _split_fio(self, name):
        tokens = (name or "").replace("\xa0", " ").split()
        if len(tokens) < 2:
            raise UserError(_(
                "Имя подписанта «%s» нужно записать как «Фамилия Имя» (отчество — "
                "при наличии): УПД хранит ФИО раздельно.\n\n"
                "Поправьте имя в карточке контакта-подписанта и повторите.") % name)
        fam, im = tokens[0], tokens[1]
        otch = tokens[2] if len(tokens) >= 3 else None
        return (fam, im, otch)

    def _fio_el(self, fio):
        E = etree.Element
        fam, im, otch = fio
        el = E("ФИО", Фамилия=fam, Имя=im)
        if otch:
            el.set("Отчество", otch)
        return el

    def _text_el(self, tag, text):
        el = etree.Element(tag)
        el.text = text
        return el

    def _money(self, val):
        return "{:.2f}".format(round(val or 0.0, 2))

    def _qty(self, val):
        # количество: до 11 знаков дробной части по формату; убираем хвостовые нули
        s = "{:.11f}".format(val or 0.0).rstrip("0").rstrip(".")
        return s or "0"

    def _d(self, date_val):
        if not date_val:
            raise UserError(_(
                "У счёта не заполнена дата — она обязательна для УПД.\n\n"
                "Укажите «Дату счёта» в самом документе и повторите."))
        return fields.Date.to_date(date_val).strftime("%d.%m.%Y")

    # --------------------------------------------------------------- xsd
    def _validate_xsd(self, root):
        path = get_module_resource("alphapi_edi_diadoc", "data", "schemas", XSD_FILENAME)
        if not path:
            msg = _("XSD-схема %s не найдена в модуле — валидация пропущена.") % XSD_FILENAME
            _logger.warning(msg)
            return [msg]
        schema = etree.XMLSchema(etree.parse(path))
        if schema.validate(root):
            return []
        return ["%s (строка %s)" % (e.message, e.line) for e in schema.error_log]
