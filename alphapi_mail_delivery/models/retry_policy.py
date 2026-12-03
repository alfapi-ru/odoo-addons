# -*- coding: utf-8 -*-
"""Правила повтора: что считать временным отказом и через сколько повторять.

Чистые функции без ORM: их проверяют тесты на строках из настоящего журнала
(tests/test_policy.py), и их можно звать откуда угодно — из обработчика отказа,
из подбора осиротевших писем, из консоли при разборе инцидента.

Почему разбор по тексту. Ядро складывает причину отказа в ``failure_reason``
строкой исключения, а ``failure_type`` для любого ответа SMTP ставит один и тот
же — «unknown». Код ответа сервера (450 против 550) есть только в тексте, а
именно он и решает, повторять или нет.
"""
import re

# Лестница отсрочек в минутах: попытка N ждёт steps[N-1], дальше — последний шаг.
DEFAULT_STEPS = (2, 5, 15, 30, 60, 120)

# Типы отказа, которые повторной отправкой не лечатся: адрес пуст или негоден,
# получатель в чёрном списке / отписался / дубль (последние три — mass_mailing).
PERMANENT_FAILURE_TYPES = frozenset((
    'mail_email_invalid', 'mail_email_missing', 'mail_bl', 'mail_optout', 'mail_dup',
))
# «Не удалось подключиться к серверу исходящей почты»: ядро ставит этот тип,
# когда connect() упал до отправки. Сервер лежит или сеть моргнула — временно.
TRANSIENT_FAILURE_TYPES = frozenset(('mail_smtp',))

# Код ответа SMTP — три цифры, не хвост другого числа, IP-адреса или
# идентификатора: «(450, b'…» и «SMTPSenderRefused: 450» — да, «182:4501» — нет.
_CODE_TRANSIENT = re.compile(r'(?<![\w.])(?:421|450|451|452)(?![\w.])')
_CODE_PERMANENT = re.compile(r'(?<![\w.])5[0-5]\d(?![\w.])')
# Расширенный код состояния (RFC 3463): класс 4 — временно, 5 — навсегда.
# IP-адрес, начинающийся с «5.» или «4.», не подходит: за третьей группой
# у него идёт точка.
_ENHANCED_TRANSIENT = re.compile(r'(?<![\w.])4\.\d{1,3}\.\d{1,3}(?![\w.])')
_ENHANCED_PERMANENT = re.compile(r'(?<![\w.])5\.\d{1,3}\.\d{1,3}(?![\w.])')

# Словесные признаки временного отказа, когда кода в тексте нет: троттлинг,
# обрыв соединения, таймаут, недоступный сервер, «письмо-сирота» ядра.
_TRANSIENT_WORDS = re.compile(
    r'too much mail|too many|try again|try later|temporar|\brate\b|ratelimit|throttl'
    r'|greylist'
    r'|error without exception|без исключения'
    r'|smtpserverdisconnected|connection unexpectedly closed'
    r'|timed? ?out|connection refused|connection reset|broken pipe'
    r'|network is unreachable|no route to host'
    r'|name or service not known|temporary failure in name resolution',
    re.IGNORECASE,
)


def is_transient_failure(failure_reason, failure_type=None):
    """Стоит ли повторять отправку письма с такой причиной отказа.

    Порядок проверок важен: сначала тип отказа (он точнее текста), потом код
    ответа (450 «попозже» против 550 «такого адреса нет»), и только если кода
    нет — слова. Строка с кодом 5xx временной не считается, даже если рядом
    написано «try again»: сервер уже сказал «навсегда».
    """
    if failure_type in PERMANENT_FAILURE_TYPES:
        return False
    if failure_type in TRANSIENT_FAILURE_TYPES:
        return True
    text = failure_reason if isinstance(failure_reason, str) else str(failure_reason or '')
    if not text.strip():
        return False
    if _CODE_TRANSIENT.search(text) or _ENHANCED_TRANSIENT.search(text):
        return True
    if _CODE_PERMANENT.search(text) or _ENHANCED_PERMANENT.search(text):
        return False
    return bool(_TRANSIENT_WORDS.search(text))


def retry_delay(attempt, steps=DEFAULT_STEPS):
    """Минуты отсрочки перед попыткой номер ``attempt`` (1 — первая повторная).

    За пределами лестницы повторяется последний шаг: «дальше каждые 120 мин».
    """
    steps = tuple(steps) or DEFAULT_STEPS
    index = max(int(attempt), 1) - 1
    return steps[index] if index < len(steps) else steps[-1]


def parse_steps(raw):
    """Лестница из строки настройки «2,5,15,30,60,120» → кортеж минут.

    Разделители — запятая, точка с запятой, пробел. Мусор, пустота, ноль или
    отрицательное число → None: решать, что делать с негодной настройкой,
    должен тот, кто её читает (там есть заводское значение и журнал).
    """
    if raw in (None, False, ''):
        return None
    try:
        steps = tuple(int(part) for part in re.split(r'[\s,;]+', str(raw).strip()) if part)
    except (TypeError, ValueError):
        return None
    if not steps or any(step < 1 for step in steps):
        return None
    return steps
