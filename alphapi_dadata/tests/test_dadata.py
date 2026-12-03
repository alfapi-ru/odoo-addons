# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak) <tech@alfapi.ru>
# License LGPL-3.
"""Хелпер DaData: запрос, разбор ответа, ошибки, права.

В живой DaData тесты не ходят: requests.post в модуле хелпера подменяется.

Что проверяем:

- find_party: тело запроса (query, count, kpp или branch_type, type), адрес,
  заголовок Authorization и таймаут; разбор первого элемента через slim();
- пустой ответ — None;
- 402/403/429 — DadataLimit, 401 — DadataError «не принят», иная ошибка HTTP,
  таймаут, нет соединения, ответ не JSON — DadataError;
- ключ не задан (пусто или «-» из данных модуля) — DadataError, запроса нет;
- ИНН не из 10/12 цифр — DadataError, запроса нет;
- suggest_party передаёт count/status/locations/type и зажимает count в 1..20;
- портальный пользователь — AccessError, запроса нет;
- slim на сыром ответе по ликвидированной организации: все ключи контракта,
  даты как datetime.date, подпись статуса.
"""
from datetime import date
from unittest import mock

import requests

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

from odoo.addons.alphapi_dadata.models.dadata import (
    BASE_URL,
    PARAM_TOKEN,
    TIMEOUT,
    DadataError,
    DadataLimit,
    slim,
)

POST = "odoo.addons.alphapi_dadata.models.dadata.requests.post"
TOKEN = "x-dummy"

SLIM_KEYS = {
    "inn", "kpp", "ogrn", "name_short", "name_short_opf", "name_full_opf",
    "opf_short", "type", "branch_type", "status", "status_label",
    "registration_date", "liquidation_date", "address", "postal_code", "city",
    "region", "okved", "head", "post", "employees",
}

# Сырой элемент suggestions по ликвидированной организации (форма ответа
# findById/party, значения вымышленные; ИНН и ОГРН начинаются с 99999 — таких
# настоящих не бывает). Даты — epoch в миллисекундах, полночь UTC:
# 1_029_456_000_000 = 16.08.2002, 1_584_230_400_000 = 15.03.2020.
LIQUIDATED = {
    "value": "ООО \"РОМАШКА\"",
    "unrestricted_value": "ООО \"РОМАШКА\"",
    "data": {
        "inn": "9999900021",
        "kpp": "999801001",
        "ogrn": "9999900000024",
        "type": "LEGAL",
        "branch_type": "MAIN",
        "name": {
            "short": "РОМАШКА",
            "short_with_opf": "ООО \"РОМАШКА\"",
            "full_with_opf": "ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ \"РОМАШКА\"",
        },
        "opf": {"short": "ООО", "full": "Общество с ограниченной ответственностью"},
        "state": {
            "status": "LIQUIDATED",
            "registration_date": 1_029_456_000_000,
            "liquidation_date": 1_584_230_400_000,
        },
        "address": {
            "value": "г Москва, ул Тверская, д 1",
            "data": {
                "postal_code": "125009",
                "city": "Москва",
                "settlement": None,
                "region_with_type": "г Москва",
            },
        },
        "okved": "62.01",
        "management": {"name": " Иванов Иван Иванович ", "post": "ГЕНЕРАЛЬНЫЙ ДИРЕКТОР"},
        "employee_count": 12,
    },
}

ACTIVE = {
    "value": "ПАО \"ТЕСТ\"",
    "data": {
        "inn": "9999900014",
        "kpp": "999901001",
        "ogrn": "9999900000013",
        "type": "LEGAL",
        "branch_type": "MAIN",
        "name": {"short": "ТЕСТ", "short_with_opf": "ПАО \"ТЕСТ\""},
        "opf": {"short": "ПАО"},
        "state": {"status": "ACTIVE", "registration_date": 1_029_456_000_000},
        "address": {"value": "г Казань", "data": {"settlement": "Казань"}},
    },
}


def _resp(status=200, payload=None, bad_json=False):
    resp = mock.Mock()
    resp.status_code = status
    if bad_json:
        resp.json.side_effect = ValueError("not json")
    else:
        resp.json.return_value = payload if payload is not None else {"suggestions": []}
    return resp


@tagged("post_install", "-at_install")
class TestDadata(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param(PARAM_TOKEN, TOKEN)
        cls.dadata = cls.env["alphapi.dadata"]

    # ---------------------------------------------------------------- find_party

    def test_find_party_success_body_and_headers(self):
        with mock.patch(POST, return_value=_resp(payload={"suggestions": [ACTIVE]})) as post:
            res = self.dadata.find_party("9999900014", kpp="999901001", party_type="LEGAL")
        self.assertEqual(post.call_count, 1)
        args, kwargs = post.call_args
        self.assertEqual(args[0], BASE_URL + "findById/party")
        body = kwargs["json"]
        self.assertEqual(body["query"], "9999900014")
        self.assertEqual(body["count"], 1)
        self.assertEqual(body["kpp"], "999901001")
        self.assertNotIn("branch_type", body, "с КПП branch_type не передаётся")
        self.assertEqual(body["type"], "LEGAL")
        self.assertEqual(kwargs["headers"]["Authorization"], "Token %s" % TOKEN)
        self.assertEqual(kwargs["timeout"], TIMEOUT)
        self.assertEqual(set(res), SLIM_KEYS)
        self.assertEqual(res["inn"], "9999900014")
        self.assertEqual(res["status_label"], "действующая")
        self.assertEqual(res["city"], "Казань", "город берётся из settlement, если city пуст")

    def test_find_party_without_kpp_sends_branch_type(self):
        with mock.patch(POST, return_value=_resp(payload={"suggestions": [ACTIVE]})) as post:
            self.dadata.find_party("9999900014")
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["branch_type"], "MAIN")
        self.assertNotIn("kpp", body)
        self.assertNotIn("type", body)

    def test_find_party_empty_answer(self):
        with mock.patch(POST, return_value=_resp(payload={"suggestions": []})):
            self.assertIsNone(self.dadata.find_party("9999900014"))
        with mock.patch(POST, return_value=_resp(payload={})):
            self.assertIsNone(self.dadata.find_party("9999900014"))

    def test_limit_codes(self):
        for code in (402, 403, 429):
            with self.subTest(code=code), mock.patch(POST, return_value=_resp(status=code)):
                with self.assertRaises(DadataLimit) as cm:
                    self.dadata.find_party("9999900014")
                self.assertIn("лимит", str(cm.exception))

    def test_unauthorized(self):
        with mock.patch(POST, return_value=_resp(status=401)):
            with self.assertRaises(DadataError) as cm:
                self.dadata.find_party("9999900014")
        self.assertNotIsInstance(cm.exception, DadataLimit)
        self.assertIn("не принят", str(cm.exception))
        self.assertNotIn(TOKEN, str(cm.exception))

    def test_other_http_error(self):
        with mock.patch(POST, return_value=_resp(status=500)):
            with self.assertRaises(DadataError) as cm:
                self.dadata.find_party("9999900014")
        self.assertNotIsInstance(cm.exception, DadataLimit)

    def test_timeout_and_connection(self):
        for exc in (requests.Timeout(), requests.ConnectionError()):
            with self.subTest(exc=type(exc).__name__), mock.patch(POST, side_effect=exc) as post:
                with self.assertRaises(DadataError):
                    self.dadata.find_party("9999900014")
                self.assertEqual(post.call_count, 1, "без повторов")

    def test_bad_json(self):
        with mock.patch(POST, return_value=_resp(bad_json=True)):
            with self.assertRaises(DadataError):
                self.dadata.find_party("9999900014")

    def test_empty_token_no_request(self):
        param = self.env["ir.config_parameter"].sudo()
        for value in ("-", " "):
            with self.subTest(value=value):
                param.search([("key", "=", PARAM_TOKEN)]).value = value
                with mock.patch(POST) as post:
                    with self.assertRaises(DadataError) as cm:
                        self.dadata.find_party("9999900014")
                post.assert_not_called()
                self.assertIn("не задан", str(cm.exception))
        # set_param с пустым значением удаляет параметр — тоже «не задан».
        param.set_param(PARAM_TOKEN, False)
        with mock.patch(POST) as post:
            with self.assertRaises(DadataError):
                self.dadata.find_party("9999900014")
        post.assert_not_called()

    def test_bad_inn_no_request(self):
        # Последнее значение — десять полноширинных цифр (не ASCII).
        for inn in ("", None, "123", "99999000141", "99999O0014", "9999900014 1", "１" * 10):
            with self.subTest(inn=inn), mock.patch(POST) as post:
                with self.assertRaises(DadataError):
                    self.dadata.find_party(inn)
                post.assert_not_called()

    def test_inn_with_spaces_trimmed(self):
        with mock.patch(POST, return_value=_resp()) as post:
            self.dadata.find_party(" 999990000109 ")
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["query"], "999990000109")
        # ИП (12 цифр): признак головной организации не передаётся,
        # иначе DaData вернёт пусто.
        self.assertNotIn("branch_type", body)

    def test_legal_inn_sends_branch_type(self):
        with mock.patch(POST, return_value=_resp()) as post:
            self.dadata.find_party("9999900014")
        self.assertEqual(post.call_args.kwargs["json"]["branch_type"], "MAIN")

    # ------------------------------------------------------------- suggest_party

    def test_suggest_party_params(self):
        locations = [{"region": "Татарстан"}]
        with mock.patch(POST, return_value=_resp(payload={"suggestions": [ACTIVE, LIQUIDATED]})) as post:
            res = self.dadata.suggest_party(
                "Ромашка", count=7, status=["ACTIVE"], locations=locations, party_type="LEGAL",
            )
        args, kwargs = post.call_args
        self.assertEqual(args[0], BASE_URL + "suggest/party")
        body = kwargs["json"]
        self.assertEqual(body["query"], "Ромашка")
        self.assertEqual(body["count"], 7)
        self.assertEqual(body["status"], ["ACTIVE"])
        self.assertEqual(body["locations"], locations)
        self.assertEqual(body["type"], "LEGAL")
        self.assertEqual(len(res), 2)
        self.assertEqual(set(res[1]), SLIM_KEYS)

    def test_suggest_party_count_clamped(self):
        for given, sent in ((100, 20), (0, 1), (-3, 1), (20, 20)):
            with self.subTest(given=given), mock.patch(POST, return_value=_resp()) as post:
                self.dadata.suggest_party("Ромашка", count=given)
                self.assertEqual(post.call_args.kwargs["json"]["count"], sent)

    def test_suggest_party_defaults(self):
        with mock.patch(POST, return_value=_resp()) as post:
            self.assertEqual(self.dadata.suggest_party("Ромашка"), [])
        body = post.call_args.kwargs["json"]
        self.assertEqual(body, {"query": "Ромашка", "count": 5})

    def test_suggest_party_empty_name_no_request(self):
        with mock.patch(POST) as post:
            self.assertEqual(self.dadata.suggest_party("  "), [])
        post.assert_not_called()

    # --------------------------------------------------------------------- права

    def test_portal_user_access_error(self):
        portal = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Портал DaData",
            "login": "exdd_portal_test",
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])],
        })
        dadata = self.env["alphapi.dadata"].with_user(portal)
        with mock.patch(POST) as post:
            with self.assertRaises(AccessError):
                dadata.find_party("9999900014")
            with self.assertRaises(AccessError):
                dadata.suggest_party("Ромашка")
        post.assert_not_called()

    # ---------------------------------------------------------------------- slim

    def test_slim_liquidated(self):
        res = slim(LIQUIDATED)
        self.assertEqual(set(res), SLIM_KEYS)
        self.assertEqual(res["inn"], "9999900021")
        self.assertEqual(res["kpp"], "999801001")
        self.assertEqual(res["ogrn"], "9999900000024")
        self.assertEqual(res["name_short"], "РОМАШКА")
        self.assertEqual(res["name_short_opf"], "ООО \"РОМАШКА\"")
        self.assertTrue(res["name_full_opf"].startswith("ОБЩЕСТВО"))
        self.assertEqual(res["opf_short"], "ООО")
        self.assertEqual(res["type"], "LEGAL")
        self.assertEqual(res["branch_type"], "MAIN")
        self.assertEqual(res["status"], "LIQUIDATED")
        self.assertEqual(res["status_label"], "ликвидирована")
        self.assertEqual(res["registration_date"], date(2002, 8, 16))
        self.assertEqual(res["liquidation_date"], date(2020, 3, 15))
        self.assertEqual(res["address"], "г Москва, ул Тверская, д 1")
        self.assertEqual(res["postal_code"], "125009")
        self.assertEqual(res["city"], "Москва")
        self.assertEqual(res["region"], "г Москва")
        self.assertEqual(res["okved"], "62.01")
        self.assertEqual(res["head"], "Иванов Иван Иванович")
        self.assertEqual(res["post"], "ГЕНЕРАЛЬНЫЙ ДИРЕКТОР")
        self.assertEqual(res["employees"], 12)

    def test_slim_empty(self):
        res = slim({})
        self.assertEqual(set(res), SLIM_KEYS)
        self.assertTrue(all(v is None for v in res.values()))
