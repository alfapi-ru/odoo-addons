# -*- coding: utf-8 -*-
import logging
from datetime import timedelta

from . import models

_logger = logging.getLogger(__name__)

# (xmlid планировщика, период). Обе записи в ядре помечены noupdate="1", поэтому
# data-файлом их не перенастроить — при установке значения молча остаются
# прежними (проверено на рабочей базе). Правим через ORM.
CRONS = (
    # Обработчик очереди: порция уходит раз в минуту, иначе за час копится
    # всё и уходит тем самым залпом, от которого модуль защищает.
    ('mail.ir_cron_mail_scheduler_action', 1, 'minutes'),
    # Планировщик писем событий: напоминание, назначенное на 02:30, при
    # часовом периоде уходило в 03:06.
    ('event.event_mail_scheduler', 5, 'minutes'),
)


def post_init_hook(cr, registry):
    """Учащить штатные планировщики.

    Выключенный планировщик намеренно не включаем: установка модуля не должна
    будить отправку писем на базе, где её выключили нарочно. Меняется только
    период; ближайший запуск подтягивается, если он дальше нового периода, —
    иначе после установки очередь ждала бы старого часового срока.

    Пишем через ``try_write``, а не ``write``. Обычный ``write`` берёт
    блокировку строки NOWAIT, и если планировщик прямо сейчас выполняется,
    ``_try_lock`` делает ``rollback`` ВСЕЙ транзакции (ir_cron.py, _try_lock)
    и только потом бросает UserError. Хук живёт в транзакции установки:
    откатились бы колонки alphapi_retry_* и параметры, а модуль числился бы
    установленным — UndefinedColumn на каждом письме. ``try_write`` берёт ту же
    блокировку под savepoint и при конфликте просто возвращает False.
    Повторный upgrade не поможет: post_init на «-u» не выполняется, поэтому
    при отказе — только руками.
    """
    from odoo import api, fields, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    for xmlid, number, unit in CRONS:
        cron = env.ref(xmlid, raise_if_not_found=False)
        if not cron:
            _logger.warning(
                'Планировщик %s не найден — расписание оставлено как есть. '
                'Поправьте вручную: Настройки → Технические → Планировщики.', xmlid)
            continue
        vals = {}
        if (cron.interval_number, cron.interval_type) != (number, unit):
            vals.update(interval_number=number, interval_type=unit)
        soon = fields.Datetime.now() + timedelta(minutes=number)
        if cron.nextcall and cron.nextcall > soon:
            vals['nextcall'] = soon
        if not vals:
            continue
        was = '%s %s, ближайший запуск %s' % (
            cron.interval_number, cron.interval_type, cron.nextcall)
        if not cron.try_write(vals):
            _logger.warning(
                'Планировщик %s сейчас выполняется, расписание не изменено '
                '(нужно %s %s). Поправьте вручную: Настройки → Технические → '
                'Планировщики.', xmlid, number, unit)
            continue
        _logger.info('Планировщик %s: было %s → стало %s %s',
                     xmlid, was, number, unit)
