# -*- coding: utf-8 -*-
"""Темп очереди: не больше порции за заход, порядок — без срока, потом по сроку."""
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .common import DeliveryCase


@tagged('post_install', '-at_install')
class TestQueue(DeliveryCase):

    def _states(self, mails):
        mails.invalidate_recordset(['state'])
        return {
            'sent': len(mails.filtered(lambda m: m.state == 'sent')),
            'outgoing': len(mails.filtered(lambda m: m.state == 'outgoing')),
        }

    def test_queue_run_sends_no_more_than_batch(self):
        """100 писем в очереди, порция 40 → 40 ушло, 60 ждут следующего захода."""
        self.set_settings(queue_batch=40)
        mails = self.Mail.concat(*[self.create_mail(subject='Письмо %s' % i) for i in range(100)])

        with self.mock_smtp() as sent:
            self.run_queue(mails)
        self.assertEqual(len(sent), 40)
        self.assertEqual(self._states(mails), {'sent': 40, 'outgoing': 60})

        with self.mock_smtp() as sent:
            self.run_queue(mails)
        self.assertEqual(len(sent), 40)
        self.assertEqual(self._states(mails), {'sent': 80, 'outgoing': 20})

    def test_no_date_goes_before_due_date(self):
        """Письмо без срока уходит раньше письма с наступившим сроком, даже
        если создано позже."""
        self.set_settings(queue_batch=1)
        due = self.create_mail(
            subject='Со сроком', scheduled_date=fields.Datetime.now() - timedelta(minutes=10))
        asap = self.create_mail(subject='Без срока')
        with self.mock_smtp():
            self.run_queue(due | asap)
        self.assertEqual(asap.state, 'sent')
        self.assertEqual(due.state, 'outgoing')

    def test_due_dates_go_in_order(self):
        self.set_settings(queue_batch=1)
        now = fields.Datetime.now()
        later = self.create_mail(subject='Позже', scheduled_date=now - timedelta(minutes=1))
        earlier = self.create_mail(subject='Раньше', scheduled_date=now - timedelta(minutes=30))
        with self.mock_smtp():
            self.run_queue(later | earlier)
        self.assertEqual(earlier.state, 'sent')
        self.assertEqual(later.state, 'outgoing')

    def test_future_date_is_not_sent(self):
        """Письмо, ждущее повтора, порцией не подбирается до срока."""
        self.set_settings(queue_batch=10)
        waiting = self.create_mail(scheduled_date=fields.Datetime.now() + timedelta(minutes=2))
        with self.mock_smtp() as sent:
            self.run_queue(waiting)
        self.assertEqual(sent, [])
        self.assertEqual(waiting.state, 'outgoing')

    def test_explicit_ids_are_not_limited(self):
        """process_email_queue(ids=…) — как в ядре, без порции."""
        self.set_settings(queue_batch=2)
        mails = self.Mail.concat(*[self.create_mail() for _i in range(5)])
        with self.mock_smtp() as sent:
            self.Mail.process_email_queue(ids=mails.ids)
        self.assertEqual(len(sent), 5)

    def test_direct_send_is_not_limited(self):
        self.set_settings(queue_batch=2)
        mails = self.Mail.concat(*[self.create_mail() for _i in range(5)])
        with self.mock_smtp() as sent:
            mails.send()
        self.assertEqual(len(sent), 5)

    def test_switch_off_returns_core_behaviour(self):
        self.set_settings(enabled=False, queue_batch=2)
        mails = self.Mail.concat(*[self.create_mail() for _i in range(5)])
        with self.mock_smtp() as sent:
            self.run_queue(mails)
        self.assertEqual(len(sent), 5)
