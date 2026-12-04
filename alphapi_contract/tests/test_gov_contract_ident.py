# -*- coding: utf-8 -*-
"""Идентификатор госконтракта на реализации — строка 8 счёта-фактуры и УПД
(16.0.2.8.0).

Тест бизнес-логики: значение уходит в налоговый документ и в XML для ЭДО
(ИдГосКон), ошибка тронет данные у заказчика. Проверяем правило сборки текста:
номер контрагента и его дата (пусто — дата подписания); без номера контрагента
признак не ставится; длина вне 20–25 символов режется на карточке; без признака
«Госконтракт» и без договора — пустая строка.

Идёт и на чистой Odoo 16 (журнал продаж заводит tests/common.py — только если
у компании нет ни одного), и на стенде с копией рабочей базы. Номер договора
задаётся явно и без ведущих цифр: так не трогается годовой счётчик номеров
(_pull_counter_up разбирает только номера вида «110-П-08-2026»). Реализации
остаются черновиками — нумерация живых журналов не расходуется. Модуль
выгрузки УПД тестам не нужен: проверяется поле
account.move.gov_contract_ident, из которого значение берут печать и ЭДО.
"""
from datetime import date

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from .common import ensure_journal, inn10 as _inn10


@tagged("post_install", "-at_install")
class TestGovContractIdent(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Чистая база: журнала продаж нет, а без него реализацию не создать
        # даже черновиком. Есть свой — ничего не заводится.
        ensure_journal(cls.env, cls.env.company, "sale",
                       "Продажи (тест строки 8)", "ZGC")
        cls.customer = cls.env["res.partner"].create({
            "name": "АО Заказчик (тест строки 8)",
            "is_company": True,
            "vat": _inn10("999999976"),
            "country_id": cls.env.ref("base.ru").id,
        })

    def _contract(self, name, **vals):
        values = {
            "name": name,
            "direction": "out",
            "partner_id": self.customer.id,
        }
        values.update(vals)
        return self.env["alphapi.contract"].create(values)

    def _move(self, contract=None):
        return self.env["account.move"].create({
            "move_type": "out_invoice",
            "partner_id": self.customer.id,
            "contract_id": contract.id if contract else False,
        })

    def test_flag_counterparty_number_and_date(self):
        """Признак стоит — номер и дата контрагента: «00/12345-Д от 15.04.2026»."""
        contract = self._contract(
            "ТЕСТ-ГК-1", is_gov_contract=True,
            counterparty_number="00/12345-Д", counterparty_date=date(2026, 4, 15),
            date_signed=date(2026, 4, 1))
        self.assertEqual(self._move(contract).gov_contract_ident,
                         "00/12345-Д от 15.04.2026")

    def test_no_flag_empty(self):
        """Без признака «Госконтракт» строка 8 пустая, даже при заполненных реквизитах."""
        contract = self._contract(
            "ТЕСТ-ГК-2", counterparty_number="00/12345-Д",
            counterparty_date=date(2026, 4, 15))
        self.assertEqual(self._move(contract).gov_contract_ident, "")

    def test_no_counterparty_number_refused(self):
        """Номера контрагента нет — признак не ставится: наш номер реестра
        подстановкой не служит (с датой он длиннее 25 символов)."""
        with self.assertRaises(ValidationError):
            self._contract(
                "ТЕСТ-ГК-3", is_gov_contract=True, counterparty_date=date(2026, 4, 15))

    def test_ident_out_of_xsd_length_refused(self):
        """Длина вне 20–25 символов ловится на карточке, а не при выгрузке в Диадок."""
        with self.assertRaises(ValidationError):
            self._contract(
                "ТЕСТ-ГК-7", is_gov_contract=True,
                counterparty_number="110-П-08-2026", counterparty_date=date(2026, 8, 1))

    def test_ident_whitespace_normalized(self):
        """Двойные пробелы в номере схлопываются — как в сборщике XML."""
        contract = self._contract(
            "ТЕСТ-ГК-8", is_gov_contract=True,
            counterparty_number="  00/12345-Д ", counterparty_date=date(2026, 4, 15))
        self.assertEqual(self._move(contract).gov_contract_ident,
                         "00/12345-Д от 15.04.2026")

    def test_no_counterparty_date_uses_date_signed(self):
        """Даты контрагента нет — берётся дата подписания."""
        contract = self._contract(
            "ТЕСТ-ГК-4", is_gov_contract=True, counterparty_number="00/12345-Д",
            date_signed=date(2026, 4, 1))
        self.assertEqual(self._move(contract).gov_contract_ident,
                         "00/12345-Д от 01.04.2026")

    def test_no_dates_number_only(self):
        """Ни одной даты — только номер, без висящего «от» (номер длины ИГК)."""
        contract = self._contract(
            "ТЕСТ-ГК-5", is_gov_contract=True,
            counterparty_number="9999900000000000000000001")
        self.assertEqual(self._move(contract).gov_contract_ident,
                         "9999900000000000000000001")

    def test_no_contract_empty(self):
        """Реализация без договора — пустая строка (не False)."""
        self.assertEqual(self._move().gov_contract_ident, "")

    def test_contract_change_visible_at_once(self):
        """Поле не хранится: снятый с договора признак сразу гасит строку 8."""
        contract = self._contract(
            "ТЕСТ-ГК-6", is_gov_contract=True, counterparty_number="00/12345-Д",
            counterparty_date=date(2026, 4, 15))
        move = self._move(contract)
        self.assertTrue(move.gov_contract_ident)
        contract.is_gov_contract = False
        self.assertEqual(move.gov_contract_ident, "")
