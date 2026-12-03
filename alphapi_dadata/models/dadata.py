# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak) <tech@alfapi.ru>
# License LGPL-3.
"""Хелпер запросов к справочнику организаций DaData.

Два метода для других аддонов:

- find_party(inn, kpp=None, branch_type="MAIN", party_type=None) — организация
  или ИП по ИНН (findById/party), плоский словарь slim() или None;
- suggest_party(name, count=5, status=None, locations=None, party_type=None) —
  подсказки по названию (suggest/party), список словарей slim().

Один запрос — одна попытка: без повторов, пауз и кэша. Ошибки — DadataError
(UserError, текст можно показать человеку), исчерпанный суточный лимит —
DadataLimit. Ключ берётся из параметра системы alphapi_dadata.token и в лог
не попадает.
"""
import logging
import re
from datetime import datetime, timezone

import requests

from odoo import _, api, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

BASE_URL = "https://suggestions.dadata.ru/suggestions/api/4_1/rs/"
TIMEOUT = 10
PARAM_TOKEN = "alphapi_dadata.token"

# Значения параметра, которые означают «ключ не задан». «-» приезжает из
# data/config_params.xml: пустое значение форма параметров не сохраняет.
EMPTY_TOKENS = ("", "-")

# Ответы DaData при исчерпанном суточном лимите или блокировке по лимиту.
LIMIT_CODES = (402, 403, 429)

# Статусы, при которых заводить карточку без подтверждения нельзя.
BAD_STATUSES = ("LIQUIDATING", "LIQUIDATED", "BANKRUPT", "REORGANIZING")

STATUS_LABELS = {
    "ACTIVE": "действующая",
    "LIQUIDATING": "ликвидируется",
    "LIQUIDATED": "ликвидирована",
    "BANKRUPT": "банкротство",
    "REORGANIZING": "реорганизация",
}

INN_RE = re.compile(r"\d{10}|\d{12}", re.ASCII)

PATH_FIND = "findById/party"
PATH_SUGGEST = "suggest/party"

SUGGEST_MAX = 20


class DadataError(UserError):
    """Запрос к DaData не удался; текст понятен человеку."""


class DadataLimit(DadataError):
    """DaData отказал по суточному лимиту (402/403/429)."""


def _ms_to_date(value):
    """Дата DaData (epoch, миллисекунды, UTC) → datetime.date или None."""
    if value in (None, False, ""):
        return None
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc).date()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _text(value):
    """Строка без крайних пробелов; пусто → None."""
    if value in (None, False):
        return None
    value = str(value).strip()
    return value or None


def slim(suggestion):
    """Подсказка DaData (элемент suggestions) → плоский словарь.

    Набор ключей постоянный (контракт для зависимых аддонов, см. README):
    отсутствующее в ответе значение — None.
    """
    s = suggestion or {}
    d = s.get("data") or {}
    name = d.get("name") or {}
    opf = d.get("opf") or {}
    state = d.get("state") or {}
    address = d.get("address") or {}
    adr = address.get("data") or {}
    management = d.get("management") or {}
    status = _text(state.get("status"))
    return {
        "inn": _text(d.get("inn")),
        "kpp": _text(d.get("kpp")),
        "ogrn": _text(d.get("ogrn")),
        "name_short": _text(name.get("short")),
        "name_short_opf": _text(s.get("value")) or _text(name.get("short_with_opf")),
        "name_full_opf": _text(name.get("full_with_opf")),
        "opf_short": _text(opf.get("short")),
        "type": _text(d.get("type")),
        "branch_type": _text(d.get("branch_type")),
        "status": status,
        "status_label": STATUS_LABELS.get(status, status) if status else None,
        "registration_date": _ms_to_date(state.get("registration_date")),
        "liquidation_date": _ms_to_date(state.get("liquidation_date")),
        "address": _text(address.get("value")),
        "postal_code": _text(adr.get("postal_code")),
        "city": _text(adr.get("city")) or _text(adr.get("settlement")),
        "region": _text(adr.get("region_with_type")),
        "okved": _text(d.get("okved")),
        "head": _text(management.get("name")),
        "post": _text(management.get("post")),
        "employees": d.get("employee_count"),
    }


class AlphapiDadata(models.AbstractModel):
    _name = "alphapi.dadata"
    _description = "DaData: справочник организаций"

    # ------------------------------------------------------------------
    # Служебное

    @api.model
    def _token(self):
        """Ключ API из параметров системы; нет ключа → DadataError."""
        token = (
            self.env["ir.config_parameter"].sudo().get_param(PARAM_TOKEN) or ""
        ).strip()
        if token in EMPTY_TOKENS:
            raise DadataError(_(
                "Ключ DaData не задан (параметр alphapi_dadata.token) — "
                "карточку можно завести по данным банка"
            ))
        return token

    @api.model
    def _check_access(self):
        """Запросы к DaData — только внутренним пользователям."""
        if not self.env.user.has_group("base.group_user"):
            raise AccessError(_(
                "Запрос к DaData доступен только сотрудникам (внутренним пользователям)."
            ))

    @api.model
    def _call(self, path, body):
        """Один POST к DaData; возвращает список suggestions (может быть пустым)."""
        token = self._token()
        headers = {
            "Authorization": "Token %s" % token,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        try:
            resp = requests.post(
                BASE_URL + path, json=body, headers=headers, timeout=TIMEOUT,
            )
        except requests.Timeout:
            _logger.warning("[EXDD] %s: таймаут %s с", path, TIMEOUT)
            raise DadataError(_(
                "DaData не ответил за %s с — повторите позже; "
                "карточку можно завести по данным банка"
            ) % TIMEOUT)
        except requests.ConnectionError as exc:
            _logger.warning("[EXDD] %s: нет соединения (%s)", path, type(exc).__name__)
            raise DadataError(_(
                "Нет соединения с DaData — повторите позже; "
                "карточку можно завести по данным банка"
            ))
        except requests.RequestException as exc:
            _logger.warning("[EXDD] %s: ошибка запроса (%s)", path, type(exc).__name__)
            raise DadataError(_(
                "Запрос к DaData не удался — повторите позже; "
                "карточку можно завести по данным банка"
            ))

        code = resp.status_code
        _logger.info("[EXDD] %s → HTTP %s", path, code)
        if code in LIMIT_CODES:
            # 403 по документации DaData — не только лимит, но и заблокированный
            # ключ или неподтверждённая почта; класс исключения один (лимит),
            # текст называет обе причины.
            raise DadataLimit(_(
                "DaData отказал в доступе: исчерпан суточный лимит (10 000 запросов "
                "в сутки) или ключ заблокирован — повторите завтра; карточку можно "
                "завести по данным банка"
            ))
        if code == 401:
            raise DadataError(_(
                "DaData: ключ не принят — проверьте параметр alphapi_dadata.token"
            ))
        if code >= 400:
            raise DadataError(_("DaData ответил ошибкой HTTP %s") % code)
        try:
            payload = resp.json()
        except ValueError:
            _logger.warning("[EXDD] %s: ответ не JSON", path)
            raise DadataError(_("DaData вернул ответ в неожиданном формате"))
        if not isinstance(payload, dict):
            _logger.warning("[EXDD] %s: ответ не объект JSON", path)
            raise DadataError(_("DaData вернул ответ в неожиданном формате"))
        suggestions = payload.get("suggestions") or []
        if not isinstance(suggestions, list):
            raise DadataError(_("DaData вернул ответ в неожиданном формате"))
        return suggestions

    # ------------------------------------------------------------------
    # Публичные методы

    @api.model
    def find_party(self, inn, kpp=None, branch_type="MAIN", party_type=None):
        """Организация или ИП по ИНН → словарь slim() или None, если не найдено.

        kpp задан — ищется подразделение с этим КПП (branch_type не передаётся);
        иначе branch_type (по умолчанию MAIN — головная), и только для ИНН из
        10 цифр: у ИП (12 цифр) признака подразделения в DaData нет, и фильтр
        по нему вернул бы пусто. party_type — LEGAL или INDIVIDUAL, без него
        DaData ищет оба типа.
        """
        self._check_access()
        inn = (str(inn) if inn not in (None, False) else "").strip()
        if not INN_RE.fullmatch(inn):
            raise DadataError(_(
                "ИНН «%s» не подходит для запроса в DaData: нужно 10 или 12 цифр"
            ) % inn)
        body = {"query": inn, "count": 1}
        kpp = (str(kpp).strip() if kpp not in (None, False) else "")
        if kpp:
            body["kpp"] = kpp
        elif branch_type and len(inn) == 10:
            body["branch_type"] = branch_type
        if party_type:
            body["type"] = party_type
        suggestions = self._call(PATH_FIND, body)
        return slim(suggestions[0]) if suggestions else None

    @api.model
    def suggest_party(self, name, count=5, status=None, locations=None, party_type=None):
        """Подсказки по названию → список словарей slim() (до 20).

        status — список статусов (["ACTIVE"]), locations — список фильтров
        адреса DaData ([{"region": "Татарстан"}]), party_type — LEGAL/INDIVIDUAL.
        Пустое название — пустой список без запроса.
        """
        self._check_access()
        name = (str(name) if name not in (None, False) else "").strip()
        if not name:
            return []
        try:
            count = int(count)
        except (TypeError, ValueError):
            count = 5
        count = max(1, min(SUGGEST_MAX, count))
        body = {"query": name, "count": count}
        if status:
            body["status"] = [status] if isinstance(status, str) else list(status)
        if locations:
            body["locations"] = [locations] if isinstance(locations, dict) else list(locations)
        if party_type:
            body["type"] = party_type
        return [slim(s) for s in self._call(PATH_SUGGEST, body)]
