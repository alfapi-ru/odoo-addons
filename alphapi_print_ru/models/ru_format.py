# -*- coding: utf-8 -*-
"""Форматирование для российских печатных форм — общее для счёта и акта.

Всё, что требует форматирования (суммы через пробел, сумма прописью,
дата словами, склейка реквизитов, картинки в data-URI), считается здесь,
а не в QWeb — шаблоны остаются вёрсткой без логики.
"""
import base64
import re

import pytz
from markupsafe import Markup

MONTHS_RU = (
    'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря',
)

RUB_FORMS = ('рубль', 'рубля', 'рублей')
KOP_FORMS = ('копейка', 'копейки', 'копеек')

# Штатные названия единиц в бухгалтерский бланк не годятся: Odoo даёт
# «Часов» и «Единицы», а в счёте принято «ч» и «шт.».
UOM_SHORT = {
    'Units': 'шт.', 'Единицы': 'шт.',
    'Hours': 'ч', 'Часов': 'ч',
    'Days': 'дн.', 'Дни': 'дн.',
}

NBSP = ' '

# Тип картинки по первому символу base64 — так же угадывает штатный
# odoo.tools.image_data_uri. Для PNG/JPEG/GIF/WebP/SVG этого достаточно.
MIME_BY_B64_HEAD = {'/': 'jpeg', 'R': 'gif', 'i': 'png', 'P': 'svg+xml', 'U': 'webp'}

# Правовая форма перед ФИО, которая в расшифровку подписи не входит:
# «ИП Иванов Иван Иванович» -> «Иванов И.И.».
LEGAL_PREFIXES = {'ип', 'и.п.'}

# XML-пролог и DOCTYPE внутри HTML-документа не нужны — wkhtmltopdf на них спотыкается.
_SVG_PROLOGUE = re.compile(r'<\?xml[^>]*\?>|<!DOCTYPE[^>]*>', re.IGNORECASE | re.DOTALL)

# Открывающий тег корневого <svg ...> и его атрибуты размера. Lookbehind
# отсекает stroke-width / data-height и прочие составные имена.
_SVG_OPEN_TAG = re.compile(r'<svg\b([^>]*)>', re.IGNORECASE | re.DOTALL)
_SVG_VIEWBOX = re.compile(r'(?<![\w:-])viewBox\s*=\s*["\']([^"\']*)["\']', re.IGNORECASE)
_SVG_WIDTH = re.compile(r'(?<![\w:-])width\s*=\s*["\']([^"\']*)["\']', re.IGNORECASE)
_SVG_HEIGHT = re.compile(r'(?<![\w:-])height\s*=\s*["\']([^"\']*)["\']', re.IGNORECASE)
_SVG_LENGTH = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*(?:px)?\s*$')

# Высота логотипа в шапке — та же, что у <img> в report_layout_ru.xml.
LOGO_HEIGHT_PX = 36


def plural_ru(number, forms):
    """Падежная форма существительного при числе: 1 рубль, 2 рубля, 5 рублей."""
    number = abs(int(number))
    if 11 <= number % 100 <= 14:
        return forms[2]
    last = number % 10
    if last == 1:
        return forms[0]
    if 2 <= last <= 4:
        return forms[1]
    return forms[2]


def fmt_amount(value):
    """50000 -> '50 000,00' (разряды неразрывным пробелом, запятая как разделитель)."""
    text = '{:,.2f}'.format(value or 0.0).replace(',', ' ').replace('.', ',')
    return text.replace(' ', NBSP)


def fmt_qty(value):
    """1.0 -> '1', 10.4 -> '10,4' — как в бухгалтерских формах, без хвостовых нулей."""
    value = value or 0.0
    if float(value).is_integer():
        return str(int(value))
    return ('%g' % value).replace('.', ',')


def local_date(record, value):
    """Дата в часовом поясе, а не в UTC.

    Odoo хранит datetime в UTC, и подтверждение заказа вечером даёт, например,
    2026-09-07 20:08 UTC = 8 сентября по местному. Штатный отчёт печатает поле
    через t-field и переводит пояс сам; здесь дату собираем в Python, поэтому
    перевод нужен явный — иначе бланк расходится со штатной формой.

    Пояс: из контекста -> у печатающего пользователя -> у контрагента компании.
    Последнее звено важно для печати из крона или по API, где пояса нет.
    """
    if not value:
        return False
    tz_name = (record.env.context.get('tz')
               or record.env.user.tz
               or record.env.company.partner_id.tz)
    if tz_name:
        try:
            return pytz.timezone(tz_name).fromutc(value).date()
        except Exception:  # noqa: BLE001 — неизвестный пояс не должен ронять печать
            pass
    return value.date()


def fmt_date(date_value):
    """2026-09-07 -> '7 сентября 2026 г.'"""
    if not date_value:
        return ''
    return '%d %s %d г.' % (date_value.day, MONTHS_RU[date_value.month - 1], date_value.year)


def amount_in_words(value):
    """50000.0 -> 'Пятьдесят тысяч рублей 00 копеек'."""
    value = round(value or 0.0, 2)
    roubles = int(value)
    kopecks = int(round((value - roubles) * 100))
    if kopecks == 100:
        roubles += 1
        kopecks = 0
    try:
        from num2words import num2words
        words = num2words(roubles, lang='ru')
    except Exception:  # noqa: BLE001 — без num2words форма всё равно должна напечататься
        words = str(roubles)
    words = ' '.join(words.split())
    text = '%s %s %02d %s' % (
        words, plural_ru(roubles, RUB_FORMS), kopecks, plural_ru(kopecks, KOP_FORMS),
    )
    return text[:1].upper() + text[1:]


def image_src(value):
    """Binary-поле -> data-URI. Помощник image_data_uri в контексте отчёта
    может отсутствовать, поэтому собираем ссылку сами."""
    if not value:
        return ''
    if isinstance(value, bytes):
        value = value.decode('ascii')
    return 'data:image/%s;base64,%s' % (MIME_BY_B64_HEAD.get(value[:1], 'png'), value)


def image_raw(value):
    """Binary-поле (base64) -> байты. Битое содержимое -> пусто, печать не падает."""
    if not value:
        return b''
    try:
        return base64.b64decode(value)
    except Exception:  # noqa: BLE001
        return b''


def is_svg(raw):
    """Векторный логотип отличаем по содержимому, а не по расширению — его в поле нет."""
    head = raw.lstrip()[:600].lower()
    return head.startswith(b'<') and b'<svg' in head


def _svg_length(value):
    """'172' / '172px' -> 172.0; проценты, em, мусор -> None."""
    match = _SVG_LENGTH.match(value or '')
    return float(match.group(1)) if match else None


def _svg_size_attrs(attrs):
    """Атрибуты, которые надо дописать корневому <svg>, чтобы он печатался
    в размер шапки. Пустая строка — дописывать нечего.

    Два случая:
    - есть viewBox, нет width/height (штатный логотип этой базы, viewBox
      «0 0 172 40»): без размеров инлайн-SVG в WebKit растягивается на всю
      ширину ячейки — половина листа вместо 36 px. Дописываем высоту шапки
      и ширину по пропорции viewBox (36 × 172 ÷ 40 = 155);
    - есть width/height в пикселях, нет viewBox: CSS-высота такой SVG
      обрежет содержимое вместо масштабирования. Дописываем viewBox из
      width/height, дальше CSS масштабирует пропорционально.
    """
    has_width = _SVG_WIDTH.search(attrs)
    has_height = _SVG_HEIGHT.search(attrs)
    viewbox = _SVG_VIEWBOX.search(attrs)
    if viewbox and not (has_width or has_height):
        width = float(LOGO_HEIGHT_PX) * 172 / 40
        try:
            _x, _y, vb_w, vb_h = (float(piece) for piece in viewbox.group(1).replace(',', ' ').split())
            if vb_w > 0 and vb_h > 0:
                width = LOGO_HEIGHT_PX * vb_w / vb_h
        except ValueError:
            pass
        return ' width="%d" height="%d"' % (round(width), LOGO_HEIGHT_PX)
    if not viewbox and has_width and has_height:
        w_px = _svg_length(has_width.group(1))
        h_px = _svg_length(has_height.group(1))
        if w_px and h_px:
            return ' viewBox="0 0 %g %g"' % (w_px, h_px)
    return ''


def svg_inline(raw):
    """SVG как фрагмент разметки для вставки прямо в HTML (вместо <img>).

    АВАРИЙНЫЙ запасной путь, не штатный. Штатный путь шапки — растр в
    res.company.print_logo: wkhtmltopdf (Qt-WebKit) печатает <img> надёжно.
    Инлайн включается только пока print_logo пуст, а штатный logo — SVG,
    и печатает его с оговорками: шрифта Onest в контейнере нет, текст внутри
    SVG упадёт в DejaVu; dominant-baseline старый WebKit не понимает, и
    надпись «Альфа π» съезжает по вертикали. Лечится заливкой PNG в
    print_logo, а не правками здесь.

    Что делаем: убираем XML-пролог/DOCTYPE и дописываем корневому <svg>
    размеры (см. _svg_size_attrs), иначе он растянется на ширину ячейки.
    Возвращает Markup — QWeb выведет его через t-out без экранирования.
    Не SVG или не UTF-8 -> пустая строка, шапка печатается без логотипа.
    """
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        return ''
    text = _SVG_PROLOGUE.sub('', text).strip()
    if not text.lower().startswith('<svg'):
        return ''
    open_tag = _SVG_OPEN_TAG.match(text)
    if open_tag:
        extra = _svg_size_attrs(open_tag.group(1))
        if extra:
            text = '<svg%s%s>%s' % (open_tag.group(1), extra, text[open_tag.end():])
    return Markup(text)


def uom_short(uom):
    """Единица измерения кратко и по-русски: Hours -> «ч», Units -> «шт.».

    Русское имя спрашиваем, только если русский язык в базе включён: иначе
    Odoo бросает «Invalid language code: ru_RU», и акт не печатается вовсе
    (поймано прогоном на чистой базе). Штатные единицы узнаются и по
    английскому имени, так что без русского языка бланк не теряет ничего."""
    name_en = uom.with_context(lang='en_US').name or ''
    installed = dict(uom.env['res.lang'].get_installed())
    name_ru = (uom.with_context(lang='ru_RU').name or '') if 'ru_RU' in installed else ''
    return UOM_SHORT.get(name_en) or UOM_SHORT.get(name_ru) or name_ru or name_en


def short_name(partner):
    """«Петров Пётр Петрович» -> «Петров П.П.» (для строки подписи)."""
    words = (partner.name or '').split()
    if len(words) >= 3:
        return '%s %s.%s.' % (words[0], words[1][:1], words[2][:1])
    return partner.name or ''


def signer_short(partner):
    """Расшифровка подписи контрагента: ФИО с инициалами, если оно читается
    из названия («ИП Иванов Иван Иванович» -> «Иванов И.И.»).
    У организации подписант из названия не выводится — оставляем пусто,
    расшифровку впишут от руки."""
    words = (partner.name or '').split()
    is_sole_trader = bool(words) and words[0].lower() in LEGAL_PREFIXES
    if is_sole_trader:
        words = words[1:]
    looks_like_fio = len(words) == 3 and (is_sole_trader or not partner.is_company)
    if looks_like_fio:
        return '%s %s.%s.' % (words[0], words[1][:1], words[2][:1])
    return ''


def fio_short(fio):
    """«Сидорова Анна Сергеевна» -> «Сидорова А.С.»; не три слова — как есть."""
    words = (fio or '').split()
    if len(words) == 3:
        return '%s %s.%s.' % (words[0], words[1][:1], words[2][:1])
    return ' '.join(words)


def partner_signer(partner):
    """Подписант контрагента для акта: (должность, «Фамилия И.О.»).

    Берётся из карточки — поля «Подписант (ФИО)» и «Должность подписанта»
    модуля договоров (contract_signer_name, contract_signer_position). Зависимости от него нет: модуль не
    установлен или поля пустые — должность пустая, расшифровка по названию
    (signer_short: у ИП читается, у организации пусто)."""
    fields = partner._fields
    name = partner.contract_signer_name if 'contract_signer_name' in fields else ''
    position = partner.contract_signer_position if 'contract_signer_position' in fields else ''
    if name:
        return (position or '').strip(), fio_short(name)
    return '', signer_short(partner)


def party_line(partner):
    """ИНН 123456789012, ИП Иванов Иван Иванович, 101000, Москва, ул. Примерная, д. 1"""
    parts = []
    if partner.vat:
        parts.append('ИНН %s' % partner.vat)
    parts.append(partner.name or '')
    address = ', '.join(
        piece for piece in (partner.zip, partner.city, partner.street, partner.street2) if piece
    )
    if address:
        parts.append(address)
    return ', '.join(part for part in parts if part)


def split_tagline(value):
    """'Строка первая | строка вторая' -> ['Строка первая', 'строка вторая'].

    Разделитель строк — «|».
    Пустые куски выбрасываются, пустое поле -> пустой список.
    """
    return [piece.strip() for piece in (value or '').split('|') if piece.strip()]
