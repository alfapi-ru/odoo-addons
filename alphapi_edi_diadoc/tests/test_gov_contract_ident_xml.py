# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""Строка 8 УПД: точка расширения edi.diadoc.builder._gov_contract_ident и
атрибут ДопСвФХЖ1/@ИдГосКон (16.0.3.6.0).

Тест бизнес-логики: атрибут уходит в налоговый документ, ошибка в нём — отказ
заказчика в приёмке или невалидный файл. Проверяем каркас сборщика: пустой
хук не меняет выгрузку (нет атрибута и лишнего ДопСвФХЖ1), непустой ставит
атрибут в нужный узел и проходит XSD, длина вне границ схемы останавливает
выгрузку. Источник идентификатора подменяется patch.object на классе модели —
так тест не зависит от того, какой наследник стоит на базе.

Идёт и на чистой Odoo 16 (рубль и минимальный учёт готовит tests/common.py),
и на стенде с копией рабочей базы: журналы свои, свежие (в живых журналах
нумерация года израсходована); реквизиты ЭДО компании меняются только внутри
отката теста.
"""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.alphapi_edi_diadoc.models.edi_diadoc_builder import EdiDiadocBuilder

from .common import (
    ensure_accounting, inn10 as _inn10, kpp_vals, new_journal,
    prepare_rub_company, setup_edo,
)

try:
    from lxml import etree
except ImportError:  # pragma: no cover
    etree = None

# 24 символа — внутри границ XSD (20–25).
IDENT = "00/12345-Д от 01.01.2026"


@tagged("post_install", "-at_install")
class TestGovContractIdentXml(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.today = fields.Date.context_today(cls.env.user)
        # XML 5.03 модуль строит только в рублях: на чистой базе (нет проводок)
        # рубль включается, на чужой базе с проводками — честный пропуск.
        cls.skip_reason = prepare_rub_company(cls.env)
        if not cls.skip_reason:
            ensure_accounting(cls.env, cls.company)
        cls.customer = cls.env["res.partner"].create(dict({
            "name": "АО Заказчик (тест строки 8 УПД)",
            "is_company": True,
            "vat": _inn10("999999977"),
            "zip": "620000",
            "city": "Екатеринбург",
            "street": "ул. Тестовая, 8",
            "country_id": cls.env.ref("base.ru").id,
        }, **kpp_vals(cls.env, "999901001")))
        cls.service = cls.env["product.product"].create({
            "name": "Участие в конференции (тест строки 8)",
            "detailed_type": "service",
            "list_price": 1000.0,
            "taxes_id": [(6, 0, [])],
        })
        cls.sale_journal = new_journal(
            cls.env, cls.company, "sale", "Продажи (тест строки 8)", "ZGK")

    def setUp(self):
        super().setUp()
        if self.skip_reason:
            self.skipTest(self.skip_reason)
        if etree is None:
            self.skipTest("нет lxml")
        self._setup_edo()
        self.builder = self.env["edi.diadoc.builder"]
        self.invoice = self._invoice(1000.0, self.today - timedelta(days=2))

    # ------------------------------------------------------------ окружение
    def _setup_edo(self):
        """Реквизиты ЭДО компании — только внутри отката теста."""
        setup_edo(self.env, self.company)

    def _invoice(self, amount, day):
        move = self.env["account.move"].create({
            "move_type": "out_invoice",
            "partner_id": self.customer.id,
            "journal_id": self.sale_journal.id,
            "invoice_date": day,
            "date": day,
            "invoice_line_ids": [(0, 0, {
                "product_id": self.service.id,
                "name": self.service.name,
                "quantity": 1,
                "price_unit": amount,
                "tax_ids": [(6, 0, [])],
            })],
        })
        move.action_post()
        self.assertEqual(move.state, "posted")
        return move

    def _patch_ident(self, value):
        """Подменить источник идентификатора у итогового класса модели — поверх
        любых наследников, установленных на базе."""
        return patch.object(type(self.builder), "_gov_contract_ident",
                            lambda self, move: value)

    def _svf(self, xml_bytes):
        return etree.fromstring(xml_bytes).find("Документ/СвСчФакт")

    # ------------------------------------------------------------ тесты
    def test_base_hook_returns_empty(self):
        """Точка расширения модуля по умолчанию — пустая строка."""
        self.assertEqual(EdiDiadocBuilder._gov_contract_ident(self.builder, self.invoice), "")

    def test_empty_ident_no_attribute(self):
        """Пустой идентификатор: атрибута нет, лишний ДопСвФХЖ1 не создаётся,
        XML проходит XSD."""
        with self._patch_ident(""):
            xml_bytes, _name, errors = self.builder.build_upd_xml(self.invoice)
        self.assertEqual(errors, [], errors)
        svf = self._svf(xml_bytes)
        for dop in svf.iter("ДопСвФХЖ1"):
            self.assertIsNone(dop.get("ИдГосКон"))
        self.assertIsNone(svf.find("ДопСвФХЖ1"),
                          "без идентификатора и без авансов ДопСвФХЖ1 не нужен")

    def test_ident_sets_attribute_and_passes_xsd(self):
        """Непустой идентификатор: ДопСвФХЖ1 сразу после ДенИзм, ИдГосКон равен
        значению хука, XML проходит XSD-проверку сборщика."""
        with self._patch_ident(IDENT):
            xml_bytes, _name, errors = self.builder.build_upd_xml(self.invoice)
        self.assertEqual(errors, [], errors)
        svf = self._svf(xml_bytes)
        dops = svf.findall("ДопСвФХЖ1")
        self.assertEqual(len(dops), 1)
        self.assertEqual(dops[0].get("ИдГосКон"), IDENT)
        children = [child.tag for child in svf]
        self.assertEqual(children[children.index("ДопСвФХЖ1") - 1], "ДенИзм",
                         "по XSD ДопСвФХЖ1 идёт сразу за ДенИзм")

    def test_ident_merged_into_existing_dop(self):
        """ДопСвФХЖ1 уже собран другим наследником — атрибут ставится в него,
        второй узел не появляется."""
        def dop_hook(builder, move):
            return [etree.Element("ДопСвФХЖ1")]

        with self._patch_ident(IDENT), \
                patch.object(type(self.builder), "_build_dop_sv_fhzh", dop_hook):
            root = self.builder._build_tree(self.invoice, {}, "ON_NSCHFDOPPR_TEST")
        svf = root.find("Документ/СвСчФакт")
        dops = svf.findall("ДопСвФХЖ1")
        self.assertEqual(len(dops), 1)
        self.assertEqual(dops[0].get("ИдГосКон"), IDENT)

    def test_ident_whitespace_normalized(self):
        """Переносы и двойные пробелы из карточки не попадают в атрибут."""
        with self._patch_ident("  00/12345-Д  от\n01.01.2026 "):
            self.assertEqual(self.builder._gov_contract_ident_checked(self.invoice), IDENT)

    def test_ident_too_short_stops_export(self):
        """Короче 20 символов XSD не примет — выгрузка останавливается."""
        with self._patch_ident("12-Д от 01.01.2026"), self.assertRaises(UserError):
            self.builder.build_upd_xml(self.invoice)

    def test_ident_too_long_stops_export(self):
        """Длиннее 25 символов — то же; обрезки, срезающей дату, нет."""
        with self._patch_ident("110-П-08-2026 от 01.08.2026"), self.assertRaises(UserError):
            self.builder.build_upd_xml(self.invoice)
