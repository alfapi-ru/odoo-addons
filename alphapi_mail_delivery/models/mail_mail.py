# -*- coding: utf-8 -*-
"""Повторная отправка при временном отказе и темп очереди.

Зачем. Релей отвечает 450 «too much mail», когда очередь уходит залпом. Ядро
Odoo 16 такое письмо переводит в «Ошибка доставки» и больше к нему не
возвращается: ``process_email_queue`` берёт только «Исходящие». Письмо человеку
пропадает без следа, если никто не откроет Технические → Письма.

Точки врезки — три, все через super:

* ``_postprocess_sent_message`` — единственное место, куда ядро приходит с
  типом отказа: из ``_send`` (любая ошибка SMTP → «unknown», код ответа только
  в тексте) и из ``send`` (не удалось подключиться → «mail_smtp»). Зовётся ДО
  покомандной фиксации в ``_send``, поэтому возврат письма в очередь ложится в
  ту же фиксацию, что и сам отказ, — нет окна, в котором письмо висит «в
  ошибке». Сам ``_send`` не трогаем: сторонний модуль может копировать его
  целиком (такая сборка встречалась), и врезка в него на этой базе потерялась бы.
* ``process_email_queue`` — вход планировщика. Здесь подбираются осиротевшие
  письма (обрыв SMTP-сессии пробрасывается из ``_send`` наверх, до
  ``_postprocess`` ядро не доходит, письмо остаётся с текстом «Error without
  exception…», а фиксирует его курсор планировщика) и отмеряется порция на
  заход. Явный список id не ограничивается.
* ``mark_outgoing`` — ручное «Повторить» в форме письма и в списке: человек
  сказал «с чистого листа».

Чего не трогаем: успешные письма (ядро само ставит «Отправлено» и удаляет
auto_delete), постоянные отказы (5xx, пустой или негодный адрес — повтор их не
лечит), следы рассылок mailing.trace (ядро mass_mailing отметит результат при
удачной отправке).
"""
import logging
from datetime import timedelta

from odoo import api, fields, models

from .retry_policy import PERMANENT_FAILURE_TYPES, is_transient_failure, retry_delay

_logger = logging.getLogger(__name__)

# Столько берёт ядро в process_email_queue. Порция выбирается из того же
# множества: иначе при очереди длиннее лимита ядро (порядок id desc) и мы
# (сроки, старые id) взяли бы разные письма, пересечение вышло бы пустым и не
# уходило бы ничего.
CORE_QUEUE_LIMIT = 10000
# Письмо, записанное меньше минуты назад, может прямо сейчас отправляться
# соседним воркером — «Error without exception» у него штатное промежуточное
# состояние, а не сирота. Такое не трогаем.
ORPHAN_QUIET_MINUTES = 1


class MailMail(models.Model):
    _inherit = 'mail.mail'

    alphapi_retry_count = fields.Integer(
        'Повторных попыток', default=0, copy=False, readonly=True,
        help='Сколько раз письмо возвращалось в очередь после временного отказа '
             'почтового сервера.')
    alphapi_retry_since = fields.Datetime(
        'Первый временный отказ', copy=False, readonly=True,
        help='От этого момента отсчитывается срок, после которого повторы прекращаются.')

    def init(self):
        super().init()
        # Подбор осиротевших писем каждую минуту ищет «Ошибка доставки» за
        # последние сутки; без частичного индекса это просмотр всей таблицы.
        self._cr.execute("""
            CREATE INDEX IF NOT EXISTS mail_mail_alphapi_exception_write_date_idx
                ON mail_mail (write_date) WHERE state = 'exception'
        """)

    # ------------------------------------------------------------------
    # Врезка 1: разбор отказа
    # ------------------------------------------------------------------
    def _postprocess_sent_message(self, success_pids, failure_reason=False, failure_type=None):
        """Ядро сначала делает своё (уведомления, auto_delete, следы рассылок),
        потом мы решаем, вернуть ли письмо в очередь."""
        result = super()._postprocess_sent_message(
            success_pids, failure_reason=failure_reason, failure_type=failure_type)
        if failure_type:
            self._alphapi_retry_after_failure(success_pids, failure_reason, failure_type)
        return result

    def _alphapi_retry_after_failure(self, success_pids, failure_reason, failure_type):
        settings = self.env['ir.config_parameter']._alphapi_mail_delivery_settings()
        if not settings['enabled']:
            return
        # exists(): ядро уже могло удалить auto_delete-письмо с негодным адресом.
        # Причину берём из аргумента, а если ядро её не передало (обрыв
        # соединения в send) — из самого письма, туда она записана.
        failed = self.exists().filtered(
            lambda mail: mail.state == 'exception'
            and is_transient_failure(failure_reason or mail.failure_reason, failure_type))
        if failed:
            failed._alphapi_schedule_retry(
                settings, fields.Datetime.now(), success_pids=success_pids)

    # ------------------------------------------------------------------
    # Врезка 2: заход очереди
    # ------------------------------------------------------------------
    @api.model
    def process_email_queue(self, ids=None):
        """Заход планировщика: подобрать сирот, отправить не больше порции.

        С явным списком id — поведение ядра без ограничений: так зовут
        отправку «сейчас» из мастеров и скриптов, и там порция ни к чему.
        """
        if ids:
            return super().process_email_queue(ids=ids)
        settings = self.env['ir.config_parameter']._alphapi_mail_delivery_settings()
        if not settings['enabled']:
            return super().process_email_queue(ids=ids)
        now = fields.Datetime.now()
        try:
            # Отказ подбора не должен останавливать саму очередь: откатываем
            # до точки сохранения и шлём, что созрело.
            with self.env.cr.savepoint():
                self._alphapi_requeue_orphans(settings, now)
        except Exception:  # noqa: BLE001 — журналируем и идём дальше
            _logger.exception('Подбор осиротевших писем не удался, очередь отправляем без него')
        batch_ids = self._alphapi_queue_batch(settings, now)
        if not batch_ids:
            return None
        return super().process_email_queue(ids=batch_ids)

    @api.model
    def _alphapi_queue_domain(self, now):
        """Тот же отбор, что у ядра: «Исходящие» без срока или с наступившим."""
        domain = [
            ('state', '=', 'outgoing'),
            '|', ('scheduled_date', '=', False), ('scheduled_date', '<=', now),
        ]
        if 'filters' in self._context:
            domain.extend(self._context['filters'])
        return domain

    @api.model
    def _alphapi_queue_batch(self, settings, now):
        """Id писем на этот заход: не больше порции.

        Сначала письма без срока (их создали «отправить как можно скорее»),
        потом по сроку, внутри — по id. Порция берётся из того множества,
        которое возьмёт ядро (см. CORE_QUEUE_LIMIT).
        """
        limit = settings['queue_batch']
        pool_ids = self.search(self._alphapi_queue_domain(now), limit=CORE_QUEUE_LIMIT).ids
        if len(pool_ids) <= limit:
            return pool_ids
        chosen = self.search(
            [('id', 'in', pool_ids), ('scheduled_date', '=', False)],
            order='id asc', limit=limit).ids
        if len(chosen) < limit:
            chosen += self.search(
                [('id', 'in', pool_ids), ('scheduled_date', '!=', False)],
                order='scheduled_date asc, id asc', limit=limit - len(chosen)).ids
        _logger.info(
            'Очередь писем: отправляем %s из %s созревших, остальные — следующими заходами',
            len(chosen), len(pool_ids))
        return chosen

    @api.model
    def _alphapi_requeue_orphans(self, settings, now):
        """Вернуть в очередь письма, до которых разбор отказа не дошёл.

        Берём только «Ошибка доставки» с записью старше минуты (соседний
        воркер) и не старше окна «сдаёмся». Письмо, у которого первый отказ
        уже вышел за окно, не трогаем и не журналируем повторно: предупреждение
        о нём ушло в момент, когда мы сдались.
        """
        window_start = now - timedelta(hours=settings['give_up_hours'])
        domain = [
            ('state', '=', 'exception'),
            ('write_date', '<=', now - timedelta(minutes=ORPHAN_QUIET_MINUTES)),
            ('write_date', '>=', window_start),
            ('failure_type', 'not in', list(PERMANENT_FAILURE_TYPES)),
            '|', ('alphapi_retry_since', '=', False), ('alphapi_retry_since', '>=', window_start),
        ]
        if 'filters' in self._context:
            domain.extend(self._context['filters'])
        candidates = self.sudo().search(domain, order='id asc')
        orphans = candidates.filtered(
            lambda mail: is_transient_failure(mail.failure_reason, mail.failure_type))
        if orphans:
            _logger.info('Очередь писем: подобрано %s писем с временным отказом без разбора',
                         len(orphans))
            orphans._alphapi_schedule_retry(settings, now)

    # ------------------------------------------------------------------
    # Возврат в очередь
    # ------------------------------------------------------------------
    def _alphapi_schedule_retry(self, settings, now, success_pids=None):
        """Вернуть письма в «Исходящие» со сроком по лестнице отсрочек.

        Первый отказ — ``alphapi_retry_since``, если уже есть; иначе момент
        записи отказа (для сирот — когда ядро его зафиксировало, для свежего —
        сейчас). Когда с него прошло больше окна, сдаёмся: письмо остаётся в
        «Ошибка доставки», в журнал — предупреждение.

        ``success_pids`` — партнёры, которым ядро письмо уже отдало до отказа
        (в одном mail.mail до 50 адресатов, ``_send`` шлёт каждому отдельно и
        на первом отказе останавливается). Их снимаем с письма, иначе повтор
        разослал бы им дубли. Если после этого адресатов не осталось, в очередь
        не возвращаем.

        Известный предел: ядро сообщает успех ТОЛЬКО по партнёрам. Если письмо
        ушло по ``email_to``, а потом упал партнёр, повтор отправит ``email_to``
        ещё раз — из ``_postprocess_sent_message`` этот случай не различим.
        Сироты (обрыв сессии) идут на повтор целиком: кому письмо успело уйти,
        ядро в этом случае не говорит.
        """
        give_up = timedelta(hours=settings['give_up_hours'])
        done_ids = {getattr(pid, 'id', pid) for pid in (success_pids or ())}
        for mail in self.sudo():
            since = mail.alphapi_retry_since or mail.write_date or now
            if now - since >= give_up:
                _logger.warning(
                    'Письмо %s «%s»: временные отказы длятся дольше %s ч (с %s), '
                    'больше не повторяем — письмо остаётся в «Ошибка доставки». '
                    'Последняя причина: %s',
                    mail.id, mail.subject, settings['give_up_hours'], since,
                    mail.failure_reason)
                continue
            attempt = mail.alphapi_retry_count + 1
            delay = retry_delay(attempt, settings['retry_steps'])
            vals = {
                'state': 'outgoing',
                'scheduled_date': now + timedelta(minutes=delay),
                'alphapi_retry_count': attempt,
                'alphapi_retry_since': since,
            }
            delivered = done_ids & set(mail.recipient_ids.ids)
            if delivered:
                if not mail.email_to and delivered >= set(mail.recipient_ids.ids):
                    # Слать больше некому — письмо фактически доставлено всем,
                    # ставим то, что поставило бы ядро. Оставить его в «Ошибке»
                    # нельзя: через минуту подбор сирот вернул бы его в очередь
                    # уже без success_pids, и повтор ушёл бы всем дублем.
                    mail.write({'state': 'sent', 'failure_reason': False})
                    _logger.info(
                        'Письмо %s «%s»: все адресаты письмо уже получили, '
                        'отмечаем отправленным', mail.id, mail.subject)
                    continue
                vals['recipient_ids'] = [(3, pid) for pid in sorted(delivered)]
            mail.write(vals)
            _logger.info(
                'Письмо %s «%s»: временный отказ, попытка %s через %s мин%s. Причина: %s',
                mail.id, mail.subject, attempt, delay,
                ', %s адресатов уже получили и сняты' % len(delivered) if delivered else '',
                (mail.failure_reason or '')[:300])
            mail._alphapi_reset_notifications()

    def _alphapi_reset_notifications(self):
        """Снять красный конверт: уведомление письма, которое ждёт повтора, —
        снова «готово к отправке». При удачной отправке ядро поставит «Отправлено»
        (оно берёт все уведомления письма не в sent/canceled). Отскок (bounce)
        не трогаем — это ответ получателя, а не наш отказ."""
        notifications = self.env['mail.notification'].sudo().search([
            ('notification_type', '=', 'email'),
            ('mail_mail_id', 'in', self.ids),
            ('notification_status', '=', 'exception'),
        ])
        if not notifications:
            return
        notifications.write({
            'notification_status': 'ready',
            'failure_type': False,
            'failure_reason': False,
        })
        # Ядро только что разослало в шину «у сообщения ошибка» — шлём вслед
        # актуальное состояние, иначе конверт в Discuss останется красным до
        # перезагрузки страницы.
        messages = notifications.mail_message_id.filtered(lambda m: m.is_thread_message())
        if messages:
            messages._notify_message_notification_update()

    # ------------------------------------------------------------------
    # Врезка 3: ручной повтор
    # ------------------------------------------------------------------
    def mark_outgoing(self):
        """«Повторить» руками — с чистого листа: счётчик, точка отсчёта и наш
        срок отсрочки снимаются, письмо уходит следующим заходом очереди."""
        retried = self.filtered(lambda mail: mail.alphapi_retry_count or mail.alphapi_retry_since)
        result = super().mark_outgoing()
        if retried:
            retried.write({
                'alphapi_retry_count': 0,
                'alphapi_retry_since': False,
                'scheduled_date': False,
            })
        return result
