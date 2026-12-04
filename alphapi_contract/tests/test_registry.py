# -*- coding: utf-8 -*-
"""Реестр договоров глазами обычных пользователей (16.0.2.9.0).

Прежние тесты идут от администратора и про одно поле. Здесь — те же пути, по
которым ходят люди: продавец и закупщик без группы счетов открывают карточку,
читают счётчики, суммы и статус оплаты; бухгалтер видит оплату; события
заказов берутся из поля заказа или из его строк — что есть в базе; бренд
следует за механизмом брендов; номера идут подряд, повтор отклоняется.

Идёт и на чистой Odoo 16 Community, и на стенде с копией рабочей базы: там
в заказе есть поле event_id и стоит модуль групп компаний. Ветки выбираются
условием внутри теста, пропусков нет. Фикстуры создаёт суперпользователь,
проверяемые действия — от имени обычных пользователей.
"""
import re
from datetime import date, timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import Form, tagged
from odoo.tests.common import TransactionCase, new_test_user

from odoo.addons.alphapi_contract.models.contract import _effective_brands

from .common import (
    ensure_accounting, ensure_journal, inn10 as _inn10, new_bank_journal,
)


@tagged("post_install", "-at_install")
class TestRegistry(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        company = env.company
        Partner = env["res.partner"]
        cls.accounts = ensure_accounting(env, company)
        cls.sale_journal = ensure_journal(
            env, company, "sale", "Продажи (тест реестра)", "ZRS")
        cls.customer = Partner.create({
            "name": "АО Заказчик (тест реестра)",
            "is_company": True,
            "vat": _inn10("999990001"),
            "country_id": env.ref("base.ru").id,
        })
        cls.vendor = Partner.create({
            "name": "ООО Поставщик (тест реестра)",
            "is_company": True,
            "vat": _inn10("999990002"),
            "country_id": env.ref("base.ru").id,
        })
        cls.salesman = new_test_user(
            env, "reg_salesman", groups="sales_team.group_sale_salesman",
            email="reg_salesman@example.com")
        cls.buyer = new_test_user(
            env, "reg_buyer", groups="purchase.group_purchase_user",
            email="reg_buyer@example.com")
        cls.biller = new_test_user(
            env, "reg_biller", groups="account.group_account_invoice",
            email="reg_biller@example.com")
        cls.event_user = new_test_user(
            env, "reg_eventer",
            groups="sales_team.group_sale_salesman,event.group_event_user",
            email="reg_eventer@example.com")
        cls.ctype = env["alphapi.contract.type"].create({
            "name": "Тест реестра", "code": "ТР", "direction": "any",
        })

    # ---------------------------------------------------------------- общее
    def _create_via_form(self, user, direction, partner):
        Contract = self.env["alphapi.contract"].with_user(user).with_context(
            default_direction=direction)
        form = Form(Contract)
        form.partner_id = partner
        form.type_id = self.ctype
        form.amount_own = 500.0
        return form.save()

    def _read_everything(self, rec):
        """Всё, что открывают при просмотре карточки и реестра."""
        form = Form(rec)
        values = {
            name: getattr(form, name) for name in (
                "event_count", "amount_paid", "amount_invoiced",
                "amount_residual", "payment_status", "sale_order_count",
                "purchase_order_count", "invoice_count", "payment_count",
                "addendum_count",
            )
        }
        # то же читается и напрямую, и из поиска по статусу оплаты
        self.assertEqual(rec.event_count, values["event_count"])
        self.assertEqual(rec.payment_status, values["payment_status"])
        found = rec.search([("payment_status", "=", values["payment_status"])])
        self.assertIn(rec, found)
        rec.action_view_events()
        return values

    @staticmethod
    def _brand_mechanism(env):
        Partner = env["res.partner"]
        return (
            "company_group_id" in Partner._fields
            or hasattr(Partner, "_alphapi_effective_brands")
        )

    # --------------------------------------------- продавец и закупщик
    def test_salesman_opens_saved_contract(self):
        rec = self._create_via_form(self.salesman, "out", self.customer)
        self.assertTrue(rec.id)
        self.assertEqual(rec.direction, "out")
        values = self._read_everything(rec)
        self.assertEqual(values["event_count"], 0)
        self.assertEqual(values["amount_paid"], 0.0)
        self.assertEqual(values["payment_status"], "unpaid")
        self.assertEqual(values["purchase_order_count"], 0)

    def test_purchase_user_opens_saved_contract(self):
        rec = self._create_via_form(self.buyer, "in", self.vendor)
        self.assertTrue(rec.id)
        self.assertEqual(rec.direction, "in")
        values = self._read_everything(rec)
        self.assertEqual(values["event_count"], 0)
        self.assertEqual(values["amount_paid"], 0.0)
        self.assertEqual(values["payment_status"], "unpaid")
        self.assertEqual(values["sale_order_count"], 0)

    # ----------------------------------------------------- счета и оплата
    def test_payment_seen_by_billing_user(self):
        contract = self.env["alphapi.contract"].create({
            "direction": "out", "partner_id": self.customer.id,
            "type_id": self.ctype.id, "amount_own": 1000.0,
        })
        invoice = self.env["account.move"].create({
            "move_type": "out_invoice",
            "partner_id": self.customer.id,
            "journal_id": self.sale_journal.id,
            "invoice_date": date.today(),
            "contract_id": contract.id,
            "invoice_line_ids": [(0, 0, {
                "name": "Услуга (тест реестра)", "quantity": 1.0,
                "price_unit": 1000.0,
                "account_id": self.accounts["income"].id,
                "tax_ids": [(6, 0, [])],
            })],
        })
        invoice.action_post()
        as_biller = contract.with_user(self.biller)
        self.assertAlmostEqual(as_biller.amount_invoiced, 1000.0)
        self.assertAlmostEqual(as_biller.amount_paid, 0.0)
        self.assertEqual(as_biller.payment_status, "unpaid")

        # частичная оплата счёта: деньги считаются из остатка счёта
        bank = new_bank_journal(
            self.env, self.env.company, "Банк (тест реестра)", "ZRB")
        payments = self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=invoice.ids,
        ).create({"journal_id": bank.id, "amount": 400.0})._create_payments()
        self.assertEqual(payments.contract_id, contract)
        as_biller.invalidate_recordset()
        self.assertAlmostEqual(as_biller.amount_paid, 400.0)
        self.assertAlmostEqual(as_biller.amount_residual, 600.0)
        self.assertEqual(as_biller.payment_status, "partial")
        self.assertEqual(as_biller.payment_count, 1)

        # аванс без счёта: платёж, привязанный к договору вручную
        advance = self.env["account.payment"].create({
            "payment_type": "inbound", "partner_type": "customer",
            "partner_id": self.customer.id, "amount": 250.0,
            "journal_id": bank.id, "contract_id": contract.id,
        })
        advance.action_post()
        as_biller.invalidate_recordset()
        self.assertAlmostEqual(as_biller.amount_paid, 650.0)
        self.assertAlmostEqual(as_biller.amount_invoiced, 1000.0)
        self.assertEqual(as_biller.payment_count, 2)

        # продавец без права на платежи читает те же поля без ошибки;
        # аванс ему не виден, оплаты по счетам не больше, чем у бухгалтера
        as_sales = contract.with_user(self.salesman)
        as_sales.invalidate_recordset()
        self.assertLessEqual(as_sales.amount_paid, 650.0)
        self.assertIn(as_sales.payment_status, ("unpaid", "partial"))
        self.assertTrue(
            as_sales.search([("payment_status", "!=", "overpaid")]))

    # ------------------------------------------------------------ события
    def test_related_events(self):
        Event = self.env["event.event"]
        now = fields.Datetime.now()
        vals = {"date_begin": now, "date_end": now + timedelta(days=1)}
        own = Event.create(dict(vals, name="Событие договора (тест реестра)"))
        contract = self.env["alphapi.contract"].create({
            "direction": "out", "partner_id": self.customer.id,
            "type_id": self.ctype.id, "event_id": own.id,
        })
        back = Event.create(dict(
            vals, name="Событие с обратной ссылкой (тест реестра)",
            contract_id=contract.id))
        order = self.env["sale.order"].create({
            "partner_id": self.customer.id,
            "contract_id": contract.id,
            # продавец видит только свои заказы
            "user_id": self.event_user.id,
        })
        expected = own | back
        if "event_id" in order._fields:
            # сторонняя сборка: событие лежит на самом заказе
            order_event = Event.create(
                dict(vals, name="Событие заказа (тест реестра)"))
            order.write({"event_id": order_event.id})
            expected |= order_event
        # иначе событий у заказа нет (строки заказа без билетов событий не
        # дают): договор берёт только своё событие и события с обратной ссылкой
        rec = contract.with_user(self.event_user)
        self.assertEqual(set(rec._related_events().ids), set(expected.ids))
        self.assertEqual(rec.event_count, len(expected))
        self.assertEqual(
            set(rec.action_view_events()["domain"][0][2]), set(expected.ids))

    def test_events_without_order_event_field_do_not_fail(self):
        """Без заказа и без поля event_id у заказа договор считает события
        сам, а смарт-кнопка открывается."""
        own = self.env["event.event"].create({
            "name": "Событие (тест реестра, без заказов)",
            "date_begin": fields.Datetime.now(),
            "date_end": fields.Datetime.now() + timedelta(days=1),
        })
        contract = self.env["alphapi.contract"].create({
            "direction": "out", "partner_id": self.customer.id,
            "type_id": self.ctype.id, "event_id": own.id,
        })
        rec = contract.with_user(self.event_user)
        self.assertEqual(rec.event_count, 1)
        self.assertEqual(rec._related_events(), own)

    # -------------------------------------------------------------- бренд
    def test_brand_follows_brand_mechanism(self):
        expected = self._brand_mechanism(self.env)
        rec = self._create_via_form(self.salesman, "out", self.customer)
        self.assertEqual(rec.brand_enabled, expected)
        if not expected:
            self.assertFalse(rec.brand_id)
        # форма с бренд-полем (или без него) открывается заново
        self.assertEqual(Form(rec).brand_enabled, expected)

    def test_brand_allowed_ids(self):
        Partner = self.env["res.partner"]
        Contract = self.env["alphapi.contract"].with_user(self.salesman)
        empty = Contract.new({"direction": "out"})
        if "company_group_member_ids" in Partner._fields:
            # тем же пользователем, что и договор: правила записей на контакты
            # у продавца и у суперпользователя разные
            every = Partner.with_user(self.salesman).search(
                [("company_group_member_ids", "!=", False)])
            self.assertEqual(set(empty.brand_allowed_ids.ids), set(every.ids))
        else:
            self.assertFalse(empty.brand_allowed_ids)
        chosen = Contract.new({
            "direction": "out", "partner_id": self.customer.id})
        self.assertEqual(
            set(chosen.brand_allowed_ids.ids),
            set(_effective_brands(self.customer).ids))

    # ---------------------------------------------------------- нумерация
    @staticmethod
    def _number(name):
        match = re.match(r"\s*(\d+)", name or "")
        return int(match.group(1)) if match else None

    def test_numbering_consecutive_and_unique(self):
        Contract = self.env["alphapi.contract"].with_user(self.salesman)
        vals = {
            "direction": "out", "partner_id": self.customer.id,
            "type_id": self.ctype.id,
        }
        first = Contract.create(dict(vals))
        second = Contract.create(dict(vals))
        self.assertIsNotNone(self._number(first.name))
        self.assertEqual(self._number(second.name), self._number(first.name) + 1)
        self.assertIn("ТР", first.name)
        # повтор номера внутри направления отклоняется — при создании и правке
        with self.assertRaises(ValidationError):
            Contract.create(dict(vals, name=first.name))
        with self.assertRaises(ValidationError):
            second.write({"name": first.name})
        # в другом направлении тот же номер допустим: счётчики раздельные
        other = Contract.create(dict(
            vals, direction="in", partner_id=self.vendor.id, name=first.name))
        self.assertEqual(other.name, first.name)
