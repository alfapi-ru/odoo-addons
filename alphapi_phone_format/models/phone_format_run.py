# -*- coding: utf-8 -*-
# Copyright 2026 Sergey Pozdnyak (Альфа π)
# License LGPL-3.
"""Операция массовой нормализации телефонов.

Поток: мастер -> Проверка (расчёт предлагаемых изменений, без записи в базу)
-> на форме результата пользователь отмечает строки и нажимает
«Применить отмеченные» -> запись в res.partner. Откат возвращает прежние
значения там, где их не правили после применения.

Малый объём (выделенные контакты) считается и применяется синхронно (сразу,
в том же запросе). Большой объём (вся база, десятки тысяч) — фоновым кроном,
и расчёт, и применение; журнал при этом показывает живой прогресс.
"""
import json
import logging

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.osv import expression

_logger = logging.getLogger(__name__)
_CRON_XMLID = "alphapi_phone_format.cron_phone_normalize"
# Системный параметр: технические имена модулей через запятую, при установке
# которых массовое применение запрещено. Не задан — защита выключена.
_BLOCKING_PARAM = "alphapi_phone_format.blocking_modules"
_APPLY_CHUNK = 200
# До этого числа строк применяем сразу (синхронно); больше — фоновым кроном,
# чтобы не зависеть от выживания веб-воркера и показывать прогресс в журнале.
_SYNC_APPLY_MAX = 1000


class PhoneFormatRun(models.Model):
    _name = "phone.format.run"  # _name НЕ менять (записи журнала в рабочих базах)
    _description = "Журнал нормализации телефонов"
    _order = "id desc"

    name = fields.Char(string="Название", default="Нормализация телефонов")
    scope = fields.Selection(
        [("all", "Вся база контактов"), ("selected", "Выделенные контакты")],
        string="Охват", default="selected", required=True)
    include_archived = fields.Boolean(string="Включая архивные", default=True)
    batch_size = fields.Integer(string="Размер пакета", default=500)
    state = fields.Selection(
        [("draft", "Черновик"),
         ("computing", "Идёт расчёт"),
         ("previewed", "Рассчитано — ожидает применения"),
         ("applying", "Идёт применение"),
         ("applied", "Применено"),
         ("rolled_back", "Отменено"),
         ("failed", "Ошибка")],
        string="Статус", default="draft", index=True)
    partner_domain = fields.Char(string="IDs (json)")
    last_id = fields.Integer(string="Курсор (last id)", default=0)
    # Итоги расчёта
    n_processed = fields.Integer(string="Обработано контактов")
    total_changed = fields.Integer(string="Полей к изменению")
    total_skipped = fields.Integer(string="Полей пропущено")
    total_applied = fields.Integer(string="Полей применено")
    n_ok_same = fields.Integer(string="Уже в верном формате")
    n_foreign = fields.Integer(string="Иностранные")
    n_invalid = fields.Integer(string="Невалидные")
    n_unknown = fields.Integer(string="Неизвестный код города")
    n_multi = fields.Integer(string="Несколько номеров в поле")
    n_letters = fields.Integer(string="С буквами")
    n_error = fields.Integer(string="Ошибки формата")
    date_start = fields.Datetime(string="Начато")
    date_done = fields.Datetime(string="Рассчитано")
    date_applied = fields.Datetime(string="Применено")
    note = fields.Text(string="Примечание")
    line_ids = fields.One2many(
        "phone.format.run.line", "run_id", string="Предлагаемые изменения")
    line_count = fields.Integer(string="Строк", compute="_compute_line_count")
    line_apply_count = fields.Integer(
        string="Отмечено к применению", compute="_compute_line_count")

    @api.depends("line_ids", "line_ids.to_apply", "line_ids.applied")
    def _compute_line_count(self):
        Line = self.env["phone.format.run.line"]
        for r in self:
            r.line_count = Line.search_count([("run_id", "=", r.id)])
            r.line_apply_count = Line.search_count(
                [("run_id", "=", r.id), ("to_apply", "=", True),
                 ("applied", "=", False)])

    # ------------------------------------------------------------------
    # Расчёт (Проверка) — без записи в res.partner
    # ------------------------------------------------------------------
    def _domain(self):
        base = ["|", ("phone", "!=", False), ("mobile", "!=", False)]
        if self.scope == "selected":
            ids = json.loads(self.partner_domain) if self.partner_domain else []
            if not ids:
                return [("id", "=", 0)]  # пустой набор — НЕ уезжаем по всей базе
            return expression.AND(
                [base, [("id", ">", self.last_id), ("id", "in", ids)]])
        return expression.AND([base, [("id", ">", self.last_id)]])

    def _compute_batch(self):
        """Посчитать один пакет. Возвращает True, если пакет был не пуст
        (есть что считать дальше), иначе False. В res.partner НЕ пишет —
        только создаёт строки предлагаемых изменений и копит счётчики."""
        self.ensure_one()
        Area = self.env["phone.area.code"]
        Line = self.env["phone.format.run.line"]
        Partner = self.env["res.partner"].with_context(
            active_test=not self.include_archived)
        partners = Partner.search(
            self._domain(), order="id", limit=self.batch_size or 500)
        if not partners:
            return False
        agg = dict(changed=0, n_ok_same=0, n_foreign=0, n_invalid=0,
                   n_unknown=0, n_multi=0, n_letters=0, n_error=0)
        lines = []
        for p in partners:
            for fname in ("phone", "mobile"):
                val = p[fname]
                if not val:
                    continue
                try:
                    # Регион разбора — страна карточки: номер без кода страны
                    # иначе проверяется «как российский» и остаётся нетронутым.
                    status, new, rule = Area.format_ru(
                        val, region=p.country_id.code)
                except Exception:  # noqa: BLE001 — один плохой номер не валит пакет
                    _logger.exception(
                        "format_ru упал на %r (partner %s)", val, p.id)
                    agg["n_error"] += 1
                    continue
                if status == "ok":
                    if new != val:
                        lines.append({
                            "run_id": self.id, "partner_id": p.id, "field": fname,
                            "old_value": val, "new_value": new,
                            "rule": rule or False})
                        agg["changed"] += 1
                    else:
                        agg["n_ok_same"] += 1
                elif status == "foreign":
                    agg["n_foreign"] += 1
                elif status == "invalid":
                    agg["n_invalid"] += 1
                elif status == "unknown_code":
                    agg["n_unknown"] += 1
                elif status == "multi":
                    agg["n_multi"] += 1
                elif status == "letters":
                    agg["n_letters"] += 1
        if lines:
            Line.create(lines)
        skipped = (agg["n_foreign"] + agg["n_invalid"] + agg["n_unknown"]
                   + agg["n_multi"] + agg["n_letters"] + agg["n_error"])
        self.write({
            "last_id": partners[-1].id,
            "n_processed": self.n_processed + len(partners),
            "total_changed": self.total_changed + agg["changed"],
            "total_skipped": self.total_skipped + skipped,
            "n_ok_same": self.n_ok_same + agg["n_ok_same"],
            "n_foreign": self.n_foreign + agg["n_foreign"],
            "n_invalid": self.n_invalid + agg["n_invalid"],
            "n_unknown": self.n_unknown + agg["n_unknown"],
            "n_multi": self.n_multi + agg["n_multi"],
            "n_letters": self.n_letters + agg["n_letters"],
            "n_error": self.n_error + agg["n_error"],
        })
        return True

    def action_compute_sync(self):
        """Синхронный расчёт целиком (охват «Выделенные»)."""
        self.ensure_one()
        self.write({"state": "computing", "date_start": fields.Datetime.now()})
        guard = 0
        while self._compute_batch():
            guard += 1
            if guard > 10000:  # предохранитель от зацикливания
                break
        self.write({"state": "previewed", "date_done": fields.Datetime.now()})

    # ------------------------------------------------------------------
    # Фоновый расчёт (охват «Вся база»)
    # ------------------------------------------------------------------
    def _trigger_cron(self):
        # Штатный ir.cron.trigger: крон постоянно active, немедленный запуск —
        # записью-триггером. Писать active/nextcall в ir_cron из кода нельзя:
        # строку держит планировщик на время исполнения (LockNotAvailable).
        cron = self.env.ref(_CRON_XMLID, raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()

    @api.model
    def _cron_process(self):
        """Двигать фоновые операции пакетами — и расчёт, и применение;
        нет активных — тихий выход (холостой тик дешёвый, крон не выключаем)."""
        while True:
            run = self.search([("state", "in", ("computing", "applying"))],
                              order="id", limit=1)
            if not run:
                return
            try:
                if run.state == "computing":
                    if not run._compute_batch():
                        run.write({"state": "previewed",
                                   "date_done": fields.Datetime.now()})
                else:  # applying
                    if not run._apply_batch():
                        run.write({"state": "applied",
                                   "date_applied": fields.Datetime.now()})
                self.env.cr.commit()
            except Exception as e:  # noqa: BLE001
                _logger.exception("phone.format.run %s упал", run.id)
                run.write({"state": "failed", "note": str(e)})
                self.env.cr.commit()

    # ------------------------------------------------------------------
    # Применение отмеченных строк
    # ------------------------------------------------------------------
    @api.model
    def _blocking_modules_installed(self):
        """Установленные модули из системного параметра
        `alphapi_phone_format.blocking_modules` (технические имена через
        запятую; пробелы вокруг имён и пустые элементы игнорируются, регистр
        не важен — имена приводятся к нижнему). Так задают сторонние модули,
        которые переопределяют res.partner.write со сносом подписчиков:
        массовая запись при них недопустима (тихая потеря данных).
        Параметр не задан — список пуст, защита выключена."""
        raw = self.env["ir.config_parameter"].sudo().get_param(
            _BLOCKING_PARAM) or ""
        names = []
        for item in raw.split(","):
            name = item.strip().lower()
            if name and name not in names:
                names.append(name)
        if not names:
            return []
        mods = self.env["ir.module.module"].sudo().search(
            [("name", "in", names), ("state", "=", "installed")])
        installed = set(mods.mapped("name"))
        return [name for name in names if name in installed]

    @api.model
    def _messaging_module_active(self):
        """Истина, если установлен хотя бы один модуль из списка
        блокирующих (см. `_blocking_modules_installed`)."""
        return bool(self._blocking_modules_installed())

    def _apply_batch(self):
        """Применить один пакет отмеченных строк. Группируем по партнёру —
        phone+mobile одной карточки идут одним write. Помечаем строки applied
        (в т.ч. для исчезнувших карточек — чтобы курсор двигался), наращиваем
        total_applied для живого прогресса в журнале. True — пакет был не пуст.

        tracking_disable: поле phone трекаемое -> иначе массовый прогон создаёт
        mail.message на КАЖДУЮ карточку (спам чаттера + тормоз)."""
        self.ensure_one()
        Partner = self.env["res.partner"].with_context(
            active_test=False, tracking_disable=True, mail_create_nolog=True)
        Line = self.env["phone.format.run.line"]
        lines = Line.search(
            [("run_id", "=", self.id), ("to_apply", "=", True),
             ("applied", "=", False)], order="id", limit=_APPLY_CHUNK)
        if not lines:
            return False
        by_partner = {}
        for ln in lines:
            by_partner.setdefault(ln.partner_id.id, []).append(ln)
        applied_ids = []
        written = 0
        for pid, plines in by_partner.items():
            p = Partner.browse(pid)
            if p.exists():
                p.write({ln.field: ln.new_value for ln in plines})
                written += len(plines)
            applied_ids += [ln.id for ln in plines]
        Line.browse(applied_ids).write({"applied": True})
        self.write({"total_applied": self.total_applied + written})
        return True

    def action_apply_selected(self):
        """Запустить применение отмеченных и ещё не применённых строк.
        Малый объём — сразу (синхронно); большой — фоновым кроном с прогрессом
        в журнале. Можно применять частями (снять галочки с ненужных строк) и
        дозапускать (резюмируется по непринятым строкам)."""
        self.ensure_one()
        if self.state not in ("previewed", "applying", "applied"):
            raise UserError(
                "Применять можно только рассчитанную операцию "
                "(сначала «Проверить»).")
        # Права проверяем заранее: мастер и журнал открыты группе «Настройки»,
        # а запись контактов — право другой группы. Без проверки администратор
        # получил бы системный AccessError посреди применения.
        if not self.env["res.partner"].check_access_rights(
                "write", raise_exception=False):
            raise UserError(
                "Не хватает права записи контактов: у вашего пользователя нет "
                "права изменять карточки контактов (например, группы «Создание "
                "контактов»). Применение не выполнено, ни один контакт не "
                "изменён. Обратитесь к администратору за этим правом.")
        if self._messaging_module_active():
            # «—» бывает только в тестах, где ответ защиты подменён
            blocking = ", ".join(self._blocking_modules_installed()) or "—"
            raise UserError(
                f"Установлен сторонний модуль, мешающий массовой записи "
                f"контактов: {blocking}. Он переопределяет res.partner.write и "
                f"сносит подписчиков (mail.followers), поэтому применение "
                f"заблокировано. Снимите модуль или уберите его из настройки: "
                f"Настройки → Технические → Параметры → Системные параметры, "
                f"ключ «{_BLOCKING_PARAM}».")
        pending = self.env["phone.format.run.line"].search_count(
            [("run_id", "=", self.id), ("to_apply", "=", True),
             ("applied", "=", False)])
        if not pending:
            raise UserError(
                "Не отмечено ни одной непримененной строки. Отметьте «Применить» "
                "в нужных строках списка.")
        self.write({"state": "applying"})
        if pending > _SYNC_APPLY_MAX:
            # Большой объём — фоном; журнал показывает «Идёт применение» и счётчик.
            self._trigger_cron()
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": "Запущено",
                    "message": (
                        f"Применение {pending} полей идёт в фоне. Прогресс — "
                        "в журнале (статус «Идёт применение», «Полей применено»)."),
                    "type": "success",
                    "sticky": False,
                },
            }
        # Малый объём — сразу, синхронно.
        guard = 0
        while self._apply_batch():
            self.env.cr.commit()
            guard += 1
            if guard > 100000:  # предохранитель от зацикливания
                break
        self.write({"state": "applied", "date_applied": fields.Datetime.now()})
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": "Готово",
                "message": f"Применено полей: {pending}.",
                "type": "success",
                "next": {"type": "ir.actions.act_window_close"},
                "sticky": False,
            },
        }

    def action_rollback(self):
        """Вернуть прежние значения по применённым строкам — только там, где
        текущее значение == записанному (не перетираем правки после применения)."""
        self.ensure_one()
        if self.state != "applied":
            raise UserError("Отмена доступна только для применённой операции.")
        Partner = self.env["res.partner"].with_context(active_test=False)
        Line = self.env["phone.format.run.line"]
        last = 0
        reverted = skipped = 0
        while True:
            lines = Line.search(
                [("run_id", "=", self.id), ("applied", "=", True),
                 ("id", ">", last)], order="id", limit=_APPLY_CHUNK)
            if not lines:
                break
            for ln in lines:
                p = Partner.browse(ln.partner_id.id)
                if not p.exists():
                    skipped += 1
                    continue
                if p[ln.field] == ln.new_value:        # не менялось после применения
                    p.write({ln.field: ln.old_value or False})
                    ln.write({"applied": False})
                    reverted += 1
                else:
                    skipped += 1                        # правлено позже — не трогаем
            last = lines[-1].id
            self.env.cr.commit()
        self.write({
            "state": "rolled_back",
            "note": f"Отмена: возвращено {reverted}, пропущено "
                    f"(изменено после применения) {skipped}",
        })

    def action_view_lines(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "Предлагаемые изменения",
            "res_model": "phone.format.run.line",
            "view_mode": "tree",
            "domain": [("run_id", "=", self.id)],
        }


class PhoneFormatRunLine(models.Model):
    _name = "phone.format.run.line"
    _description = "Строка журнала нормализации"
    _order = "id"

    run_id = fields.Many2one(
        "phone.format.run", ondelete="cascade", index=True, required=True)
    partner_id = fields.Many2one("res.partner", ondelete="cascade", index=True)
    field = fields.Selection(
        [("phone", "Телефон"), ("mobile", "Мобильный")])
    old_value = fields.Char(string="Было")
    new_value = fields.Char(string="Станет")
    # Ступень разбора: по ней результат прогона принимают корзинами, а не целиком.
    rule = fields.Selection(
        [("explicit_plus", "Код страны в номере"),
         ("card_country", "Страна карточки"),
         ("ru_default", "Россия по умолчанию"),
         # Ступень снята в 16.0.6.1.0 (давала ложные страны), значение
         # оставлено ради читаемости строк прежних прогонов.
         ("plus_guess", "Международный без плюса (ступень снята)")],
        string="Правило", index=True)
    to_apply = fields.Boolean(string="Применить", default=True)
    applied = fields.Boolean(string="Применено", default=False)
