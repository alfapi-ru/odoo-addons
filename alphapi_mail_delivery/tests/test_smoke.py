# -*- coding: utf-8 -*-
"""Дым: аддон встал, настройки на месте, планировщики перенастроены, главный
эффект виден."""
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.alphapi_mail_delivery.models.ir_config_parameter import (
    DEFAULT_GIVE_UP_HOURS, DEFAULT_QUEUE_BATCH, KEY_ENABLED, KEY_QUEUE_BATCH,
)

from .common import MUTED, DeliveryCase, refused


@tagged('post_install', '-at_install')
class TestSmoke(DeliveryCase):

    def test_settings_are_seeded(self):
        """Заводские настройки записаны при установке."""
        self.assertEqual(self.Param.sudo().get_param(KEY_ENABLED), '1')
        self.assertEqual(self.Param.sudo().get_param(KEY_QUEUE_BATCH), str(DEFAULT_QUEUE_BATCH))
        settings = self.Param._alphapi_mail_delivery_settings()
        self.assertTrue(settings['enabled'])
        self.assertEqual(settings['queue_batch'], DEFAULT_QUEUE_BATCH)
        self.assertEqual(settings['give_up_hours'], DEFAULT_GIVE_UP_HOURS)
        self.assertEqual(settings['retry_steps'], (2, 5, 15, 30, 60, 120))

    def test_new_fields_are_in_place(self):
        self.assertIn('alphapi_retry_count', self.Mail._fields)
        self.assertIn('alphapi_retry_since', self.Mail._fields)

    def test_crons_are_retuned(self):
        """post_init_hook участил штатные планировщики (записи в ядре noupdate)."""
        queue = self.env.ref('mail.ir_cron_mail_scheduler_action')
        self.assertEqual((queue.interval_number, queue.interval_type), (1, 'minutes'))
        events = self.env.ref('event.event_mail_scheduler')
        self.assertEqual((events.interval_number, events.interval_type), (5, 'minutes'))

    def test_main_effect_works(self):
        """Временный отказ возвращает письмо в очередь, а не хоронит его."""
        mail = self.create_mail()
        with self.mock_smtp(outcome=refused(450)), mute_logger(*MUTED):
            mail.send()
        self.assertEqual(mail.state, 'outgoing')
        self.assertEqual(mail.alphapi_retry_count, 1)
