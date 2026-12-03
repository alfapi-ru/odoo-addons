# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""КПП и ОКПО контрагента/компании (16.0.3.7.0): единая точка чтения
edi.diadoc.builder._edi_requisites, собственное поле res.partner.x_edi_kpp и
остановка выгрузки, если у юрлица КПП пуст.

Тест бизнес-логики: КПП уходит в налоговый документ, а пустой КПП у юрлица
раньше давал техническую ошибку схемы. Тесты не зависят от базы: чистая Odoo 16
(поля КПП нет, работает x_edi_kpp) и стенд с копией рабочей базы (есть внешнее
поле КПП) проходят одни и те же проверки, без условных пропусков.
"""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from .common import (
    clear_kpp, ensure_accounting, inn10, kpp_vals, new_journal,
    prepare_rub_company, setup_edo,
)

try:
    from lxml import etree
except ImportError:  # pragma: no cover
    etree = None

EXTERNAL_KPP = ("iec", "kpp")
IP_VAT = "999999971095"  # ИНН физлица (ИП), синтетический
ADDRESS = {
    "zip": "620000", "city": "Екатеринбург", "street": "ул. Тестовая, 9",
}


@tagged("post_install", "-at_install")
class TestEdiRequisites(TransactionCase):
    """Чтение реквизитов и проверка пустого КПП — на уровне билдера."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.builder = cls.env["edi.diadoc.builder"]
        cls.Partner = cls.env["res.partner"]
        cls.external = [n for n in EXTERNAL_KPP if n in cls.Partner._fields]

    def _legal(self, **extra):
        vals = {"name": "ООО Покупатель (тест КПП)", "is_company": True,
                "vat": inn10("999999974")}
        vals.update(extra)
        return self.Partner.create(vals)

    # ----------------------------------------------------- чтение реквизитов
    def test_kpp_read_from_available_field(self):
        """КПП берётся из того поля, которое есть в базе."""
        name = self.external[0] if self.external else "x_edi_kpp"
        partner = self._legal(**{name: "770101001"})
        self.assertEqual(self.builder._edi_requisites(partner)["kpp"], "770101001")

    def test_own_field_read_only_without_external(self):
        """Своё поле x_edi_kpp — источник КПП, только если внешнего поля в базе
        нет. Есть внешнее — своё на форме скрыто и в документ не идёт, даже
        когда внешнее пусто."""
        partner = self._legal(x_edi_kpp="999801001")
        if not self.external:
            self.assertEqual(self.builder._edi_requisites(partner)["kpp"], "999801001")
            return
        self.assertEqual(self.builder._edi_requisites(partner)["kpp"], "")
        partner.write({self.external[0]: "999901001"})
        self.assertEqual(self.builder._edi_requisites(partner)["kpp"], "999901001")

    def test_own_field_format_checked(self):
        """КПП в своём поле проверяется при вводе: пробелы и неверная длина —
        понятная ошибка сразу, а не ошибка схемы при выгрузке."""
        for bad in ("7701 01 001", "77010100", "00010100A", "абвгдежзи"):
            with self.assertRaises(ValidationError, msg=bad):
                self._legal(x_edi_kpp=bad)
        self._legal(x_edi_kpp="7701AB001")

    def test_kpp_empty_when_nowhere(self):
        partner = self._legal()
        self.assertEqual(self.builder._edi_requisites(partner)["kpp"], "")
        self.assertEqual(self.builder._edi_requisites(partner)["okpo"], "")

    def test_okpo_only_if_field_exists(self):
        """Своего поля ОКПО нет: есть поле в базе — читаем, нет — пусто."""
        if "okpo" in self.Partner._fields:
            partner = self._legal(okpo="12345678")
            self.assertEqual(self.builder._edi_requisites(partner)["okpo"], "12345678")
        else:
            partner = self._legal()
            self.assertEqual(self.builder._edi_requisites(partner)["okpo"], "")
            node = self.builder._party_node(
                "СвПокуп", self._legal(**kpp_vals(self.env, "999901001")), None)
            self.assertIsNone(node.get("ОКПО"))

    def test_company_kpp_falls_back_to_partner(self):
        """У компании своего поля может не быть — КПП читается с её партнёра."""
        clear_kpp(self.company)
        self.company.partner_id.write(kpp_vals(self.env, "999701001"))
        self.assertEqual(self.builder._edi_requisites(self.company)["kpp"],
                         "999701001")

    def test_own_field_visibility_flag(self):
        """Своё поле КПП на форме показывается, только если внешнего нет."""
        partner = self._legal()
        self.assertEqual(partner.x_edi_kpp_visible, not self.external)

    # ------------------------------------------------- пустой КПП и ИП
    def test_legal_entity_without_kpp_raises(self):
        """Юрлицо (ИНН из 10 цифр) без КПП — понятная ошибка, а не файл с
        пустым КПП: в ошибке название контрагента и нет слова «счёт»."""
        partner = self._legal()
        with self.assertRaises(UserError) as err:
            self.builder._party_node("СвПокуп", partner, None)
        text = str(err.exception)
        self.assertIn(partner.name, text)
        self.assertIn("КПП", text)
        self.assertNotIn("счёт", text.lower())

    def test_company_seller_without_kpp_raises(self):
        """То же для продавца: сторона — наша организация."""
        self.company.write({"vat": inn10("999999972")})
        clear_kpp(self.company)
        with self.assertRaises(UserError) as err:
            self.builder._party_node(
                "СвПрод", self.company.partner_id, self.company,
                is_company_party=True)
        self.assertNotIn("счёт", str(err.exception).lower())

    def test_entrepreneur_without_kpp_has_no_error(self):
        """ИП (ИНН из 12 цифр): ветка СвИП, КПП не нужен и не выводится."""
        ip_partner = self.Partner.create({
            "name": "ИП Тестов Тест Тестович", "is_company": True, "vat": IP_VAT,
        })
        node = self.builder._party_node("СвПокуп", ip_partner, None)
        self.assertIsNotNone(node.find("ИдСв/СвИП"))
        self.assertIsNone(node.find("ИдСв/СвЮЛУч"))
        self.assertNotIn("КПП", node.find("ИдСв/СвИП").attrib)

    def test_legal_entity_kpp_goes_to_node(self):
        """Есть КПП — он в атрибуте КПП узла СвЮЛУч."""
        partner = self._legal(**kpp_vals(self.env, "999901001"))
        node = self.builder._party_node("СвПокуп", partner, None)
        self.assertEqual(node.find("ИдСв/СвЮЛУч").get("КПП"), "999901001")


@tagged("post_install", "-at_install")
class TestKppInXml(TransactionCase):
    """Сквозная выгрузка УПД: КПП из x_edi_kpp, ИП, пустой КПП."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.today = fields.Date.context_today(cls.env.user)
        cls.skip_reason = prepare_rub_company(cls.env)
        if not cls.skip_reason:
            ensure_accounting(cls.env, cls.company)
        cls.service = cls.env["product.product"].create({
            "name": "Участие в конференции (тест КПП)",
            "detailed_type": "service",
            "list_price": 1000.0,
            "taxes_id": [(6, 0, [])],
        })
        cls.sale_journal = new_journal(
            cls.env, cls.company, "sale", "Продажи (тест КПП)", "ZKP")

    def setUp(self):
        super().setUp()
        if self.skip_reason:
            self.skipTest(self.skip_reason)
        if etree is None:
            self.skipTest("нет lxml")
        setup_edo(self.env, self.company)
        self.builder = self.env["edi.diadoc.builder"]

    def _partner(self, **extra):
        vals = {"name": "АО Заказчик (тест КПП)", "is_company": True,
                "vat": inn10("999999975"), "country_id": self.env.ref("base.ru").id}
        vals.update(ADDRESS)
        vals.update(extra)
        return self.env["res.partner"].create(vals)

    def _invoice(self, partner):
        day = self.today - timedelta(days=2)
        move = self.env["account.move"].create({
            "move_type": "out_invoice",
            "partner_id": partner.id,
            "journal_id": self.sale_journal.id,
            "invoice_date": day,
            "date": day,
            "invoice_line_ids": [(0, 0, {
                "product_id": self.service.id,
                "name": self.service.name,
                "quantity": 1,
                "price_unit": 1000.0,
                "tax_ids": [(6, 0, [])],
            })],
        })
        move.action_post()
        self.assertEqual(move.state, "posted")
        return move

    def test_kpp_goes_to_xml(self):
        """КПП из поля, которое есть в базе (на чистой — x_edi_kpp): уходит и
        покупателю, и продавцу, попадает в имя файла и в наименование субъекта."""
        partner = self._partner(**kpp_vals(self.env, "999501001"))
        clear_kpp(self.company)
        self.company.partner_id.write(kpp_vals(self.env, "999601001"))
        move = self._invoice(partner)
        xml_bytes, filename, errors = self.builder.build_upd_xml(move)
        self.assertEqual(errors, [], errors)
        svf = etree.fromstring(xml_bytes).find("Документ/СвСчФакт")
        self.assertEqual(svf.find("СвПокуп/ИдСв/СвЮЛУч").get("КПП"), "999501001")
        self.assertEqual(svf.find("СвПрод/ИдСв/СвЮЛУч").get("КПП"), "999601001")
        self.assertIn("2BM-%s-999501001" % partner.vat, filename)
        subj = etree.fromstring(xml_bytes).find("Документ").get("НаимЭконСубСост")
        self.assertTrue(subj.endswith("/999601001"), subj)

    def test_entrepreneur_without_kpp_exports(self):
        """Покупатель — ИП без КПП: выгрузка проходит схему, ветка СвИП."""
        partner = self._partner(name="ИП Тестов Тест Тестович", vat=IP_VAT)
        move = self._invoice(partner)
        xml_bytes, _filename, errors = self.builder.build_upd_xml(move)
        self.assertEqual(errors, [], errors)
        buyer = etree.fromstring(xml_bytes).find("Документ/СвСчФакт/СвПокуп/ИдСв")
        self.assertIsNotNone(buyer.find("СвИП"))
        self.assertIsNone(buyer.find("СвЮЛУч"))

    def test_legal_entity_without_kpp_stops_export(self):
        """Покупатель-юрлицо без КПП: выгрузка останавливается нашей ошибкой
        (UserError про КПП), а не сообщением проверки схемы."""
        partner = self._partner()
        move = self._invoice(partner)
        with self.assertRaises(UserError) as err:
            self.builder.build_upd_xml(move)
        self.assertIn("КПП", str(err.exception))
        self.assertIn(partner.name, str(err.exception))
