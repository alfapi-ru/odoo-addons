# -*- coding: utf-8 -*-
"""Общая часть тестов аддона.

Тесты могут гоняться на копии рабочей базы, поэтому:

* на демо-данные не опираемся, всё нужное создаём сами;
* наружу ни одно письмо уйти не должно — почтовый слой подменяется целиком
  (``mock_smtp``), настоящий SMTP не зовётся ни разу;
* заход очереди зовётся ТОЛЬКО с отбором по своим id (ключ контекста
  ``filters``, его понимает и ядро, и наша порция): без него он взял бы все
  исходящие письма базы.
"""
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.addons.base.models.ir_mail_server import IrMailServer, MailDeliveryException
from odoo.tests.common import TransactionCase

from odoo.addons.alphapi_mail_delivery.models.ir_config_parameter import (
    KEY_ENABLED, KEY_GIVE_UP_HOURS, KEY_QUEUE_BATCH, KEY_RETRY_STEPS,
)

# Строки отказов из журнала рабочей базы — ровно в том виде, в каком они
# лежат в failure_reason (адрес сервера и отправитель заменены условными).
# Ядро пишет туда tools.ustr(исключение), а это args
# исключения через перевод строки (exception_to_unicode), причём вложенное
# SMTPSenderRefused разворачивается так же: код, текст сервера, отправитель.
# Первая — как есть у пользователя планировщика с русским языком, вторая —
# та же форма без перевода.
REAL_450_RU = (
    "Ошибка Доставки Почты\nДоставка почты через SMTP сервер 'None' не удалась.\n"
    "SMTPSenderRefused 450\n4.7.1 Error: too much mail from 203.0.113.182\n"
    "notifications@example.com"
)
REAL_450_EN = (
    "Mail Delivery Failed\nMail delivery failed via SMTP server 'None'.\n"
    "SMTPSenderRefused 450\n4.7.1 Error: too much mail from 203.0.113.182\n"
    "notifications@example.com"
)
REAL_ORPHAN = ('Error without exception. Probably due to sending an email without '
               'computed recipients.')
REAL_DISCONNECT = 'Connection unexpectedly closed'

# Журнал, который ядро заполняет трассировками при каждом отказе: в тестах
# это ожидаемый шум.
MUTED = (
    'odoo.addons.mail.models.mail_mail',
)


def refused(code):
    """Исключение, которое ir.mail_server.send_email бросает при ответе SMTP.

    Args собраны так же, как в ядре (ir_mail_server.py, send_email): после
    tools.ustr в _send получается ровно прод-форма REAL_450_EN.
    """
    if code == 450:
        detail = ("SMTPSenderRefused 450\n4.7.1 Error: too much mail from "
                  "203.0.113.182\nnotifications@example.com")
    else:
        detail = ("SMTPRecipientsRefused {'delivery.test@example.com': (550, b'5.1.1 "
                  "<delivery.test@example.com>: Recipient address rejected: User unknown')}")
    return MailDeliveryException(
        'Mail Delivery Failed',
        "Mail delivery failed via SMTP server 'None'.\n%s" % detail)


class _FakeSmtpSession:
    """Пустышка вместо соединения с почтовым сервером."""

    def quit(self):
        return None


class DeliveryCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Mail = cls.env['mail.mail']
        cls.Param = cls.env['ir.config_parameter']
        cls.partner = cls.env['res.partner'].create({
            'name': 'Тест: получатель письма',
            'email': 'delivery.test@example.com',
        })

    def setUp(self):
        super().setUp()
        self.set_settings()

    # ------------------------------------------------------------------
    # Служебное
    # ------------------------------------------------------------------
    def set_settings(self, enabled=True, queue_batch=40, retry_steps='2,5,15,30,60,120',
                     give_up_hours=24):
        set_param = self.Param.sudo().set_param
        set_param(KEY_ENABLED, '1' if enabled else '0')
        set_param(KEY_QUEUE_BATCH, str(queue_batch))
        set_param(KEY_RETRY_STEPS, retry_steps)
        set_param(KEY_GIVE_UP_HOURS, str(give_up_hours))
        return self.Param._alphapi_mail_delivery_settings()

    @contextmanager
    def mock_smtp(self, outcome=None, connect_outcome=None):
        """Почтовый слой целиком. Возвращает список отданных сообщений.

        ``outcome`` — исключение, которое бросает send_email (None — успех),
        либо функция от сообщения, возвращающая исключение или None — для
        отказа на конкретном адресате;
        ``connect_outcome`` — исключение при подключении (ядро в этом случае
        ставит failure_type=mail_smtp всей пачке).
        """
        sent = []

        def _connect(server, *args, **kwargs):
            if connect_outcome is not None:
                raise connect_outcome
            return _FakeSmtpSession()

        def _send_email(server, message, *args, **kwargs):
            exc = outcome(message) if callable(outcome) else outcome
            if exc is not None:
                raise exc
            sent.append(message)
            return message.get('Message-Id') or '<test@localhost>'

        with patch.object(IrMailServer, 'connect', _connect), \
                patch.object(IrMailServer, 'send_email', _send_email):
            yield sent

    def run_queue(self, mails):
        """Заход очереди, ограниченный своими письмами."""
        return self.Mail.with_context(
            filters=[('id', 'in', mails.ids)]).process_email_queue()

    def age(self, mail, minutes):
        """Подвинуть write_date письма на `minutes` назад мимо ORM.

        В Odoo 16 write_date — это now() транзакции, а транзакция класса
        тестов одна на все тесты: «свежесть» записи нельзя проверять по
        настоящим часам, только выставляя дату явно.
        """
        self.env.flush_all()
        self.env.cr.execute(
            'UPDATE mail_mail SET write_date = %s WHERE id = %s',
            (fields.Datetime.now() - timedelta(minutes=minutes), mail.id))
        mail.invalidate_recordset(['write_date'])

    def assert_delay(self, mail, since, minutes):
        """Срок письма — `minutes` после момента `since` (с допуском на ход теста)."""
        self.assertTrue(mail.scheduled_date, 'письму со сроком повтора нужен срок')
        delta = mail.scheduled_date - since
        self.assertGreaterEqual(delta, timedelta(minutes=minutes))
        self.assertLess(delta, timedelta(minutes=minutes, seconds=30))

    # ------------------------------------------------------------------
    # Заготовки записей
    # ------------------------------------------------------------------
    def create_mail(self, **values):
        """Письмо в очереди с адресом в email_to (как у писем по шаблону)."""
        vals = {
            'subject': 'Письмо',
            'body_html': '<p>Текст</p>',
            'email_from': 'noreply@example.com',
            'email_to': 'delivery.test@example.com',
        }
        vals.update(values)
        return self.Mail.create(vals)

    def create_notified_mail(self, partners=None, **values):
        """Письмо-уведомление из чаттера: сообщение на контакте + уведомление
        каждому получателю, как их собирает ядро при message_post.

        Возвращает (письмо, уведомления в порядке партнёров).
        """
        partners = partners or self.partner
        message = self.env['mail.message'].create({
            'model': 'res.partner',
            'res_id': self.partner.id,
            'message_type': 'comment',
            'subtype_id': self.env.ref('mail.mt_comment').id,
            'subject': 'Письмо с уведомлением',
            'body': '<p>Текст</p>',
            'author_id': self.env.user.partner_id.id,
        })
        vals = {
            'mail_message_id': message.id,
            'body_html': '<p>Текст</p>',
            'email_from': 'noreply@example.com',
            'recipient_ids': [(6, 0, partners.ids)],
        }
        vals.update(values)
        mail = self.Mail.create(vals)
        notifications = self.env['mail.notification'].create([{
            'mail_message_id': message.id,
            'res_partner_id': partner.id,
            'notification_type': 'email',
            'notification_status': 'ready',
            'mail_mail_id': mail.id,
        } for partner in partners])
        return mail, notifications
