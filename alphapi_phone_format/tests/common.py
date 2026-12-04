# -*- coding: utf-8 -*-
# Copyright 2026 Sergey Pozdnyak (Альфа π)
# License LGPL-3.
"""Общая основа тестов модуля.

Все телефонные номера в тестах вымышленные: абонентская часть состоит из нулей
или из цифр, идущих подряд. Контакты создаются физлицами без ИНН, чтобы тесты
проходили и в базе, где на юрлица навешаны сторонние проверки реквизитов.
"""
import json
import os

from odoo.tests import TransactionCase

MODULE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CRON_XMLID = "alphapi_phone_format.cron_phone_normalize"


def load_json(name):
    """Прочитать файл из каталога data/ модуля."""
    with open(os.path.join(MODULE_DIR, "data", name), encoding="utf-8") as f:
        return json.load(f)


# Группы соседних модулей, без которых на базе с этими модулями карточка контакта
# не открывается: их поля стоят на форме контакта без ограничения по группе, а
# читать модель может только своя группа. На чистой базе таких групп нет.
OPTIONAL_FORM_GROUPS = ("alphapi_call_campaign.group_call_operator",)


def grant_optional_form_groups(env, users):
    """Добавить пользователям группы из OPTIONAL_FORM_GROUPS, которые есть в базе."""
    for xmlid in OPTIONAL_FORM_GROUPS:
        group = env.ref(xmlid, raise_if_not_found=False)
        if group:
            group.sudo().write({"users": [(4, user.id) for user in users]})


class PhoneFormatCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Area = cls.env["phone.area.code"]
        cls.Run = cls.env["phone.format.run"]
        cls.Line = cls.env["phone.format.run.line"]
        cls.Wizard = cls.env["phone.normalize.wizard"]
        cls.Partner = cls.env["res.partner"]
        cls.ru = cls.env.ref("base.ru")
        cls.by = cls.env.ref("base.by")

    def setUp(self):
        super().setUp()
        # Модуль сам фиксирует транзакцию (фоновый прогон, применение, откат).
        # В тесте настоящая фиксация недопустима: она оставила бы тестовые
        # данные в базе. Подменяем её сбросом вычислений в базу.
        self.patch(self.env.cr, "commit", self.env.flush_all)
        # Кэш множеств кодов живёт в реестре и не откатывается вместе с
        # транзакцией теста: сбрасываем его до и после каждого теста.
        self.Area._invalidate_code_sets()
        self.addCleanup(self.Area._invalidate_code_sets)

    # ------------------------------------------------------------------
    def _person(self, name, **vals):
        """Контакт-физлицо (без ИНН и прочих реквизитов)."""
        return self.Partner.create(dict({"name": name, "is_company": False}, **vals))

    def _drop_codes(self, *codes):
        """Убрать коды из действующих: номер с таким началом становится
        «номером с неизвестным кодом», что бы ни было заведено в справочнике."""
        self.Area.with_context(active_test=False).search(
            [("code", "in", list(codes))]).write({"active": False})

    def _ensure_code(self, code, kind="geographic"):
        """Действующий код в справочнике: вернуть из архива или создать."""
        rec = self.Area.with_context(active_test=False).search([("code", "=", code)])
        if rec:
            rec.active = True
            return rec
        return self.Area.create({"code": code, "kind": kind})

    def _allow_apply(self, blocked=False):
        """Защита применения смотрит на установленные модули базы. Тесты от
        состава базы зависеть не должны, поэтому ответ защиты задаём явно."""
        self.patch(type(self.Run), "_messaging_module_active", lambda _self: blocked)

    def _park_pending_runs(self):
        """Чужие незавершённые операции (в копии рабочей базы они возможны)
        планировщик подхватил бы первыми — выводим их из очереди."""
        self.Run.search([("state", "in", ("computing", "applying"))]).write(
            {"state": "failed"})

    def _cron_triggers(self):
        cron = self.env.ref(CRON_XMLID)
        return self.env["ir.cron.trigger"].sudo().search_count(
            [("cron_id", "=", cron.id)])
