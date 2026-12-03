# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License AGPL-3.
"""Страховка проведения: документ на бренде переоформляется на юрлицо.

Проверяем именно то, что нельзя увидеть глазами в форме: что подстановка идёт мимо
onchange (черновик уже лежит с брендом, контрагента никто не менял), что счёт
расчётов берётся у юрлица, а не остаётся от бренда, и что проверка висит на _post,
а не на action_post.

Тесты идут и на чистой базе, и на стенде с копией рабочей: недостающий учёт
(счета, свойства по умолчанию, журналы) создаётся здесь же — см. common.py.
"""
from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from .common import ensure_accounting, new_account, new_journal


@tagged("post_install", "-at_install")
class TestBrandPayerPostSubstitution(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        P = cls.env["res.partner"]
        cls.company = cls.env.company

        # Сначала общий учёт, потом собственные счета юрлица: на чистой базе
        # счёт дебиторки по умолчанию не должен совпасть с тестовым.
        cls.accounts = ensure_accounting(cls.env, cls.company)
        # Свои журналы: на чистой базе их нет, на стенде нумерация живых занята.
        cls.journals = {
            "out_invoice": new_journal(
                cls.env, cls.company, "sale", "Продажи (тест бренда)", "ZBS"),
            "in_invoice": new_journal(
                cls.env, cls.company, "purchase", "Закупки (тест бренда)", "ZBP"),
        }

        # Бренд с ОДНИМ юрлицом — основной сценарий подстановки.
        cls.brand = P.create({"name": "Бренд Один", "is_company": True})
        cls.member = P.create({
            "name": "ООО Один", "is_company": True,
            "company_group_id": cls.brand.id,
        })
        # Свои счета расчётов у юрлица: иначе проверка «счёт взят у юрлица»
        # ничего не докажет — у бренда и юрлица совпал бы дефолт компании.
        cls.member_receivable = new_account(
            cls.env, cls.company, "asset_receivable", "62.99 Расчёты (тест)", "ZB62")
        cls.member_payable = new_account(
            cls.env, cls.company, "liability_payable", "60.99 Расчёты (тест)", "ZB60")
        member_c = cls.member.with_company(cls.company)
        member_c.property_account_receivable_id = cls.member_receivable
        member_c.property_account_payable_id = cls.member_payable

        # Бренд с ДВУМЯ юрлицами — выбор неоднозначен, ожидаем блок.
        cls.brand_two = P.create({"name": "Бренд Два", "is_company": True})
        P.create({"name": "ООО Два-А", "is_company": True,
                  "company_group_id": cls.brand_two.id})
        P.create({"name": "ООО Два-Б", "is_company": True,
                  "company_group_id": cls.brand_two.id})

        # Цепочка бренд → бренд: единственное юрлицо само оказалось брендом.
        cls.brand_chain = P.create({"name": "Бренд Цепь", "is_company": True})
        cls.middle = P.create({"name": "ООО Середина", "is_company": True,
                               "company_group_id": cls.brand_chain.id})
        P.create({"name": "ООО Глубина", "is_company": True,
                  "company_group_id": cls.middle.id})

        cls.product = cls.env["product.product"].create({
            "name": "Услуга (тест)", "type": "service", "list_price": 1000.0,
        })

    def _invoice(self, partner, move_type="out_invoice"):
        return self.env["account.move"].create({
            "move_type": move_type,
            "journal_id": self.journals[move_type].id,
            "partner_id": partner.id,
            "invoice_date": fields.Date.today(),
            "invoice_line_ids": [(0, 0, {
                "product_id": self.product.id,
                "quantity": 1,
                "price_unit": 1000.0,
            })],
        })

    @staticmethod
    def _term_lines(move):
        return move.line_ids.filtered(
            lambda line: line.display_type == "payment_term")

    # ------------------------------------------------------------------
    # Основной сценарий
    # ------------------------------------------------------------------
    def test_post_substitutes_single_member(self):
        """Бренд с одним юрлицом: документ проводится, контрагент переоформлен."""
        move = self._invoice(self.brand)
        total_before = move.amount_total
        self.assertTrue(total_before, "черновик без суммы ничего не проверит")
        move.action_post()
        self.assertEqual(move.state, "posted")
        self.assertEqual(move.partner_id, self.member)
        self.assertEqual(move.amount_total, total_before,
                         "итог документа не должен меняться")

    def test_receivable_account_taken_from_member(self):
        """Счёт расчётов берётся у юрлица, а не остаётся от бренд-карточки.

        Именно здесь ломается «наивная» подстановка: вычисление account_id строки
        задолженности не зависит от контрагента, поэтому счёт надо задавать явно.
        """
        move = self._invoice(self.brand)
        self.assertTrue(self._term_lines(move))
        self.assertNotEqual(
            self._term_lines(move).account_id, self.member_receivable,
            "до проведения счёт расчётов — от бренда, а не от юрлица")
        move.action_post()
        term_lines = self._term_lines(move)
        self.assertTrue(term_lines)
        self.assertEqual(term_lines.account_id, self.member_receivable)

    def test_chatter_records_substitution(self):
        """Переоформление видно в чаттере — менеджер не должен гадать."""
        move = self._invoice(self.brand)
        before = len(move.message_ids)
        move.action_post()
        self.assertGreater(len(move.message_ids), before)
        self.assertTrue(
            any(self.member.name in (m.body or "") for m in move.message_ids))

    def test_guard_hooks_post_not_action_post(self):
        """Проверка висит на _post: автопроведение идёт мимо action_post."""
        move = self._invoice(self.brand)
        move._post()
        self.assertEqual(move.partner_id, self.member)
        self.assertEqual(move.state, "posted")

    def test_vendor_bill_uses_payable(self):
        """Входящий счёт переоформляется так же (счёт расчётов — payable)."""
        move = self._invoice(self.brand, move_type="in_invoice")
        move.action_post()
        self.assertEqual(move.partner_id, self.member)
        self.assertEqual(move.state, "posted")
        self.assertEqual(self._term_lines(move).account_id, self.member_payable)

    # ------------------------------------------------------------------
    # Блокировки
    # ------------------------------------------------------------------
    def test_several_members_still_blocks(self):
        """Несколько юрлиц — выбор за человеком, наугад не подставляем."""
        move = self._invoice(self.brand_two)
        with self.assertRaises(UserError):
            move.action_post()
        self.assertEqual(move.state, "draft")
        self.assertEqual(move.partner_id, self.brand_two)

    def test_brand_chain_blocks(self):
        """Юрлицо, само оказавшееся брендом: цепочку не разбираем."""
        move = self._invoice(self.brand_chain)
        with self.assertRaises(UserError):
            move.action_post()
        self.assertEqual(move.state, "draft")
        self.assertEqual(move.partner_id, self.brand_chain)

    def test_ordinary_partner_untouched(self):
        """Обычный контрагент проводится как раньше, без вмешательства."""
        plain = self.env["res.partner"].create({
            "name": "ООО Обычное", "is_company": True})
        move = self._invoice(plain)
        move.action_post()
        self.assertEqual(move.state, "posted")
        self.assertEqual(move.partner_id, plain)
