# -*- coding: utf-8 -*-
"""Повторная отправка при временном отказе.

Проверяется наш распорядок, а не почтовый тракт Odoo: соединение с почтовым
сервером подменено целиком, наружу ничего не уходит.
"""
import smtplib
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.alphapi_mail_delivery.models.ir_config_parameter import (
    DEFAULT_QUEUE_BATCH, DEFAULT_RETRY_STEPS, KEY_QUEUE_BATCH, KEY_RETRY_STEPS,
)
from odoo.addons.alphapi_mail_delivery.models.retry_policy import is_transient_failure

from .common import MUTED, REAL_450_EN, REAL_DISCONNECT, REAL_ORPHAN, DeliveryCase, refused


@tagged('post_install', '-at_install')
class TestRetry(DeliveryCase):

    # ------------------------------------------------------------------
    # Путь (а): отказ дошёл до _postprocess_sent_message
    # ------------------------------------------------------------------
    def test_450_returns_mail_to_queue_and_clears_envelope(self):
        """450 → «Исходящее» со сроком через 2 мин, счётчик 1, конверт снят."""
        mail, notification = self.create_notified_mail()
        before = fields.Datetime.now()
        with self.mock_smtp(outcome=refused(450)), mute_logger(*MUTED):
            mail.send()

        self.assertEqual(mail.state, 'outgoing')
        self.assertEqual(mail.alphapi_retry_count, 1)
        self.assertTrue(mail.alphapi_retry_since)
        self.assert_delay(mail, before, minutes=2)
        self.assertIn('450', mail.failure_reason or '',
                      'причину последнего отказа оставляем на письме — она видна, пока ждём')

        notification.invalidate_recordset()
        self.assertEqual(notification.notification_status, 'ready')
        self.assertFalse(notification.failure_type)
        self.assertFalse(notification.failure_reason)

    def test_ladder_then_success(self):
        """Второй отказ — 5 мин, счётчик 2; затем удачная отправка — «Отправлено»."""
        mail, notification = self.create_notified_mail()
        with self.mock_smtp(outcome=refused(450)), mute_logger(*MUTED):
            mail.send()
            before = fields.Datetime.now()
            mail.send()  # состояние «Исходящее», срок send() не смотрит
        self.assertEqual(mail.alphapi_retry_count, 2)
        self.assert_delay(mail, before, minutes=5)

        with self.mock_smtp() as sent:
            mail.send()
        self.assertEqual(len(sent), 1)
        self.assertEqual(mail.state, 'sent')
        self.assertFalse(mail.failure_reason)
        self.assertEqual(mail.alphapi_retry_count, 2, 'история попыток остаётся на письме')
        notification.invalidate_recordset()
        self.assertEqual(notification.notification_status, 'sent')

    def test_partial_success_retries_only_failed_recipients(self):
        """Три партнёра, первому ушло, на втором 450: в повтор идут второй и
        третий, первому дубль не уходит."""
        # Имена с номером: ядро шлёт партнёрам в порядке res.partner._order,
        # и порядок отказа должен быть предсказуем.
        partners = self.env['res.partner'].create([
            {'name': 'Тест: получатель 1', 'email': 'first.test@example.com'},
            {'name': 'Тест: получатель 2', 'email': 'second.test@example.com'},
            {'name': 'Тест: получатель 3', 'email': 'third.test@example.com'},
        ])
        first, second, third = partners
        mail, notifications = self.create_notified_mail(partners=partners)

        def outcome(message):
            return refused(450) if second.email in str(message.get('To', '')) else None

        with self.mock_smtp(outcome=outcome) as sent, mute_logger(*MUTED):
            mail.send()
        self.assertEqual(len(sent), 1, 'до отказа успел уйти только первый')
        self.assertEqual(mail.state, 'outgoing')
        self.assertEqual(mail.alphapi_retry_count, 1)
        self.assertEqual(mail.recipient_ids, second | third,
                         'получивший письмо снят с адресатов')
        notifications.invalidate_recordset()
        self.assertEqual(notifications.mapped('notification_status'), ['sent', 'ready', 'ready'])

        with self.mock_smtp() as sent:
            mail.send()
        self.assertEqual(len(sent), 2)
        recipients = ' '.join(str(message.get('To', '')) for message in sent)
        self.assertNotIn(first.email, recipients, 'первому письмо второй раз не уходит')
        self.assertIn(second.email, recipients)
        self.assertIn(third.email, recipients)
        self.assertEqual(mail.state, 'sent')
        notifications.invalidate_recordset()
        self.assertEqual(set(notifications.mapped('notification_status')), {'sent'})

    def test_all_recipients_delivered_marks_mail_sent(self):
        """Отказ пришёл, когда все партнёры письмо уже получили (email_to нет):
        письмо — «Отправлено», а не «Ошибка», иначе подбор сирот разослал бы
        дубли. Из _send такое не собрать, зовём разбор отказа напрямую."""
        partners = self.env['res.partner'].create([
            {'name': 'Тест: получатель 1', 'email': 'first.test@example.com'},
            {'name': 'Тест: получатель 2', 'email': 'second.test@example.com'},
        ])
        mail, notifications = self.create_notified_mail(partners=partners)
        mail.write({'state': 'exception', 'failure_reason': REAL_450_EN})
        mail._postprocess_sent_message(
            success_pids=list(partners), failure_reason=REAL_450_EN, failure_type='unknown')
        self.assertEqual(mail.state, 'sent')
        self.assertFalse(mail.failure_reason)
        self.assertEqual(mail.alphapi_retry_count, 0, 'повтора не было — нечего считать')
        self.assertEqual(mail.recipient_ids, partners, 'адресаты не тронуты')
        notifications.invalidate_recordset()
        self.assertEqual(set(notifications.mapped('notification_status')), {'sent'})

    def test_connection_failure_is_transient(self):
        """Не подключились к серверу (ядро: mail_smtp на всю пачку) — повтор."""
        mail = self.create_mail()
        with self.mock_smtp(connect_outcome=ConnectionRefusedError(111, 'Connection refused')), \
                mute_logger(*MUTED):
            mail.send()
        self.assertEqual(mail.state, 'outgoing')
        self.assertEqual(mail.alphapi_retry_count, 1)

    def test_550_stays_in_exception(self):
        """Постоянный отказ ядро оставляет как есть, мы не вмешиваемся."""
        mail, notification = self.create_notified_mail()
        with self.mock_smtp(outcome=refused(550)), mute_logger(*MUTED):
            mail.send()
        self.assertEqual(mail.state, 'exception')
        self.assertEqual(mail.alphapi_retry_count, 0)
        self.assertFalse(mail.alphapi_retry_since)
        notification.invalidate_recordset()
        self.assertEqual(notification.notification_status, 'exception')

    def test_gives_up_after_window(self):
        """Прошли сутки с первого отказа — письмо остаётся в «Ошибка доставки»."""
        mail = self.create_mail()
        mail.write({
            'alphapi_retry_count': 6,
            'alphapi_retry_since': fields.Datetime.now() - timedelta(hours=25),
        })
        with self.mock_smtp(outcome=refused(450)), mute_logger(*MUTED):
            mail.send()
        self.assertEqual(mail.state, 'exception')
        self.assertEqual(mail.alphapi_retry_count, 6, 'после «сдаёмся» попытки не считаем')

    def test_switch_off_returns_core_behaviour(self):
        self.set_settings(enabled=False)
        mail = self.create_mail()
        with self.mock_smtp(outcome=refused(450)), mute_logger(*MUTED):
            mail.send()
        self.assertEqual(mail.state, 'exception')
        self.assertEqual(mail.alphapi_retry_count, 0)

    # ------------------------------------------------------------------
    # Путь (б): сирота — обрыв сессии пробросился мимо _postprocess
    # ------------------------------------------------------------------
    def test_orphan_is_picked_up_by_queue_run(self):
        mail = self.create_mail()
        # Не assertRaises: в Odoo 16 он оборачивает блок в cr.savepoint() и при
        # исключении откатывает его — запись ядра «exception + Error without
        # exception» исчезла бы, и письмо осталось бы outgoing. На проде отката
        # нет: process_email_queue глотает исключение, курсор крона коммитит.
        raised = False
        with self.mock_smtp(outcome=smtplib.SMTPServerDisconnected(REAL_DISCONNECT)), \
                mute_logger(*MUTED):
            try:
                mail.send()
            except smtplib.SMTPServerDisconnected:
                raised = True
        self.assertTrue(raised, 'обрыв сессии должен пробрасываться из send(), как в ядре')
        self.assertEqual(mail.state, 'exception')
        # Ядро оставило письмо с текстом, записанным ДО отправки. Текст
        # переводимый (зависит от языка пользователя планировщика), поэтому
        # сверяем не букву, а то, что классификатор его узнаёт: иначе и на
        # проде подбор такое письмо пропустит.
        self.assertTrue(
            is_transient_failure(mail.failure_reason, mail.failure_type),
            'классификатор не узнал текст сироты: %r' % mail.failure_reason)

        # Свежая запись — возможно, письмо прямо сейчас у соседнего воркера.
        self.age(mail, minutes=0)
        with self.mock_smtp():
            self.run_queue(mail)
        self.assertEqual(mail.state, 'exception', 'свежую запись не трогаем')

        # Отлежалось — подбираем.
        self.age(mail, minutes=3)
        before = fields.Datetime.now()
        with self.mock_smtp():
            self.run_queue(mail)
        self.assertEqual(mail.state, 'outgoing')
        self.assertEqual(mail.alphapi_retry_count, 1)
        self.assertTrue(mail.alphapi_retry_since)
        self.assert_delay(mail, before, minutes=2)

    def test_orphan_older_than_window_is_left_alone(self):
        """Сирота старше окна «сдаёмся» — не наша: её уже некому ждать."""
        mail = self.create_mail()
        mail.write({'state': 'exception', 'failure_reason': REAL_ORPHAN})
        self.age(mail, minutes=25 * 60)
        with self.mock_smtp():
            self.run_queue(mail)
        self.assertEqual(mail.state, 'exception')
        self.assertEqual(mail.alphapi_retry_count, 0)

    def test_given_up_mail_is_not_swept_back(self):
        """Письмо, на котором сдались (точка отсчёта старше окна), подбор
        не возвращает — иначе повторы шли бы вечно."""
        mail = self.create_mail()
        mail.write({
            'state': 'exception',
            'failure_reason': REAL_ORPHAN,
            'alphapi_retry_count': 8,
            'alphapi_retry_since': fields.Datetime.now() - timedelta(hours=26),
        })
        self.age(mail, minutes=5)
        with self.mock_smtp():
            self.run_queue(mail)
        self.assertEqual(mail.state, 'exception')
        self.assertEqual(mail.alphapi_retry_count, 8)

    # ------------------------------------------------------------------
    # Ручной повтор
    # ------------------------------------------------------------------
    def test_manual_retry_starts_over(self):
        mail = self.create_mail()
        mail.write({
            'state': 'exception',
            'failure_reason': REAL_ORPHAN,
            'scheduled_date': fields.Datetime.now() + timedelta(hours=2),
            'alphapi_retry_count': 8,
            'alphapi_retry_since': fields.Datetime.now() - timedelta(hours=26),
        })
        mail.action_retry()
        self.assertEqual(mail.state, 'outgoing')
        self.assertEqual(mail.alphapi_retry_count, 0)
        self.assertFalse(mail.alphapi_retry_since)
        self.assertFalse(mail.scheduled_date, 'наш срок отсрочки снят — уйдёт следующим заходом')

    def test_manual_retry_keeps_foreign_schedule(self):
        """Срок, который ставили не мы, ручной повтор не трогает."""
        later = fields.Datetime.now() + timedelta(days=1)
        mail = self.create_mail(scheduled_date=later)
        mail.write({'state': 'exception', 'failure_reason': 'AssertionError: odd'})
        mail.action_retry()
        self.assertEqual(mail.state, 'outgoing')
        self.assertEqual(mail.scheduled_date, later)

    # ------------------------------------------------------------------
    # Настройки
    # ------------------------------------------------------------------
    def test_broken_settings_fall_back(self):
        """Мусор в параметре не останавливает отправку: берём заводское."""
        self.Param.sudo().set_param(KEY_QUEUE_BATCH, 'сорок')
        self.Param.sudo().set_param(KEY_RETRY_STEPS, 'две, пять')
        settings = self.Param._alphapi_mail_delivery_settings()
        self.assertEqual(settings['queue_batch'], DEFAULT_QUEUE_BATCH)
        self.assertEqual(settings['retry_steps'], DEFAULT_RETRY_STEPS)

    def test_missing_settings_fall_back(self):
        self.Param.sudo().search([('key', '=like', 'alphapi_mail_delivery.%')]).unlink()
        settings = self.Param._alphapi_mail_delivery_settings()
        self.assertTrue(settings['enabled'])
        self.assertEqual(settings['queue_batch'], DEFAULT_QUEUE_BATCH)
        self.assertEqual(settings['give_up_hours'], 24)
