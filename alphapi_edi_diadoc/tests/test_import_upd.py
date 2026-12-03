# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""Тесты Фазы 2 (импорт входящих УПД 5.03): парсер + дедуп + разнесение по
правилу/fallback-счёту + таблица предпросмотра со своим счётом на каждый файл
(16.0.3.0.0). Не просто smoke — логика создаёт account.move (ДАННЫЕ), поэтому
по тестовой политике нужны тесты бизнес-логики, а не только «установился»."""
import base64
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from .common import ensure_accounting, kpp_vals

# Синтетические реквизиты: реальный ИНН брать нельзя — на боевой базе он уже
# стоит на нескольких карточках, и поиск контрагента вернёт «несколько
# кандидатов» вместо созданного тестом продавца.
# ИНН с верной контрольной цифрой: на базах со сторонней проверкой ИНН карточку
# с неверной цифрой отбивают, и без этого setUpClass падает (так было до 16.0.3.5.0).
SELLER_VAT = "9999999719"
SELLER_KPP = "770001001"
BUYER_VAT = "9999999726"
# ИНН физлица (ИП) — 12 цифр, синтетический по тем же соображениям.
IP_SELLER_VAT = "999999971095"
ID_FILE = "ON_NSCHFDOPPR_TEST_TEST_20260717_abc123"


def _upd_xml(number="321", date="30.04.2026", seller_vat=SELLER_VAT,
             seller_kpp=SELLER_KPP, buyer_vat=BUYER_VAT, id_file=ID_FILE,
             line_name="Услуга тестовая", net="326.75", gross="343.09",
             total_gross=None, function="СЧФДОП", vers_form="5.03",
             seller_block=None):
    """Минимальный синтетический УПД 5.03 — только элементы, которые читает
    edi.diadoc.parser (адрес/подписант/передача парсеру не нужны).
    total_gross по умолчанию = gross строки (сходится); передайте отдельное
    значение, чтобы смоделировать расхождение итогов. seller_block — готовое
    содержимое ИдСв продавца (для веток СвИП/СвФЛУч вместо СвЮЛУч)."""
    total_gross = total_gross if total_gross is not None else gross
    seller_block = seller_block or (
        '<СвЮЛУч НаимОрг="ООО Тест Продавец" '
        'ИННЮЛ="%s" КПП="%s"/>' % (seller_vat, seller_kpp))
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Файл ИдФайл="{id_file}" ВерсФорм="{vers_form}">'
        '<Документ КНД="1115131" Функция="{function}">'
        '<СвСчФакт НомерДок="{number}" ДатаДок="{date}">'
        '<СвПрод><ИдСв>{seller_block}</ИдСв></СвПрод>'
        '<СвПокуп><ИдСв><СвЮЛУч НаимОрг="Покупатель" '
        'ИННЮЛ="{buyer_vat}" КПП="999901001"/></ИдСв></СвПокуп>'
        '</СвСчФакт>'
        '<ТаблСчФакт>'
        '<СведТов НомСтр="1" НаимТов="{line_name}" СтТовБезНДС="{net}" '
        'НалСт="5%" СтТовУчНал="{gross}"/>'
        '<ВсегоОпл СтТовБезНДСВсего="{net}" СтТовУчНалВсего="{total_gross}"/>'
        '</ТаблСчФакт>'
        '</Документ>'
        '</Файл>'
    ).format(id_file=id_file, vers_form=vers_form, function=function,
             number=number, date=date, seller_block=seller_block,
             buyer_vat=buyer_vat, line_name=line_name, net=net, gross=gross,
             total_gross=total_gross)
    return xml.encode("utf-8")


IP_SELLER_BLOCK = (
    '<СвИП ИННФЛ="%s" ОГРНИП="999990000000001">'
    '<ФИО Фамилия="Тестов" Имя="Тест" Отчество="Тестович"/></СвИП>'
    % IP_SELLER_VAT)


@tagged("post_install", "-at_install")
class TestUpdImport(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        # Фиксируем ИНН нашей компании — тест не должен зависеть от того, что
        # (не) заполнено в демо-данных базы, на которой он вдруг запустится.
        cls.company.write({"vat": BUYER_VAT})
        # Чистая база: нет счетов дебиторки/кредиторки — создаём минимум.
        ensure_accounting(cls.env, cls.company)
        cls.seller = cls.env["res.partner"].create(dict({
            "name": "ООО Тест Продавец", "is_company": True,
            "vat": SELLER_VAT,
        }, **kpp_vals(cls.env, SELLER_KPP)))
        cls.journal = cls.env["account.journal"].search(
            [("type", "=", "purchase"), ("company_id", "=", cls.company.id)], limit=1)
        if not cls.journal:
            cls.journal = cls.env["account.journal"].create({
                "name": "Тестовый журнал закупок", "type": "purchase", "code": "TPUR",
            })
        cls.fallback_account = cls.env["account.account"].search(
            [("company_id", "=", cls.company.id),
             ("account_type", "in", ("expense", "expense_direct_cost"))], limit=1)
        if not cls.fallback_account:
            cls.fallback_account = cls.env["account.account"].create({
                "name": "Тестовый счёт расходов", "code": "TEST26",
                "account_type": "expense_direct_cost", "company_id": cls.company.id,
            })
        cls.env["ir.config_parameter"].sudo().set_param("alphapi_edi_diadoc.enabled", "1")

    def _make_wizard(self, xml_bytes, filename="upd.xml"):
        attachment = self.env["ir.attachment"].create({
            "name": filename, "datas": base64.b64encode(xml_bytes),
        })
        return self.env["edi.diadoc.import.wizard"].create({
            "attachment_ids": [(6, 0, [attachment.id])],
            "journal_id": self.journal.id,
            "fallback_account_id": self.fallback_account.id,
        })

    def _no_default_fallback(self):
        """Запасного счёта нет. На копии боевой базы есть 90.02, и мастер
        подставил бы его вместо пустого поля — сценарий «счёта нет» иначе не
        воспроизвести."""
        wizard_cls = type(self.env["edi.diadoc.import.wizard"])
        return patch.object(wizard_cls, "_default_fallback_account",
                            lambda self: self.env["account.account"])

    # ------------------------------------------------------------ парсер
    def test_parse_upd_xml_basic(self):
        parsed = self.env["edi.diadoc.parser"].parse_upd_xml(_upd_xml())
        self.assertEqual(parsed["number"], "321")
        self.assertEqual(parsed["seller"]["vat"], SELLER_VAT)
        self.assertEqual(len(parsed["lines"]), 1)
        self.assertAlmostEqual(parsed["total_amount"], 343.09)
        self.assertEqual(parsed["function"], "СЧФДОП")
        self.assertEqual(parsed["lines"][0]["quantity"], 1.0)  # нет КолТов — услуга

    def test_parse_upd_xml_ip_seller(self):
        """Продавец-ИП (ветка СвИП): в РФ ИП — полноправный участник ЭДО,
        его УПД разбираются наравне с документами организаций."""
        parsed = self.env["edi.diadoc.parser"].parse_upd_xml(
            _upd_xml(seller_block=IP_SELLER_BLOCK))
        self.assertEqual(parsed["seller"]["name"], "ИП Тестов Тест Тестович")
        self.assertEqual(parsed["seller"]["vat"], IP_SELLER_VAT)
        self.assertEqual(parsed["seller"]["kpp"], "")

    def test_parse_rejects_fl_seller_with_branch_name(self):
        """Физлицо без статуса ИП (СвФЛУч) — по-прежнему вне объёма, но ошибка
        называет фактическую ветку, а не врёт «только юрлица»."""
        fl_block = ('<СвФЛУч ИННФЛ="%s"><ФИО Фамилия="Тестов" Имя="Тест"/>'
                    '</СвФЛУч>' % IP_SELLER_VAT)
        with self.assertRaises(UserError) as err:
            self.env["edi.diadoc.parser"].parse_upd_xml(
                _upd_xml(seller_block=fl_block))
        self.assertIn("СвФЛУч", str(err.exception))

    def test_parse_rejects_unsupported_version(self):
        with self.assertRaises(UserError):
            self.env["edi.diadoc.parser"].parse_upd_xml(_upd_xml(vers_form="5.02"))

    def test_parse_rejects_unbalanced_totals(self):
        with self.assertRaises(UserError):
            self.env["edi.diadoc.parser"].parse_upd_xml(_upd_xml(total_gross="999.99"))

    # ---------------------------------------------------- предпросмотр + импорт
    def test_preview_builds_one_ok_line(self):
        wiz = self._make_wizard(_upd_xml())
        wiz.action_preview()
        self.assertEqual(wiz.state, "previewed")
        self.assertEqual(len(wiz.line_ids), 1)
        line = wiz.line_ids
        self.assertEqual(line.status, "ok")
        self.assertEqual(line.doc_number, "321")
        self.assertEqual(line.partner_id, self.seller)
        self.assertEqual(line.fallback_count, 1)
        # Дефолтный счёт визарда подставился построчно.
        self.assertEqual(line.account_id, self.fallback_account)
        # В базу на предпросмотре ничего не записано.
        move = self.env["account.move"].search([("edi_upd_file_id", "=", ID_FILE)])
        self.assertFalse(move)

    def test_preview_and_import_ip_seller(self):
        """Сквозной путь для документа от ИП: предпросмотр находит карточку
        по 12-значному ИНН (уточнения по КПП нет и не нужно), импорт создаёт
        черновик поступления на ИП."""
        ip_partner = self.env["res.partner"].create({
            "name": "ИП Тестов Тест Тестович", "is_company": True,
            "vat": IP_SELLER_VAT,
        })
        wiz = self._make_wizard(_upd_xml(seller_block=IP_SELLER_BLOCK,
                                         id_file=ID_FILE + "_ip"))
        wiz.action_preview()
        line = wiz.line_ids
        self.assertEqual(line.status, "ok")
        self.assertEqual(line.partner_id, ip_partner)

        wiz.action_import()
        move = self.env["account.move"].search(
            [("edi_upd_file_id", "=", ID_FILE + "_ip")])
        self.assertEqual(len(move), 1)
        self.assertEqual(move.partner_id, ip_partner)

    def test_preview_marks_error_when_no_account(self):
        """Строка без правила и без счёта — сразу «Ошибка», а не ложное
        обещание «К импорту»: импорт такой строки всё равно не пройдёт."""
        wiz = self._make_wizard(_upd_xml())
        wiz.fallback_account_id = False
        with self._no_default_fallback():
            wiz.action_preview()
        line = wiz.line_ids
        self.assertEqual(line.fallback_count, 1)
        self.assertEqual(line.status, "error")
        self.assertIn("Счёт для строк без правила", line.message)

    def test_import_retries_error_line_after_fix(self):
        """Строку, упавшую в ошибку, можно доимпортировать после правки счёта —
        без повторной загрузки файлов. Визард при этом остаётся в предпросмотре."""
        wiz = self._make_wizard(_upd_xml())
        wiz.fallback_account_id = False
        with self._no_default_fallback():
            wiz.action_preview()
            self.assertEqual(wiz.line_ids.status, "error")
            wiz.action_import()
        self.assertEqual(wiz.state, "previewed")   # не «Импортировано»
        self.assertEqual(wiz.line_ids.status, "error")
        self.assertFalse(self.env["account.move"].search(
            [("edi_upd_file_id", "=", ID_FILE)]))

        wiz.line_ids.account_id = self.fallback_account
        wiz.action_import()
        self.assertEqual(wiz.line_ids.status, "done")
        self.assertEqual(wiz.state, "imported")
        self.assertEqual(len(self.env["account.move"].search(
            [("edi_upd_file_id", "=", ID_FILE)])), 1)

    def test_import_creates_draft_move(self):
        wiz = self._make_wizard(_upd_xml())
        wiz.action_preview()
        wiz.action_import()
        self.assertEqual(wiz.state, "imported")
        line = wiz.line_ids
        self.assertEqual(line.status, "done")

        move = self.env["account.move"].search([("edi_upd_file_id", "=", ID_FILE)])
        self.assertEqual(len(move), 1)
        self.assertEqual(move.state, "draft")
        self.assertEqual(move.move_type, "in_invoice")
        self.assertEqual(move.partner_id, self.seller)
        self.assertIn("УПД №321 от 2026-04-30", move.ref)
        self.assertAlmostEqual(move.amount_total, 343.09, places=2)
        self.assertEqual(len(move.invoice_line_ids), 1)
        self.assertEqual(move.invoice_line_ids.account_id, self.fallback_account)
        self.assertEqual(line.move_id, move)

    def test_import_dedup_skips_second_import(self):
        wiz1 = self._make_wizard(_upd_xml())
        wiz1.action_preview()
        wiz1.action_import()
        moves = self.env["account.move"].search([("edi_upd_file_id", "=", ID_FILE)])
        self.assertEqual(len(moves), 1)

        wiz2 = self._make_wizard(_upd_xml())
        wiz2.action_preview()
        line2 = wiz2.line_ids
        self.assertEqual(line2.status, "skip")
        self.assertIn("Пропущено", line2.message)
        # Нет ни одной строки «к импорту» — «Импортировать» отказывает,
        # второй документ не создаётся.
        with self.assertRaises(UserError):
            wiz2.action_import()
        moves = self.env["account.move"].search([("edi_upd_file_id", "=", ID_FILE)])
        self.assertEqual(len(moves), 1)

    def test_line_account_id_kept_across_re_preview(self):
        """Пользователь поменял счёт файла на предпросмотре — повторный
        «Обновить предпросмотр» не должен затирать его дефолтом."""
        wiz = self._make_wizard(_upd_xml())
        wiz.action_preview()
        other_account = self.env["account.account"].create({
            "name": "Другой тестовый счёт", "code": "TEST9099",
            "account_type": "expense_direct_cost", "company_id": self.company.id,
        })
        wiz.line_ids.account_id = other_account

        wiz.action_preview()
        self.assertEqual(len(wiz.line_ids), 1)
        self.assertEqual(wiz.line_ids.account_id, other_account)

    # -------------------------------------------------------- журнал/счёт по умолчанию
    def test_journal_count_reflects_purchase_journals(self):
        wiz = self._make_wizard(_upd_xml())
        expected = self.env["account.journal"].search_count([("type", "=", "purchase")])
        self.assertEqual(wiz.journal_count, expected)

    def test_default_fallback_account_prefers_company_setting(self):
        account_9002 = self.env["account.account"].create({
            "name": "Тестовый счёт 90.02", "code": "TEST9002",
            "account_type": "expense_direct_cost", "company_id": self.company.id,
        })
        self.company.x_edi_import_fallback_account_id = account_9002
        default = self.env["edi.diadoc.import.wizard"]._default_fallback_account()
        self.assertEqual(default, account_9002)

    # -------------------------------------------------------- выгрузка: ИП
    def test_builder_party_node_ip_buyer(self):
        """Покупатель-ИП в исходящем УПД: ветка СвИП (ИННФЛ + ФИО раздельно),
        КПП не выводится — у предпринимателя его не бывает."""
        ip_partner = self.env["res.partner"].create({
            "name": "ИП Тестов Тест Тестович", "is_company": True,
            "vat": IP_SELLER_VAT,
        })
        node = self.env["edi.diadoc.builder"]._party_node(
            "СвПокуп", ip_partner, None)
        ip = node.find("ИдСв/СвИП")
        self.assertIsNotNone(ip)
        self.assertEqual(ip.get("ИННФЛ"), IP_SELLER_VAT)
        fio = ip.find("ФИО")
        self.assertEqual(fio.get("Фамилия"), "Тестов")
        self.assertEqual(fio.get("Имя"), "Тест")
        self.assertEqual(fio.get("Отчество"), "Тестович")
        self.assertIsNone(node.find("ИдСв/СвЮЛУч"))

    def test_builder_split_ip_fio(self):
        builder = self.env["edi.diadoc.builder"]
        self.assertEqual(builder._split_ip_fio("ИП Тестов Тест Тестович"),
                         ("Тестов", "Тест", "Тестович"))
        self.assertEqual(
            builder._split_ip_fio("Индивидуальный предприниматель Тестов Тест"),
            ("Тестов", "Тест", None))
        # Без префикса «ИП» тоже разбирается, регистр префикса не важен.
        self.assertEqual(builder._split_ip_fio("ип Тестов-Ф Тест"),
                         ("Тестов-Ф", "Тест", None))
        # Инициалы вместо имени — понятная ошибка, а не кривой XML в налоговую.
        with self.assertRaises(UserError):
            builder._split_ip_fio("ИП Тестов Т.Т.")
        with self.assertRaises(UserError):
            builder._split_ip_fio("ИП Тестов")

    # -------------------------------------------------------- правило разнесения
    def test_import_rule_find_product(self):
        product = self.env["product.product"].create({"name": "Авиабилет тестовый"})
        self.env["edi.diadoc.import.rule"].create({
            "keyword": "авиабилет", "product_id": product.id, "sequence": 1,
        })
        found = self.env["edi.diadoc.import.rule"].find_product("Авиабилет Москва-Ташкент")
        self.assertEqual(found, product)
        not_found = self.env["edi.diadoc.import.rule"].find_product("Гостиница")
        self.assertFalse(not_found)
