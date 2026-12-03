# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""Строка 5 УПД: отбор авансов (account.move._edi_upd_advance_payments) и узлы
СвПРД билдера (16.0.3.5.0).

Тест бизнес-логики, а не smoke: строка 5 — реквизит налогового документа, и
расхождение бумаги с XML уже случалось на практике. Идёт
и на чистой Odoo 16 (минимальный учёт готовит tests/common.py), и на стенде с
копией рабочей базы, поэтому журналы — свои, свежие: в живых журналах
нумерация года израсходована, проведение падает на уникальном номере (так же
делают соседние аддоны со счетами).
"""
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from .common import ensure_accounting, inn10 as _inn10

try:
    from lxml import etree
except ImportError:  # pragma: no cover
    etree = None


@tagged("post_install", "-at_install")
class TestUpdAdvancePayments(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.today = fields.Date.context_today(cls.env.user)
        # Чистая база: нет счетов дебиторки/выручки — создаём минимум.
        ensure_accounting(cls.env, cls.company)
        cls.customer = cls.env["res.partner"].create({
            "name": "ООО Покупатель (тест строки 5 УПД)",
            "is_company": True,
            "vat": _inn10("999999973"),
            "country_id": cls.env.ref("base.ru").id,
        })
        # Услуга — источник счёта выручки строки реализации (у свежего журнала
        # продаж своего счёта по умолчанию может не быть).
        cls.service = cls.env["product.product"].create({
            "name": "Участие в конференции (тест строки 5)",
            "detailed_type": "service",
            "list_price": 1000.0,
            "taxes_id": [(6, 0, [])],
        })
        cls.bank_journal = cls._new_journal("bank", "Банк (тест строки 5)", "ZPB")
        cls._fill_transit_accounts(cls.bank_journal)
        cls.sale_journal = cls._new_journal("sale", "Продажи (тест строки 5)", "ZPS")

    # ------------------------------------------------------------ окружение
    @classmethod
    def _new_journal(cls, journal_type, name, code_prefix):
        Journal = cls.env["account.journal"]
        codes = ["%s%02d" % (code_prefix, n) for n in range(1, 20)]
        taken = set(Journal.with_context(active_test=False).search([
            ("company_id", "=", cls.company.id), ("code", "in", codes),
        ]).mapped("code"))
        free = [c for c in codes if c not in taken]
        return Journal.create({
            "name": name, "type": journal_type, "code": free[0],
            "company_id": cls.company.id,
        })

    @classmethod
    def _fill_transit_accounts(cls, journal):
        """Счета транзита у способов оплаты: на копии рабочей базы у свежего
        журнала их может не быть, и проведение платежа падает."""
        inbound = journal.inbound_payment_method_line_ids
        inbound = inbound.filtered(lambda l: l.code == "manual") or inbound
        outbound = journal.outbound_payment_method_line_ids
        outbound = outbound.filtered(lambda l: l.code == "manual") or outbound
        inbound.payment_account_id = cls._transit_account("57.01", "Транзит поступлений (тест)")
        outbound.payment_account_id = cls._transit_account("57.02", "Транзит платежей (тест)")
        if not journal.suspense_account_id:
            journal.suspense_account_id = cls._transit_account("57.00", "Суспенс (тест)")

    @classmethod
    def _transit_account(cls, code, name):
        Account = cls.env["account.account"]
        fallback = "ZZ%s" % code.replace(".", "")
        account = Account.search([
            ("company_id", "=", cls.company.id), ("code", "in", (code, fallback)),
        ], order="code", limit=1)
        return account or Account.create({
            "company_id": cls.company.id, "code": fallback, "name": name,
            "account_type": "asset_current", "reconcile": True,
        })

    # ------------------------------------------------------------ фикстуры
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

    def _payment(self, amount, day, doc_number=False):
        payment = self.env["account.payment"].create({
            "payment_type": "inbound",
            "partner_type": "customer",
            "partner_id": self.customer.id,
            "amount": amount,
            "date": day,
            "journal_id": self.bank_journal.id,
            "x_edi_payment_doc_number": doc_number,
        })
        payment.action_post()
        self.assertEqual(payment.state, "posted")
        return payment

    @staticmethod
    def _reconcile(payment, move):
        lines = (payment.move_id.line_ids + move.line_ids).filtered(
            lambda l: l.account_id.account_type == "asset_receivable" and not l.reconciled)
        lines.reconcile()

    def _case(self):
        """Реализация на 1000 и три сцепленных с ней оплаты: аванс за 5 дней до
        (с номером ПП), оплата в день реализации (без номера) и оплата через 3
        дня после — (реализация 8-го числа, оплата 16-го)."""
        inv_day = self.today - timedelta(days=10)
        invoice = self._invoice(1000.0, inv_day)
        before = self._payment(400.0, inv_day - timedelta(days=5), doc_number="3132")
        same_day = self._payment(300.0, inv_day)
        after = self._payment(300.0, inv_day + timedelta(days=3), doc_number="3792")
        for payment in (before, same_day, after):
            self._reconcile(payment, invoice)
        return invoice, before, same_day, after

    # ------------------------------------------------------------ тесты
    def test_advance_selected_after_invoice_not(self):
        """Аванс и оплата в день реализации попадают, оплата после — нет."""
        invoice, before, same_day, after = self._case()
        self.assertEqual(invoice._get_reconciled_payments(), before | same_day | after,
                         "все три оплаты сцеплены с реализацией")
        selected = invoice._edi_upd_advance_payments()
        self.assertEqual(selected, before | same_day)
        self.assertNotIn(after, selected, "оплата после реализации — не аванс")

    def test_no_advances(self):
        """Реализация, оплаченная только после своей даты, — строка 5 пустая."""
        inv_day = self.today - timedelta(days=10)
        invoice = self._invoice(500.0, inv_day)
        self._reconcile(self._payment(500.0, inv_day + timedelta(days=1), "1"), invoice)
        self.assertFalse(invoice._edi_upd_advance_payments())

    def test_payment_doc_nodes_match_selection(self):
        """XML строки 5 строится по тому же отбору: два СвПРД, номер — только у
        аванса с заполненным полем, у второго атрибута НомерПРД нет вовсе."""
        if etree is None:
            self.skipTest("нет lxml")
        invoice, before, same_day, _after = self._case()
        nodes = self.env["edi.diadoc.builder"]._payment_doc_nodes(invoice)
        self.assertEqual([n.tag for n in nodes], ["СвПРД", "СвПРД"])
        by_sum = {n.get("СуммаПРД"): n for n in nodes}
        self.assertEqual(set(by_sum), {"400.00", "300.00"})
        self.assertEqual(by_sum["400.00"].get("НомерПРД"), "3132")
        self.assertEqual(by_sum["400.00"].get("ДатаПРД"), before.date.strftime("%d.%m.%Y"))
        self.assertIsNone(by_sum["300.00"].get("НомерПРД"),
                          "пустой номер не подменяется внутренним номером платежа")
        self.assertEqual(by_sum["300.00"].get("ДатаПРД"), same_day.date.strftime("%d.%m.%Y"))
        self.assertNotIn("3792", [n.get("НомерПРД") for n in nodes])
