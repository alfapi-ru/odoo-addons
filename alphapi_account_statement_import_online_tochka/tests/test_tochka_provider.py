# Copyright 2026 Альфа π (Sergey Pozdnyak)
# License AGPL-3.
"""Тесты провайдера онлайн-выписки банка Точка.

Сеть не используется: подменяется requests.request, ответы банка — вымышленная
выписка той же структуры, что отдаёт API (приход, расход, карточная покупка,
возврат по карте). Остатки в ней сведены: 100 000,00 − 50 000,00 − 500,00
+ 1 500,50 + 250,00 = 51 250,50.

Расписание и догрузка проверяются на датах, отсчитанных от текущего момента, а не на
жёстких: «предельная глубина догрузки» считается от сегодняшнего дня, и тест с
зашитой датой протух бы через месяц.

Тесты идут и на чистой Odoo 16 Community, и на копии рабочей базы: недостающее
окружение (транзитный счёт, рублёвый журнал) создаётся в ``common.py`` и только
если его нет.
"""

import copy
import json
import os
from datetime import datetime, timedelta
from unittest import mock

import requests
from pytz import UnknownTimeZoneError, timezone, utc

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from .common import free_acc_number, new_tochka_journal

_MODULE = (
    "odoo.addons.alphapi_account_statement_import_online_tochka.models"
    ".online_bank_statement_provider_tochka"
)

# Все реквизиты в тестах вымышленные: счета, ИНН и идентификаторы операций
# начинаются на 99999, названия организаций и банков придуманы. Настоящие здесь
# только реквизиты самого банка Точка (БИК и корреспондентский счёт) — от БИК
# зависит сборка идентификатора счёта.
TOCHKA_BIC = "044525104"
OTHER_BIC = "049999999"  # вымышленный БИК: проверка подстановки БИК из банка журнала
STATEMENT_ID = "aaaaaaaa-0000-4000-8000-aaaaaaaaaaaa"

# Счёт в чужом банке — только строка в подменённом ответе, в базу не пишется.
FOREIGN_ACCOUNT_ID = "99999810100000000009/049999998"

ID_DEBIT_PAYMENT = "cbs-tb;9999900001;1"
ID_DEBIT_CARD = "cbs-tb;9999900002;1"
ID_CREDIT_PAYMENT = "cbs-tb;9999900003;1"
ID_CREDIT_CARD = "cbs-tb;9999900004;1"

# Имя ровно в 50 символов — по границе обрезки имени в назначении строки.
PAYEE_NAME = 'ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ "РОМАШКА"'
PAYEE_ACCOUNT = "99999810900000000001"
PAYER_NAME = 'ООО "Василёк"'
PAYER_ACCOUNT = "99999810300000000003"
BANK_NAME = 'ООО "Банк Точка"'

# --- расход, платёжное поручение -------------------------------------------
TR_DEBIT_PAYMENT = {
    "transactionId": ID_DEBIT_PAYMENT,
    "paymentId": "payment-2026-09-15_9999900011",
    "creditDebitIndicator": "Debit",
    "status": "Booked",
    "documentNumber": "25",
    "transactionTypeCode": "Платежное поручение",
    "documentProcessDate": "2026-09-15",
    "description": "Оплата по счёту 1 от 01.09.2026 за услуги. Без НДС",
    "Amount": {"amount": 50000.0, "amountNat": 50000.0, "currency": "RUB"},
    "CreditorParty": {
        "inn": "9999900014",
        "name": PAYEE_NAME,
        "kpp": "999901001",
    },
    "CreditorAccount": {"schemeName": "RU.CBR.PAN", "identification": PAYEE_ACCOUNT},
    "CreditorAgent": {
        "schemeName": "RU.CBR.BIK",
        "identification": "049999001",
        "accountIdentification": "30101810900000000001",
        "name": 'АО "Банк Образцовый"',
    },
}

# --- расход, покупка по карте (банковский ордер) ----------------------------
TR_DEBIT_CARD = {
    "transactionId": ID_DEBIT_CARD,
    "paymentId": "cbs-tb-92-9999900012",
    "creditDebitIndicator": "Debit",
    "status": "Booked",
    "documentNumber": "1002",
    "transactionTypeCode": "Банковский ордер",
    "documentProcessDate": "2026-09-15",
    "description": (
        "Покупка товара(Терминал:SHOP EXAMPLE,UL TESTOVAYA 1,MOSCOW,RU,"
        "дата операции:13/09/2026 19:11(МСК),на сумму:500 RUB,"
        "карта 999999******0001)"
    ),
    "Amount": {"amount": 500.0, "amountNat": 500.0, "currency": "RUB"},
    "CreditorParty": {"inn": "9999900021", "name": BANK_NAME, "kpp": "999902001"},
    "CreditorAccount": {"schemeName": "RU.CBR.PAN", "identification": "99999810800000000002"},
    "CreditorAgent": {
        "schemeName": "RU.CBR.BIK",
        "identification": TOCHKA_BIC,
        "accountIdentification": "30101810745374525104",
        "name": BANK_NAME,
    },
}

# --- приход, платёжное поручение --------------------------------------------
TR_CREDIT_PAYMENT = {
    "transactionId": ID_CREDIT_PAYMENT,
    "paymentId": "cbs-tb-92-9999900013",
    "creditDebitIndicator": "Credit",
    "status": "Booked",
    "documentNumber": "1003",
    "transactionTypeCode": "Платежное поручение",
    "documentProcessDate": "2026-09-15",
    "description": "Оплата по счёту 2 от 14.09.2026. НДС не облагается",
    "Amount": {"amount": 1500.5, "amountNat": 1500.5, "currency": "RUB"},
    "DebtorParty": {"inn": "9999900039", "name": PAYER_NAME},
    "DebtorAccount": {"schemeName": "RU.CBR.PAN", "identification": PAYER_ACCOUNT},
    "DebtorAgent": {
        "schemeName": "RU.CBR.BIK",
        "identification": "049999002",
        "accountIdentification": "30101810900000000002",
        "name": 'ПАО "Банк Примерный"',
    },
}

# --- приход, возврат по карте (банковский ордер), день раньше ---------------
TR_CREDIT_CARD = {
    "transactionId": ID_CREDIT_CARD,
    "paymentId": "cbs-tb-92-9999900014",
    "creditDebitIndicator": "Credit",
    "status": "Booked",
    "documentNumber": "1004",
    "transactionTypeCode": "Банковский ордер",
    "documentProcessDate": "2026-09-14",
    "description": (
        "Возврат товара(Терминал:SHOP EXAMPLE,UL TESTOVAYA 1,MOSCOW,RU,"
        "дата операции:14/09/2026 13:24,на сумму:250 RUB,карта 999999******0001)"
    ),
    "Amount": {"amount": 250.0, "amountNat": 250.0, "currency": "RUB"},
    "DebtorParty": {"inn": "9999900021", "name": BANK_NAME, "kpp": "999902001"},
    "DebtorAccount": {"schemeName": "RU.CBR.PAN", "identification": "99999810800000000002"},
    "DebtorAgent": {
        "schemeName": "RU.CBR.BIK",
        "identification": TOCHKA_BIC,
        "accountIdentification": "30101810745374525104",
        "name": BANK_NAME,
    },
}

# Банк отдаёт операции от новых к старым — фикстура повторяет этот порядок.
TRANSACTIONS = [TR_DEBIT_PAYMENT, TR_DEBIT_CARD, TR_CREDIT_PAYMENT, TR_CREDIT_CARD]


def build_account(account_id, currency="RUB", status="Active"):
    """Запись счёта в ответе GET /accounts."""
    return {
        "accountId": account_id,
        "currency": currency,
        "status": status,
        "accountType": "Business",
    }


class FakeResponse:
    """Минимальный двойник requests.Response."""

    def __init__(self, status_code, payload=None, text=None):
        self.status_code = status_code
        self._payload = payload
        if text is not None:
            self.text = text
        else:
            self.text = json.dumps(payload or {}, ensure_ascii=False)

    def json(self):
        if self._payload is None:
            raise ValueError("не JSON")
        return self._payload


def build_statement(status="Ready", **overrides):
    # accountId в ответе банка есть, но код его не читает: подменённый банк
    # подставляет фактический идентификатор счёта сам (см. _handler).
    data = {
        "statementId": STATEMENT_ID,
        "status": status,
        "startDateTime": "2026-09-10",
        "endDateTime": "2026-09-15",
        "startDateBalance": 100000.0,
        "endDateBalance": 51250.5,
        "Transaction": copy.deepcopy(TRANSACTIONS),
    }
    data.update(overrides)
    return data


@tagged("post_install", "-at_install")
class TestTochkaProvider(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.user.company_id
        cls.company_partner = cls.company.partner_id
        cls.acc_number = free_acc_number(cls.env, cls.company_partner)
        cls.account_id = "%s/%s" % (cls.acc_number, TOCHKA_BIC)
        cls.accounts = [build_account(cls.account_id)]
        cls.bank_account = cls.env["res.partner.bank"].create(
            {
                "acc_number": cls.acc_number,
                "partner_id": cls.company_partner.id,
            }
        )
        cls.journal = new_tochka_journal(cls.env, cls.company, cls.bank_account)
        cls.provider = cls.journal.online_bank_statement_provider_id
        cls.provider.write({"password": "тест.jwt.ключ", "statement_creation_mode": "monthly"})
        # Период заведомо в прошлом: провайдер обрезает будущие даты по сегодня,
        # и на будущем периоде банк бы ничего не вернул.
        cls.date_since = datetime(2026, 9, 10)
        cls.date_until = datetime(2026, 9, 16)

    # ------------------------------------------------------------------
    # Подмена HTTP-слоя
    # ------------------------------------------------------------------

    def _handler(self, statement=None, accounts=None, statuses=None):
        """Маршрутизатор ответов банка вместо requests.request."""
        statement = statement if statement is not None else build_statement()
        accounts = self.accounts if accounts is None else accounts
        account_id = self.account_id
        # statuses — очередь состояний для последовательных опросов выписки.
        queue = list(statuses or [])
        self.calls = []

        def handler(method, url, **kwargs):
            self.calls.append((method, url, kwargs))
            if "/statements/" in url:
                body = dict(statement, accountId=account_id)
                if queue:
                    body["status"] = queue.pop(0)
                return FakeResponse(200, {"Data": {"Statement": [body]}})
            if url.endswith("/statements"):
                return FakeResponse(
                    200,
                    {"Data": {"Statement": {"statementId": STATEMENT_ID, "status": "Created"}}},
                )
            if url.endswith("/accounts"):
                return FakeResponse(200, {"Data": {"Account": accounts}})
            raise AssertionError("неожиданный запрос: %s %s" % (method, url))

        return mock.patch.object(requests, "request", side_effect=handler)

    def _obtain(self, **kwargs):
        with self._handler(**kwargs):
            return self.provider._obtain_statement_data(self.date_since, self.date_until)

    def _set_account_number(self, value):
        """Подменить «Номер счёта»: поле related, напрямую не пишется."""
        field = self.provider._fields["account_number"]
        self.env.cache.set(self.provider, field, value)

    def _line(self, lines, unique_import_id):
        """Строка по идентификатору операции банка."""
        for line in lines:
            if line.get("unique_import_id") == unique_import_id:
                return line
        raise AssertionError("строка %s не найдена" % unique_import_id)

    # ------------------------------------------------------------------
    # Регистрация сервиса
    # ------------------------------------------------------------------

    def test_service_registered(self):
        services = dict(self.provider._get_available_services())
        self.assertIn("tochka", services)
        self.assertEqual(self.provider.service, "tochka")

    # ------------------------------------------------------------------
    # Разбор операций
    # ------------------------------------------------------------------

    def test_lines_order_and_count(self):
        lines, _values = self._obtain()
        self.assertEqual(len(lines), 4)
        # Строки идут по возрастанию даты, как при импорте файла выписки.
        self.assertEqual([line["date"].date().isoformat() for line in lines][0], "2026-09-14")
        self.assertEqual([line["sequence"] for line in lines], [1, 2, 3, 4])

    def test_debit_payment_mapping(self):
        lines, _values = self._obtain()
        line = self._line(lines, ID_DEBIT_PAYMENT)
        self.assertEqual(line["amount"], -50000.0, "расход должен быть с минусом")
        self.assertEqual(line["date"], datetime(2026, 9, 15))
        # Имя (50 символов) и назначение в лимиты укладываются — обрезки нет.
        self.assertEqual(
            line["payment_ref"],
            "#25: %s | %s"
            % (
                TR_DEBIT_PAYMENT["CreditorParty"]["name"],
                TR_DEBIT_PAYMENT["description"],
            ),
        )
        self.assertEqual(line["partner_name"], PAYEE_NAME)
        # У расхода сторона — получатель.
        self.assertEqual(line["account_number"], PAYEE_ACCOUNT)
        self.assertEqual(line["transaction_type"], "Платежное поручение")
        self.assertEqual(json.loads(line["raw_data"])["paymentId"], TR_DEBIT_PAYMENT["paymentId"])

    def test_credit_payment_mapping(self):
        lines, _values = self._obtain()
        line = self._line(lines, ID_CREDIT_PAYMENT)
        self.assertEqual(line["amount"], 1500.5, "приход должен быть с плюсом")
        self.assertEqual(line["partner_name"], PAYER_NAME)
        # У прихода сторона — плательщик.
        self.assertEqual(line["account_number"], PAYER_ACCOUNT)
        self.assertTrue(line["payment_ref"].startswith("#1003: %s | " % PAYER_NAME))

    def test_card_purchase_mapping(self):
        """Карточная покупка: контрагент — банк, назначение с реквизитами карты."""
        lines, _values = self._obtain()
        line = self._line(lines, ID_DEBIT_CARD)
        self.assertEqual(line["amount"], -500.0)
        self.assertEqual(line["transaction_type"], "Банковский ордер")
        self.assertEqual(line["partner_name"], BANK_NAME)
        self.assertTrue(
            line["payment_ref"].startswith("#1002: %s | Покупка товара" % BANK_NAME)
        )

    def test_card_refund_mapping(self):
        lines, _values = self._obtain()
        line = self._line(lines, ID_CREDIT_CARD)
        self.assertEqual(line["amount"], 250.0, "возврат по карте — приход")
        self.assertEqual(line["date"], datetime(2026, 9, 14))

    def test_payment_ref_format_and_limits(self):
        """Формат назначения: «#номер: контрагент | описание» с обрезкой по лимитам."""
        long_transaction = copy.deepcopy(TR_DEBIT_PAYMENT)
        long_transaction["CreditorParty"]["name"] = "Я" * 120
        long_transaction["description"] = "О" * 500
        lines, _values = self._obtain(
            statement=build_statement(Transaction=[long_transaction])
        )
        payment_ref = lines[0]["payment_ref"]
        self.assertTrue(payment_ref.startswith("#25: "))
        self.assertIn(" | ", payment_ref)
        self.assertEqual(payment_ref, "#25: %s | %s" % ("Я" * 50, "О" * 200))
        self.assertLessEqual(len(payment_ref), 300)
        # Имя контрагента отдельным полем режется по 100 символов.
        self.assertEqual(len(lines[0]["partner_name"]), 100)

    # ------------------------------------------------------------------
    # Остатки
    # ------------------------------------------------------------------

    def test_balances(self):
        lines, values = self._obtain()
        self.assertEqual(values["balance_start"], 100000.0)
        self.assertEqual(values["balance_end_real"], 51250.5)
        total = sum(line["amount"] for line in lines)
        self.assertAlmostEqual(
            values["balance_start"] + total, values["balance_end_real"], places=2
        )

    def test_balances_omitted_on_other_period(self):
        """Банк отдал период не тот, что просили — остатки не подставляем."""
        statement = build_statement(startDateTime="2026-09-01", endDateTime="2026-09-15")
        _lines, values = self._obtain(statement=statement)
        self.assertEqual(values, {})

    def test_balances_omitted_when_absent(self):
        statement = build_statement()
        statement.pop("startDateBalance")
        _lines, values = self._obtain(statement=statement)
        self.assertEqual(values, {})

    # ------------------------------------------------------------------
    # Сборка accountId
    # ------------------------------------------------------------------

    def test_account_id_appends_bic(self):
        self.assertEqual(self.provider._tochka_account_id(), self.account_id)

    def test_account_id_splits_glued_number(self):
        """Odoo чистит «/» из номера — 29 цифр разрезаем обратно на счёт и БИК."""
        self._set_account_number(self.acc_number + TOCHKA_BIC)
        self.assertEqual(self.provider._tochka_account_id(), self.account_id)

    def test_account_id_keeps_explicit_bic(self):
        explicit = "%s/%s" % (self.acc_number, OTHER_BIC)
        self._set_account_number(explicit)
        self.assertEqual(self.provider._tochka_account_id(), explicit)

    def test_account_id_takes_bic_from_bank(self):
        Bank = self.env["res.bank"]
        bank = Bank.search([("bic", "=", OTHER_BIC)], limit=1) or Bank.create(
            {"name": "Банк тестовый", "bic": OTHER_BIC}
        )
        self.bank_account.bank_id = bank
        self.assertEqual(
            self.provider._tochka_account_id(), "%s/%s" % (self.acc_number, OTHER_BIC)
        )

    def test_account_not_available(self):
        with self.assertRaises(UserError) as error:
            self._obtain(accounts=[build_account(FOREIGN_ACCOUNT_ID)])
        message = str(error.exception)
        self.assertIn("недоступен", message)
        self.assertIn(FOREIGN_ACCOUNT_ID, message)

    def test_account_matched_by_number_when_bic_differs(self):
        """Тот же счёт с другим БИК — берём вариант банка, а не падаем."""
        other = [build_account("%s/%s" % (self.acc_number, OTHER_BIC))]
        lines, _values = self._obtain(accounts=other)
        self.assertEqual(len(lines), 4)

    def test_no_accounts_at_all(self):
        with self.assertRaises(UserError) as error:
            self._obtain(accounts=[])
        self.assertIn("ReadStatements", str(error.exception))

    # ------------------------------------------------------------------
    # Отсечение повторов
    # ------------------------------------------------------------------

    def test_second_pull_creates_nothing(self):
        """Повторная загрузка того же периода не задваивает строки выписки."""
        domain = [("journal_id", "=", self.journal.id)]
        Line = self.env["account.bank.statement.line"]
        with self._handler():
            self.provider._pull(self.date_since, self.date_until)
        first = Line.search_count(domain)
        self.assertEqual(first, 4)
        with self._handler():
            self.provider._pull(self.date_since, self.date_until)
        self.assertEqual(Line.search_count(domain), first, "строки задвоились")

    # ------------------------------------------------------------------
    # Ошибки
    # ------------------------------------------------------------------

    def test_statement_never_ready(self):
        with mock.patch(_MODULE + ".TOCHKA_POLL_ATTEMPTS", 2), mock.patch(
            _MODULE + ".TOCHKA_POLL_DELAY", 0
        ):
            with self.assertRaises(UserError) as error:
                self._obtain(statuses=["Processing", "Processing"])
        message = str(error.exception)
        self.assertIn("Processing", message)
        self.assertIn("ещё раз", message)

    def test_statement_unexpected_status(self):
        with self.assertRaises(UserError) as error:
            self._obtain(statuses=["Error"])
        self.assertIn("Error", str(error.exception))

    def test_unauthorized(self):
        def handler(method, url, **kwargs):
            if url.endswith("/accounts"):
                return FakeResponse(401, {"Errors": [{"message": "invalid token"}]})
            raise AssertionError("до этого запроса дойти не должно")

        with mock.patch.object(requests, "request", side_effect=handler):
            with self.assertRaises(UserError) as error:
                self.provider._obtain_statement_data(self.date_since, self.date_until)
        message = str(error.exception)
        self.assertIn("JWT-ключ", message)
        self.assertIn("ReadStatements", message)
        self.assertNotIn(self.provider.password, message, "ключ утёк в сообщение")

    def test_forbidden_and_rate_limit_and_server_error(self):
        for status_code, expected in (
            (403, "JWT-ключ"),
            (404, "404"),
            (429, "429"),
            (503, "503"),
        ):
            def handler(method, url, code=status_code, **kwargs):
                return FakeResponse(code, {"Errors": [{"message": "нет"}]})

            with mock.patch.object(requests, "request", side_effect=handler):
                with self.assertRaises(UserError) as error:
                    self.provider._obtain_statement_data(self.date_since, self.date_until)
            self.assertIn(expected, str(error.exception))

    def test_certificate_error(self):
        def handler(method, url, **kwargs):
            raise requests.exceptions.SSLError("certificate verify failed")

        with mock.patch.object(requests, "request", side_effect=handler):
            with self.assertRaises(UserError) as error:
                self.provider._obtain_statement_data(self.date_since, self.date_until)
        message = str(error.exception)
        self.assertIn("сертификат", message.lower())
        self.assertIn("Минцифры", message)

    def test_timeout(self):
        def handler(method, url, **kwargs):
            raise requests.exceptions.Timeout()

        with mock.patch.object(requests, "request", side_effect=handler):
            with self.assertRaises(UserError) as error:
                self.provider._obtain_statement_data(self.date_since, self.date_until)
        self.assertIn("не ответил", str(error.exception))

    def test_missing_key(self):
        self.provider.password = False
        with mock.patch.object(requests, "request") as request:
            with self.assertRaises(UserError) as error:
                self.provider._obtain_statement_data(self.date_since, self.date_until)
            request.assert_not_called()
        self.assertIn("JWT-ключ", str(error.exception))

    # ------------------------------------------------------------------
    # Сертификат
    # ------------------------------------------------------------------

    def test_certificate_chain_written_and_removed(self):
        """PEM из карточки уходит в verify и удаляется после запросов."""
        self.provider.certificate_chain = (
            "-----BEGIN CERTIFICATE-----\nтест\n-----END CERTIFICATE-----"
        )
        with self._handler():
            self.provider._obtain_statement_data(self.date_since, self.date_until)
        paths = {kwargs.get("verify") for _method, _url, kwargs in self.calls}
        self.assertEqual(len(paths), 1, "набор сертификатов должен быть один на заход")
        path = paths.pop()
        self.assertTrue(str(path).endswith(".pem"))
        self.assertFalse(os.path.exists(path), "временный файл сертификата не удалён")

    def test_system_trust_without_certificate(self):
        self.provider.certificate_chain = False
        with self._handler():
            self.provider._obtain_statement_data(self.date_since, self.date_until)
        self.assertEqual({kwargs.get("verify") for _m, _u, kwargs in self.calls}, {True})

    # ------------------------------------------------------------------
    # Период
    # ------------------------------------------------------------------

    def test_period_upper_bound_is_inclusive_for_bank(self):
        """Каркас даёт верхнюю границу исключающей, банку нужен последний день."""
        with self._handler():
            self.provider._obtain_statement_data(self.date_since, self.date_until)
        posted = [kwargs for method, url, kwargs in self.calls if url.endswith("/statements")]
        payload = posted[0]["json"]["Data"]["Statement"]
        self.assertEqual(payload["startDateTime"], "2026-09-10")
        self.assertEqual(payload["endDateTime"], "2026-09-15")
        self.assertEqual(payload["accountId"], self.account_id)

    def test_future_period_is_not_requested(self):
        lines, values = self._obtain_future()
        self.assertEqual(lines, [])
        self.assertEqual(values, {})

    def _obtain_future(self):
        def handler(method, url, **kwargs):
            raise AssertionError("будущий период у банка не спрашиваем")

        with mock.patch.object(requests, "request", side_effect=handler):
            return self.provider._obtain_statement_data(
                datetime(2099, 1, 1), datetime(2099, 1, 2)
            )

    # ------------------------------------------------------------------
    # Расписание: часы суток
    # ------------------------------------------------------------------

    def _local_hour(self, moment, tz_name="Europe/Moscow"):
        """Местный час момента, заданного наивным UTC."""
        return utc.localize(moment).astimezone(timezone(tz_name)).hour

    def test_run_hours_default_is_five_times_a_day(self):
        self.assertEqual(self.provider.tochka_run_hours, "9,12,15,18,21")
        self.assertEqual(self.provider._tochka_hours(), [9, 12, 15, 18, 21])

    def test_run_hours_tolerates_garbage(self):
        """Пробелы, точки с запятой, повторы и часы вне 0–23 не ломают разбор."""
        self.provider.tochka_run_hours = " 9 ; 12,12 ,, 25, -1, вечером, 21 "
        self.assertEqual(self.provider._tochka_hours(), [9, 12, 21])

    def test_next_run_within_day(self):
        """08:30 по Москве → ближайший запуск в 09:00 (06:00 UTC)."""
        self.provider.tz = "Europe/Moscow"
        self.assertEqual(
            self.provider._tochka_next_run_after(datetime(2026, 9, 17, 5, 30)),
            datetime(2026, 9, 17, 6, 0),
        )

    def test_next_run_is_strictly_later(self):
        """Ровно в час запуска берётся следующий, иначе расписание встанет."""
        self.provider.tz = "Europe/Moscow"
        self.assertEqual(
            self.provider._tochka_next_run_after(datetime(2026, 9, 17, 6, 0)),
            datetime(2026, 9, 17, 9, 0),
        )

    def test_next_run_crosses_midnight(self):
        """После 21 часа следующий запуск — 9 утра следующего дня."""
        self.provider.tz = "Europe/Moscow"
        self.assertEqual(
            self.provider._tochka_next_run_after(datetime(2026, 9, 17, 18, 30)),
            datetime(2026, 9, 18, 6, 0),
        )

    def test_next_run_uses_provider_timezone(self):
        """Тот же список часов в поясе Екатеринбурга даёт другие моменты UTC."""
        self.provider.tz = "Asia/Yekaterinburg"  # UTC+5
        self.assertEqual(
            self.provider._tochka_next_run_after(datetime(2026, 9, 17, 3, 0)),
            datetime(2026, 9, 17, 4, 0),  # 09:00 местного времени
        )

    def test_next_run_falls_back_to_user_timezone(self):
        """Пояс карточки пуст — считаем по поясу пользователя."""
        self.provider.tz = False
        self.env.user.tz = "Asia/Yekaterinburg"
        self.assertEqual(
            self.provider._tochka_next_run_after(datetime(2026, 9, 17, 3, 0)),
            datetime(2026, 9, 17, 4, 0),
        )

    def test_next_run_falls_back_to_company_timezone(self):
        """Пусты и карточка, и пользователь — берём пояс компании."""
        self.provider.tz = False
        self.env.user.tz = False
        self.company_partner.tz = "Asia/Yekaterinburg"
        self.assertEqual(
            self.provider._tochka_next_run_after(datetime(2026, 9, 17, 3, 0)),
            datetime(2026, 9, 17, 4, 0),
        )

    def test_next_run_unknown_timezone_is_utc(self):
        """Непонятный пояс не роняет расписание: часы считаются по UTC.

        Пояс — поле выбора, «мусор» в него обычным write не запишешь, поэтому
        неопознанный пояс изображается отказом самой библиотеки поясов.
        """
        self.provider.tz = "Europe/Moscow"
        with mock.patch(
            _MODULE + ".timezone", side_effect=UnknownTimeZoneError("Нет/Такого/Пояса")
        ):
            self.assertEqual(
                self.provider._tochka_next_run_after(datetime(2026, 9, 17, 5, 30)),
                datetime(2026, 9, 17, 9, 0),  # 09:00 UTC: пояс не применился
            )

    def test_schedule_next_run_moves_to_next_hour(self):
        """После захода в 09:00 МСК следующий — 12:00 МСК, отметка сдвигается."""
        self.provider.write(
            {
                "tz": "Europe/Moscow",
                "tochka_run_hours": "9,12,15,18,21",
                "next_run": datetime(2026, 9, 17, 6, 0),
            }
        )
        self.provider._schedule_next_run()
        self.assertEqual(self.provider.last_successful_run, datetime(2026, 9, 17, 6, 0))
        self.assertEqual(self.provider.next_run, datetime(2026, 9, 17, 9, 0))

    def test_schedule_next_run_crosses_midnight(self):
        """Заход в 21:00 МСК → следующий в 09:00 МСК следующего дня."""
        self.provider.write(
            {
                "tz": "Europe/Moscow",
                "tochka_run_hours": "9,12,15,18,21",
                "next_run": datetime(2026, 9, 17, 18, 0),
            }
        )
        self.provider._schedule_next_run()
        self.assertEqual(self.provider.next_run, datetime(2026, 9, 18, 6, 0))

    def test_empty_run_hours_falls_back_to_interval(self):
        """Часы не заданы — работает расписание каркаса по интервалу."""
        self.provider.write(
            {
                "tochka_run_hours": "",
                "interval_type": "hours",
                "interval_number": 4,
                "next_run": datetime(2026, 9, 17, 6, 0),
            }
        )
        self.provider._schedule_next_run()
        self.assertEqual(self.provider.last_successful_run, datetime(2026, 9, 17, 6, 0))
        self.assertEqual(self.provider.next_run, datetime(2026, 9, 17, 10, 0))

    def test_garbage_run_hours_fall_back_and_warn(self):
        """Полностью нечитаемые часы: интервал каркаса + предупреждение в журнал."""
        self.provider.write(
            {
                "tochka_run_hours": "по будням",
                "interval_type": "hours",
                "interval_number": 1,
                "next_run": datetime(2026, 9, 17, 6, 0),
            }
        )
        with self.assertLogs(_MODULE, level="WARNING") as logs:
            self.provider._schedule_next_run()
        self.assertEqual(self.provider.next_run, datetime(2026, 9, 17, 7, 0))
        self.assertTrue(
            any("Часы запуска" in message for message in logs.output),
            "в журнал приложения не попало предупреждение о часах запуска",
        )

    def test_adjust_schedule_keeps_future_run(self):
        """Ближайший запуск ещё не наступил — расписание не двигаем."""
        self.provider.tz = "Europe/Moscow"
        planned = fields.Datetime.now() + timedelta(days=1)
        self.provider.next_run = planned
        self.provider._adjust_schedule()
        self.assertEqual(self.provider.next_run, planned)

    def test_adjust_schedule_catches_up_missed_runs(self):
        """Простой в три дня: «Следующий запуск» подтягивается к последнему часу."""
        self.provider.tz = "Europe/Moscow"
        now = fields.Datetime.now()
        self.provider.next_run = now - timedelta(days=3)
        self.provider._adjust_schedule()
        next_run = self.provider.next_run
        self.assertLess(next_run, now, "догнали дальше текущего момента")
        self.assertGreater(next_run, now - timedelta(days=1), "догнали не до конца")
        self.assertGreaterEqual(
            self.provider._tochka_next_run_after(next_run),
            now,
            "следующий за подтянутым час должен быть уже в будущем",
        )
        self.assertIn(self._local_hour(next_run), [9, 12, 15, 18, 21])

    def test_update_schedule_shows_hours(self):
        """В списке провайдеров видно часы Точки, а не «1 Hour(s)» каркаса."""
        self.provider.tochka_run_hours = "9,12,15,18,21"
        self.assertEqual(
            self.provider.update_schedule,
            "Ежедневно в 09:00, 12:00, 15:00, 18:00, 21:00",
        )

    def test_update_schedule_keeps_framework_text_without_hours(self):
        self.provider.write(
            {"tochka_run_hours": "", "interval_type": "hours", "interval_number": 2}
        )
        self.assertIn("2", self.provider.update_schedule)

    # ------------------------------------------------------------------
    # Начало периода по факту (догрузка пропущенного)
    # ------------------------------------------------------------------

    def _add_line(self, day, amount=100.0):
        """Строка выписки в журнале провайдера на указанную дату."""
        return self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.journal.id,
                "date": day,
                "payment_ref": "тест %s" % day,
                "amount": amount,
            }
        )

    def _scheduled_date_since(self, asked):
        """Начало периода так, как его посчитает запланированная загрузка."""
        scheduled = self.provider.with_context(scheduled=True)
        return scheduled._get_statement_date_since(asked)

    def test_period_start_uses_last_statement_line(self):
        """Начало периода — по последней строке журнала минус запас перекрытия."""
        now = fields.Datetime.now()
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        self._add_line((now - timedelta(days=10)).date())
        self.provider.write(
            {
                "statement_creation_mode": "daily",
                "tochka_overlap_days": 2,
                "tochka_max_backfill_days": 0,  # без ограничения
            }
        )
        self.assertEqual(
            self._scheduled_date_since(midnight), midnight - timedelta(days=12)
        )

    def test_period_start_never_shrinks_framework_period(self):
        """Каркас просит период глубже факта — берём его, а не сужаем."""
        now = fields.Datetime.now()
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        self._add_line(now.date())
        self.provider.write(
            {
                "statement_creation_mode": "daily",
                "tochka_overlap_days": 2,
                "tochka_max_backfill_days": 0,
            }
        )
        asked = midnight - timedelta(days=20)
        self.assertEqual(self._scheduled_date_since(asked), asked)

    def test_period_start_limited_by_max_backfill(self):
        """Долгий простой: глубже предельной глубины догрузки не заходим.

        Последняя строка изображается подменой метода, а не записью: строка
        выписки сорокадневной давности — это проводка в закрытом периоде, и на
        копии рабочей базы её создание упёрлось бы в дату блокировки учёта.
        """
        now = fields.Datetime.now()
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        self.provider.write(
            {
                "statement_creation_mode": "daily",
                "tochka_overlap_days": 2,
                "tochka_max_backfill_days": 10,
            }
        )
        with mock.patch.object(
            type(self.provider),
            "_tochka_last_line_start",
            return_value=midnight - timedelta(days=42),
        ):
            self.assertEqual(
                self._scheduled_date_since(midnight), midnight - timedelta(days=10)
            )

    def test_period_start_on_empty_journal_keeps_framework(self):
        """Первая загрузка: журнал пуст — период целиком за каркасом."""
        now = fields.Datetime.now()
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        self.provider.statement_creation_mode = "daily"
        self.assertFalse(
            self.env["account.bank.statement.line"].search_count(
                [("journal_id", "=", self.journal.id)]
            )
        )
        self.assertEqual(
            self._scheduled_date_since(midnight + timedelta(hours=6)), midnight
        )

    def test_period_start_untouched_for_manual_pull(self):
        """Загрузка по кнопке берёт ровно тот период, что задал человек."""
        now = fields.Datetime.now()
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        self._add_line((now - timedelta(days=10)).date())
        self.provider.write(
            {"statement_creation_mode": "daily", "tochka_overlap_days": 2}
        )
        self.assertEqual(self.provider._get_statement_date_since(midnight), midnight)

    def test_scheduled_pull_covers_missed_days(self):
        """Сбой на три дня: следующая загрузка спрашивает банк с пропущенного дня."""
        now = fields.Datetime.now()
        today = now.date()
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        self._add_line(today - timedelta(days=3))
        self.provider.write(
            {
                "statement_creation_mode": "daily",
                "tochka_overlap_days": 1,
                "tochka_max_backfill_days": 0,
            }
        )
        with self._handler(statement=build_statement(Transaction=[])):
            self.provider.with_context(scheduled=True)._pull(
                midnight, midnight + timedelta(hours=6)
            )
        ordered = [
            kwargs["json"]["Data"]["Statement"]["startDateTime"]
            for method, url, kwargs in self.calls
            if method == "POST" and url.endswith("/statements")
        ]
        self.assertEqual(ordered[0], (today - timedelta(days=4)).isoformat())
        self.assertEqual(ordered[-1], today.isoformat())
        self.assertEqual(
            len(ordered), 5, "должно быть пять суток: четыре пропущенных и сегодня"
        )
