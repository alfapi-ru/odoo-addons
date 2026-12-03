# -*- coding: utf-8 -*-
"""Настройки доставки — параметры системы с префиксом alphapi_mail_delivery.

Настройки общие на узел, а не на письмо или рассылку: лимит релея один на всю
систему, и лестница отсрочек — тоже свойство узла, а не письма. Поэтому
параметры системы, а не поля.

Где править: Настройки → Технические → Параметры → Параметры системы.
Чтение устойчиво к мусору: негодное значение заменяется заводским, в журнал
уходит предупреждение. Отправка писем не должна останавливаться из-за опечатки
в настройке.
"""
import logging

from odoo import api, models

from .retry_policy import DEFAULT_STEPS, parse_steps

_logger = logging.getLogger(__name__)

PREFIX = 'alphapi_mail_delivery.'

KEY_ENABLED = PREFIX + 'enabled'
KEY_QUEUE_BATCH = PREFIX + 'queue_batch'
KEY_RETRY_STEPS = PREFIX + 'retry_steps'
KEY_GIVE_UP_HOURS = PREFIX + 'give_up_hours'

DEFAULT_ENABLED = True
# Ниже лимита релея 60/мин с запасом на одиночные письма из чаттера, которые
# уходят мимо очереди (force_send после commit).
DEFAULT_QUEUE_BATCH = 40
DEFAULT_RETRY_STEPS = DEFAULT_STEPS
DEFAULT_GIVE_UP_HOURS = 24


def _to_bool(raw, default):
    """Выключатель. «Выключено» — только явно: 0 / false / нет / off / no."""
    if raw in (None, False, ''):
        return default
    return str(raw).strip().lower() not in ('0', 'false', 'нет', 'off', 'no')


def _to_int(raw, default, key, minimum=1):
    """Целое из параметра; при мусоре или значении ниже допустимого — заводское."""
    if raw in (None, False, ''):
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        _logger.warning('Параметр системы %s = %r не похож на целое число, беру заводское %s',
                        key, raw, default)
        return default
    if value < minimum:
        _logger.warning('Параметр системы %s = %s меньше допустимого %s, беру заводское %s',
                        key, value, minimum, default)
        return default
    return value


def _to_steps(raw, default, key):
    """Лестница отсрочек из параметра; при мусоре — заводская."""
    if raw in (None, False, ''):
        return default
    steps = parse_steps(raw)
    if not steps:
        _logger.warning(
            'Параметр системы %s = %r не похож на список минут вида «2,5,15», '
            'беру заводской %s', key, raw, ','.join(str(step) for step in default))
        return default
    return steps


class IrConfigParameter(models.Model):
    _inherit = 'ir.config_parameter'

    @api.model
    def _alphapi_mail_delivery_settings(self):
        """Настройки доставки одним словарём. Ни при каком содержимом параметров
        не падает — см. шапку файла."""
        get = self.sudo().get_param
        return {
            'enabled': _to_bool(get(KEY_ENABLED), DEFAULT_ENABLED),
            'queue_batch': _to_int(get(KEY_QUEUE_BATCH), DEFAULT_QUEUE_BATCH, KEY_QUEUE_BATCH),
            'retry_steps': _to_steps(get(KEY_RETRY_STEPS), DEFAULT_RETRY_STEPS, KEY_RETRY_STEPS),
            'give_up_hours': _to_int(
                get(KEY_GIVE_UP_HOURS), DEFAULT_GIVE_UP_HOURS, KEY_GIVE_UP_HOURS),
        }
