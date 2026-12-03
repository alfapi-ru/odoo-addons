# -*- coding: utf-8 -*-
"""Классификатор отказов и лестница отсрочек — чистые функции на настоящих строках."""
from odoo.tests import tagged
from odoo.tests.common import BaseCase

from odoo.addons.alphapi_mail_delivery.models.retry_policy import (
    DEFAULT_STEPS, is_transient_failure, parse_steps, retry_delay,
)

from .common import REAL_450_EN, REAL_450_RU, REAL_DISCONNECT, REAL_ORPHAN

PERMANENT_550 = (
    "('Mail Delivery Failed', \"Mail delivery failed via SMTP server 'smtp.example.com'.\\n"
    "SMTPRecipientsRefused: {'user@example.com': (550, b'5.1.1 <user@example.com>: "
    "Recipient address rejected: User unknown in virtual mailbox table')}\")"
)
PERMANENT_553 = ("SMTPSenderRefused: (553, b'5.7.1 <sender@example.com>: Sender address "
                 "rejected: not owned by user', 'sender@example.com')")
PERMANENT_554 = "SMTPDataError: (554, b'5.7.1 Message rejected: spam')"


@tagged('post_install', '-at_install')
class TestPolicy(BaseCase):

    # ------------------------------------------------------------------
    # Временные — то, что 21.09.2026 осталось висеть в «Ошибка доставки»
    # ------------------------------------------------------------------
    def test_real_strings_are_transient(self):
        for reason in (REAL_450_RU, REAL_450_EN, REAL_ORPHAN, REAL_DISCONNECT):
            with self.subTest(reason=reason):
                self.assertTrue(is_transient_failure(reason, 'unknown'))

    def test_transient_codes_and_words(self):
        samples = (
            "SMTPRecipientsRefused: {'user@example.com': (451, b'4.3.0 Temporary lookup failure')}",
            "SMTPResponseException: (421, b'4.7.0 Try again later, closing connection')",
            "SMTPRecipientsRefused: {'user@example.com': (452, b'4.5.3 Too many recipients')}",
            "OSError: [Errno 113] No route to host",
            "TimeoutError: [Errno 110] Connection timed out",
            "ConnectionRefusedError: [Errno 111] Connection refused",
            "socket.timeout: timed out",
            "SMTPServerDisconnected: please run connect() first",
            "Rate limit exceeded, retry later",
        )
        for reason in samples:
            with self.subTest(reason=reason):
                self.assertTrue(is_transient_failure(reason, 'unknown'))

    def test_connection_failure_type_is_transient_whatever_the_text(self):
        """mail_smtp — «не удалось подключиться»: текст может быть любым."""
        self.assertTrue(is_transient_failure('что угодно', 'mail_smtp'))
        self.assertTrue(is_transient_failure(False, 'mail_smtp'))

    # ------------------------------------------------------------------
    # Постоянные — повтор не лечит
    # ------------------------------------------------------------------
    def test_permanent_codes(self):
        for reason in (PERMANENT_550, PERMANENT_553, PERMANENT_554):
            with self.subTest(reason=reason):
                self.assertFalse(is_transient_failure(reason, 'unknown'))

    def test_permanent_code_beats_transient_words(self):
        """«try again» рядом с 5xx не делает отказ временным."""
        self.assertFalse(is_transient_failure(
            "SMTPDataError: (554, b'5.7.1 Rejected, try again with a valid sender')",
            'unknown'))

    def test_permanent_failure_types(self):
        for failure_type in ('mail_email_invalid', 'mail_email_missing', 'mail_bl',
                             'mail_optout', 'mail_dup'):
            with self.subTest(failure_type=failure_type):
                self.assertFalse(is_transient_failure(REAL_450_RU, failure_type))

    def test_unknown_text_is_not_transient(self):
        self.assertFalse(is_transient_failure('AssertionError: something odd', 'unknown'))
        self.assertFalse(is_transient_failure('', 'unknown'))
        self.assertFalse(is_transient_failure(False, None))

    def test_ip_address_is_not_a_status_code(self):
        """IP-адрес сервера в тексте — адрес, а не код ответа: решают код
        и слова рядом с ним."""
        # Адрес обязан начинаться на «5.»: так он похож на расширенный код
        # постоянного отказа 5.x.x, и тест ловит именно эту путаницу. Адрес
        # вымышленный и собран из частей, чтобы в коде не было литерала.
        server = ".".join(("5", "0", "0", "1"))
        self.assertFalse(is_transient_failure(
            "Mail delivery failed via SMTP server '%s'.\nSMTPDataError: "
            "(554, b'rejected')" % server, 'unknown'))
        self.assertTrue(is_transient_failure(
            "Mail delivery failed via SMTP server '%s'.\nOSError: "
            "[Errno 113] No route to host" % server, 'unknown'))

    # ------------------------------------------------------------------
    # Лестница
    # ------------------------------------------------------------------
    def test_retry_ladder(self):
        self.assertEqual([retry_delay(n) for n in range(1, 9)],
                         [2, 5, 15, 30, 60, 120, 120, 120])
        self.assertEqual(retry_delay(0), 2, 'нулевая попытка — как первая')
        self.assertEqual(retry_delay(3, (10,)), 10, 'одна ступень повторяется')

    def test_parse_steps(self):
        self.assertEqual(parse_steps('2,5,15,30,60,120'), DEFAULT_STEPS)
        self.assertEqual(parse_steps(' 1; 2  3 '), (1, 2, 3))
        for garbage in ('', None, False, 'две, пять', '0,5', '-1', ','):
            with self.subTest(garbage=garbage):
                self.assertIsNone(parse_steps(garbage))
