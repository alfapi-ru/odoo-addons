# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""Визард «Связать с заказом» — открывается кнопкой на форме ЧЕРНОВИКА счёта
поставщика (`account.move`, `move_type = 'in_invoice'`, `state = 'draft'`).

Один заход = одно применение: пользователь видит подбор заказа и строк,
может поправить и то, и другое, жмёт «Применить» — визард переписывает
строки документа (`purchase_line_id`, аналитику и единицу измерения из
заказа; количество/цену — по выбранному правилу; налоги и скидку — НЕ из
заказа, оставляет как на документе, см. `prepare_line_vals`) и ставит
`invoice_origin`. Одна проблемная строка не должна рвать применение
остальных — по образцу `edi.diadoc.import.line._import_one` (savepoint на
строку, `self.env.invalidate_all()` после отката, чтобы не работать дальше
из грязного ORM-кеша).

КРИТИЧНО про уже существующую связь: строка, у которой `purchase_line_id`
уже стоит (штатное «Создать счёт» из заказа, ручной ввод, предыдущий заход
визарда), НИКОГДА не отдаётся на суд `suggest_line_map` и не может
оказаться пустой из-за неудачной подсказки — `default_get` подставляет её
из самой строки документа. Снятие связи возможно ТОЛЬКО явным действием
пользователя (очистить ячейку «Строка заказа» и нажать «Применить»);
пустая ячейка, которую МЫ не сумели подсказать сами, снятием не считается
и никого не трогает (см. `initial_purchase_line_id`).
"""
import logging

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools import html_escape

_logger = logging.getLogger(__name__)

QTY_SOURCE_SELECTION = [
    ("order", "Из заказа"),
    ("doc", "Из документа"),
]


class PurchaseBillLinkWizard(models.TransientModel):
    _name = "purchase.bill.link.wizard"
    _description = "Связать поступление с заказом на закупку"

    move_id = fields.Many2one(
        "account.move", string="Поступление", required=True, readonly=True)
    currency_id = fields.Many2one(
        related="move_id.currency_id", string="Валюта")
    partner_id = fields.Many2one(
        related="move_id.partner_id", string="Поставщик", readonly=True)

    candidate_order_ids = fields.Many2many(
        "purchase.order", compute="_compute_candidate_order_ids",
        help="Служебное поле — источник домена для «Заказ на закупку».")
    purchase_order_id = fields.Many2one(
        "purchase.order", string="Заказ на закупку",
        domain="[('id', 'in', candidate_order_ids)]",
        help="Заказ подставляется сам, только если у поставщика ровно один "
             "подходящий заказ и его итог совпадает с итогом документа. Это "
             "фильтр по умолчанию для новых строк, а не жёсткое ограничение "
             "— строки таблицы ниже могут ссылаться и на другие заказы того "
             "же поставщика (переключите заказ прямо в строке).")

    line_ids = fields.One2many(
        "purchase.bill.link.line", "wizard_id", string="Строки документа")
    warning_summary = fields.Html(
        string="Предупреждения", compute="_compute_warning_summary", sanitize=False,
        help="Тексты предупреждений и причин отказа по строкам. Живут под "
             "таблицей, а не колонкой в ней: колонка сжимается до нечитаемого "
             "столбика в несколько символов шириной.")

    # ------------------------------------------------------------------
    @api.depends("move_id")
    def _compute_candidate_order_ids(self):
        Match = self.env["purchase.bill.match"]
        for wizard in self:
            wizard.candidate_order_ids = (
                Match.candidate_orders(wizard.move_id) if wizard.move_id
                else self.env["purchase.order"])

    @api.depends("line_ids.note", "line_ids.can_apply", "line_ids.name")
    def _compute_warning_summary(self):
        """Сводка предупреждений под таблицей.

        Красные строки («связь применена не будет») идут первыми и отдельным
        блоком от жёлтых («связь встанет, но проверьте») — иначе на документе
        с несколькими строками блокирующая причина теряется среди обычных
        предупреждений."""
        for wizard in self:
            blocking, warnings = [], []
            for line in wizard.line_ids:
                if not line.note:
                    continue
                (warnings if line.can_apply else blocking).append(
                    (line.name or (line.move_line_id.name or ""), line.note))
            if not blocking and not warnings:
                wizard.warning_summary = False
                continue
            parts = []
            for css, head, rows in (
                    ("alert alert-danger", _("Связь по этим строкам применена НЕ будет:"), blocking),
                    ("alert alert-warning", _("Связь встанет, но проверьте:"), warnings)):
                if not rows:
                    continue
                parts.append('<div class="%s" role="alert"><b>%s</b><ul>' % (
                    css, html_escape(head)))
                for name, note in rows:
                    parts.append("<li><b>%s</b> — %s</li>" % (
                        html_escape(name), html_escape(note).replace("\n", "<br/>")))
                parts.append("</ul></div>")
            wizard.warning_summary = "".join(parts)

    @api.onchange("purchase_order_id")
    def _onchange_purchase_order_id(self):
        """Смена заказа в шапке = полноценный повтор подбора строк.

        Раньше здесь только переносился `order_id` в строки, а
        `suggest_line_map` вызывался единственный раз — в `default_get`, и
        только если заказ подставился САМ. У поставщика с историей
        автоподстановка не срабатывала, пользователь выбирал заказ руками —
        и таблица так и оставалась пустой (все строки красные «сопоставьте
        вручную»), хотя движок сопоставил бы их мгновенно. Случай из
        практики: поступление из одной строки, сумма один в один с
        единственной строкой заказа.

        Что можно трогать, а что нет:
        - связь, стоявшую в базе на момент открытия (`initial_...`) — НЕТ,
          она не наша и снимается только явным действием пользователя;
        - выбор, сделанный пользователем руками, — НЕТ;
        - НАШУ прошлую подсказку (`suggested_...`) — да, сбрасываем и
          подсказываем заново, иначе выбор не того заказа с первой попытки
          оставлял бы в строках чужие строки заказа навсегда.
        """
        order = self.purchase_order_id
        for line in self.line_ids:
            if (line.purchase_line_id
                    and line.purchase_line_id == line.suggested_purchase_line_id
                    and line.purchase_line_id != line.initial_purchase_line_id):
                line.purchase_line_id = False
                line.suggested_purchase_line_id = False
            # Заказ шапки — фильтр по умолчанию: переносим его только в
            # строки, которые не сопоставлены, чтобы не сбить уже сделанный
            # ручной выбор другой строки заказа/другого заказа.
            if not line.purchase_line_id:
                line.order_id = order
        if not order:
            return

        # Строки заказа, уже занятые другими строками ЭТОГО документа (в том
        # числе по другому заказу), повторно не предлагаем — тот же принцип,
        # что и в default_get.
        taken_order_lines = self.env["purchase.order.line"]
        pending_move_lines = self.env["account.move.line"]
        pending = []
        for line in self.line_ids:
            if line.purchase_line_id:
                taken_order_lines |= line.purchase_line_id
            elif line.move_line_id:
                pending_move_lines |= line.move_line_id
                pending.append(line)
        if not pending:
            return

        line_map = self.env["purchase.bill.match"].suggest_line_map(
            order, pending_move_lines, taken_order_lines)
        for line in pending:
            suggested = line_map.get(line.move_line_id.id)
            if not suggested:
                continue
            line.purchase_line_id = suggested
            line.suggested_purchase_line_id = suggested
            line.order_id = suggested.order_id

    # ------------------------------------------------------------------
    # Открытие визарда (default_get вместо отдельного контроллера — так
    # проверки срабатывают независимо от того, кто и как открыл визард:
    # кнопка на форме, action-меню, тесты).
    # ------------------------------------------------------------------
    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        move_id = self.env.context.get("active_id")
        active_model = self.env.context.get("active_model")
        if not move_id or (active_model and active_model != "account.move"):
            return res
        move = self.env["account.move"].browse(move_id)
        if not move.exists():
            return res
        self._check_move_or_raise(move)

        Match = self.env["purchase.bill.match"]
        order = Match.suggest_order(move)
        res["move_id"] = move.id
        res["purchase_order_id"] = order.id if order else False

        # В 16.0 display_type — обязательное поле, у товарной строки оно
        # равно 'product' (не False — тем значением помечены только строки
        # заказа). Строка срока оплаты ('payment_term') этим же фильтром
        # отсекается.
        move_lines = move.invoice_line_ids.filtered(lambda l: l.display_type == "product")

        # КРИТИЧНО: строки, у которых purchase_line_id УЖЕ стоит (штатное
        # «Создать счёт» из заказа, ручной ввод, прошлый заход визарда),
        # никогда не отдаём на суд suggest_line_map — иначе при нескольких
        # заказах-кандидатах у поставщика (suggest_order вернёт пусто)
        # ячейка визарда осталась бы пустой, и «Применить» стёрло бы уже
        # верную связь (черновики с уже стоящей связью — обычное дело, и
        # проведённые документы со связью тоже возвращают в черновик).
        # Уже занятые строки заказа не предлагаем повторно и для ОСТАЛЬНЫХ
        # строк того же документа (`taken_order_lines`).
        already_linked = {}          # {move_line: order_line}, только уже связанные
        linked_move_lines = self.env["account.move.line"]
        taken_order_lines = self.env["purchase.order.line"]
        for move_line in move_lines:
            if move_line.purchase_line_id:
                already_linked[move_line] = move_line.purchase_line_id
                linked_move_lines |= move_line
                taken_order_lines |= move_line.purchase_line_id
        unlinked_lines = move_lines - linked_move_lines
        line_map = (Match.suggest_line_map(order, unlinked_lines, taken_order_lines)
                    if order else {})
        if "line_ids" in fields_list:
            line_vals = []
            for move_line in move_lines:
                existing = already_linked.get(move_line)
                suggested = line_map.get(move_line.id)
                chosen = existing or suggested
                line_vals.append((0, 0, {
                    "move_line_id": move_line.id,
                    "name": move_line.name,
                    "doc_quantity": move_line.quantity,
                    "doc_amount": move_line.price_subtotal,
                    "purchase_line_id": chosen.id if chosen else False,
                    "order_id": (chosen.order_id.id if chosen
                                 else (order.id if order else False)),
                    # Служебное поле: связь, КОТОРАЯ УЖЕ БЫЛА в базе на
                    # момент открытия визарда (а не подсказка). Только по
                    # нему action_apply отличает «пользователь осознанно
                    # снял существующую связь» от «мы её и не подставляли».
                    "initial_purchase_line_id": existing.id if existing else False,
                    # Второе служебное поле: то, что подсказали МЫ (и только
                    # мы — при уже стоявшей связи подсказка не запрашивалась
                    # вовсе). По нему `_onchange_purchase_order_id` понимает,
                    # что при смене заказа в шапке эту ячейку можно очистить
                    # и подсказать заново, не затирая ни существующую связь,
                    # ни ручной выбор пользователя.
                    "suggested_purchase_line_id": (
                        suggested.id if (suggested and not existing) else False),
                }))
            res["line_ids"] = line_vals
        return res

    _MOVE_TYPE_LABELS = {
        "in_refund": "корректировочный счёт/возврат от поставщика",
        "out_invoice": "счёт покупателю",
        "out_refund": "возврат покупателю",
        "entry": "запись журнала",
    }

    @api.model
    def _check_move_or_raise(self, move):
        move.ensure_one()
        if move.move_type != "in_invoice":
            kind = self._MOVE_TYPE_LABELS.get(move.move_type, move.move_type)
            raise UserError(_(
                "Этот инструмент работает только со счетами поставщиков "
                "(поступлениями). Текущий документ — «%s»; корректировочные "
                "счета и возвраты пока не обслуживаются, свяжите вручную.")
                % kind)
        if move.state != "draft":
            raise UserError(_(
                "Поступление уже не черновик (текущий статус — «%s»). "
                "Привязку с заказом делайте до проведения документа; если "
                "документ уже проведён — переведите его в черновик и "
                "свяжите, либо обратитесь за бэкофиллом.") % move.state)

    # ------------------------------------------------------------------
    # Применение
    # ------------------------------------------------------------------
    def action_apply(self):
        self.ensure_one()
        move = self.move_id
        self._check_move_or_raise(move)

        # Страховка от «полуприехавшей» строки визарда. Раньше здесь вылезала
        # системная «Операция не может быть завершена: обязательное поле не
        # задано… Поле: Строка документа (move_line_id)» — по ней нельзя было
        # понять ни что случилось, ни что делать (причина была в readonly-полях
        # без force_save, клиент их не отправлял). Сама причина устранена во
        # вью, но сообщение оставляем человеческим на случай рецидива.
        if any(not line.move_line_id for line in self.line_ids):
            raise UserError(_(
                "Окно потеряло привязку к строкам документа — применить связь "
                "нельзя. Закройте окно и откройте «Связать с заказом» заново; "
                "с документом при этом ничего не случилось. Если повторится — "
                "это ошибка модуля, сообщите разработчику."))

        Match = self.env["purchase.bill.match"]
        applied_orders = self.env["purchase.order"]
        applied_lines = []
        cleared_lines = []
        unchanged_lines = []
        skipped = []  # список (line, текст_причины)

        for line in self.line_ids:
            order_line = line.purchase_line_id

            if not order_line:
                # Пустой выбор — снятие связи, НО ТОЛЬКО если она изначально
                # была: initial_purchase_line_id хранит то, что реально
                # стояло в базе на момент открытия визарда (не подсказку).
                # Если строка изначально была пустой (мы её просто не
                # подставили — например, кандидатов не нашлось), снимать
                # нечего, и трогать её нельзя: иначе одна строка заказа при
                # нескольких кандидатах у поставщика могла бы остаться без
                # видимой связи из-за нашей же неудачной подсказки, а не
                # осознанного решения бухгалтера.
                if line.initial_purchase_line_id:
                    try:
                        with self.env.cr.savepoint():
                            move.write({"invoice_line_ids": [
                                (1, line.move_line_id.id, {"purchase_line_id": False})]})
                    except Exception:  # noqa: BLE001
                        self.env.invalidate_all()
                        _logger.exception(
                            "alphapi_purchase_bill_link: не удалось снять связь "
                            "со строки %s документа %s",
                            line.move_line_id.id, move.display_name)
                        skipped.append((line, _("не удалось снять связь — см. журнал сервера")))
                        continue
                    cleared_lines.append(line)
                continue

            if order_line == line.initial_purchase_line_id and line.qty_source == "order":
                # Связь уже стояла в базе, выбор строки заказа не менялся, и
                # пользователь не переключал «Количество» на «из документа»
                # (это единственный видимый в UI признак того, что строку
                # вообще трогали) — не переписываем количество/цену/
                # аналитику заново. Иначе открытие визарда ради ДРУГИХ строк
                # того же документа тихо перезаписывало бы уже верную строку
                # значениями «по умолчанию» (остаток заказа), что могло
                # разойтись с тем, как строка была заведена изначально.
                # Если пользователь всё же переключил количество — это
                # осознанная правка, применяем её обычным путём ниже.
                unchanged_lines.append(line)
                continue

            if not line.can_apply:
                skipped.append((line, line.note or _("причина не определена")))
                continue
            try:
                with self.env.cr.savepoint():
                    doc_vals = {
                        "name": line.name,
                        "quantity": line.computed_quantity,
                        "price_unit": line.computed_price_unit,
                    }
                    vals = Match.prepare_line_vals(order_line, move, line.move_line_id, doc_vals)
                    # Пишем через move.write(), не line.write() напрямую:
                    # только так гарантирован штатный пересчёт динамических
                    # строк движения (налоговая строка, строка срока
                    # оплаты) — прямая правка строки его не запускает.
                    move.write({"invoice_line_ids": [(1, line.move_line_id.id, vals)]})
            except UserError as exc:
                self.env.invalidate_all()
                skipped.append((line, exc.args[0] if exc.args else str(exc)))
                continue
            except Exception:  # noqa: BLE001 — одна строка не рвёт остальные
                self.env.invalidate_all()  # savepoint откатился — кеш ORM грязный
                _logger.exception(
                    "alphapi_purchase_bill_link: не удалось связать строку %s "
                    "документа %s со строкой заказа %s",
                    line.move_line_id.id, move.display_name, order_line.id)
                skipped.append((line, _(
                    "непредвиденная ошибка при записи — см. журнал сервера")))
                continue
            applied_lines.append(line)
            applied_orders |= order_line.order_id

        if not applied_lines and not cleared_lines and not skipped and not unchanged_lines:
            raise UserError(_(
                "Ни одна строка не сопоставлена со строкой заказа — нечего "
                "применять. Выберите заказ и строки в таблице либо закройте "
                "визард, если у этого документа заказа нет."))

        self._sync_invoice_origin(move)

        # Сообщение в чаттер пишем, только если реально что-то изменилось —
        # визард, открытый и закрытый без правок (все строки «без изменений»),
        # не должен молоть чаттер пустой записью.
        if applied_lines or cleared_lines or skipped:
            move.message_post(
                body=self._render_apply_summary(applied_lines, cleared_lines, skipped))
        return {"type": "ir.actions.act_window_close"}

    def _sync_invoice_origin(self, move):
        """Приводит `invoice_origin` в соответствие с тем, что фактически
        стоит на строках документа: добавляет имя заказа, если на документе
        появилась ссылка на него, и убирает — если ни одна строка на него
        больше не ссылается (снятие связи пустым выбором). Трогает только
        заказы, известные ЭТОМУ визарду (были кандидатами хотя бы одной
        строки) — остальные токены `invoice_origin` (например, вписанные
        вручную) не затрагивает. Идемпотентно: повторное применение не
        задваивает и не убирает лишнего."""
        self.ensure_one()
        known_orders = (self.line_ids.mapped("purchase_line_id.order_id")
                         | self.line_ids.mapped("order_id"))
        known_names = set(known_orders.mapped("name"))
        linked_names = set(move.invoice_line_ids.filtered(
            lambda l: l.display_type == "product").mapped("purchase_line_id.order_id.name"))
        linked_names.discard(False)

        existing = [x.strip() for x in (move.invoice_origin or "").split(",") if x.strip()]
        kept = [tok for tok in existing if tok not in known_names or tok in linked_names]
        for name in linked_names:
            if name not in kept:
                kept.append(name)
        new_origin = ", ".join(kept)
        if new_origin != (move.invoice_origin or ""):
            move.invoice_origin = new_origin

    @staticmethod
    def _render_apply_summary(applied_lines, cleared_lines, skipped):
        e = html_escape
        # Заголовок формулируется по факту случившегося, а не по одному
        # доминирующему статусу — иначе «проставлено 2, снято 1» выглядело
        # бы в заголовке как чистое «проставлено», а снятие терялось бы в
        # списках ниже.
        facts = []
        if applied_lines:
            facts.append(_("проставлена на %d строк(ах)") % len(applied_lines))
        if cleared_lines:
            facts.append(_("снята на %d строк(ах)") % len(cleared_lines))
        if skipped:
            facts.append(_("%d строк(и) требуют ручного сопоставления") % len(skipped))
        head = (_("Связь с заказом на закупку: %s.") % "; ".join(facts)) if facts else _(
            "Изменений нет.")
        parts = ["<p>%s</p>" % e(head)]
        if applied_lines:
            parts.append("<ul>")
            for line in applied_lines:
                parts.append("<li>%s → %s (%s: %s)</li>" % (
                    e(line.name or line.move_line_id.name or ""),
                    e(line.purchase_line_id.order_id.display_name),
                    e(_("количество")),
                    e("%.4g" % (line.computed_quantity or 0.0)),
                ))
            parts.append("</ul>")
        if cleared_lines:
            parts.append("<p>%s</p><ul>" % e(_("Связь снята со строк:")))
            for line in cleared_lines:
                parts.append("<li>%s</li>" % e(line.name or line.move_line_id.name or ""))
            parts.append("</ul>")
        if skipped:
            parts.append("<p>%s</p><ul>" % e(_(
                "Не связано (сопоставьте вручную):")))
            for line, reason in skipped:
                parts.append("<li>%s — %s</li>" % (
                    e(line.name or line.move_line_id.name or ""), e(reason)))
            parts.append("</ul>")
        return "".join(parts)


class PurchaseBillLinkLine(models.TransientModel):
    _name = "purchase.bill.link.line"
    _description = "Строка визарда «Связать с заказом» — одна строка документа"
    _order = "id"

    wizard_id = fields.Many2one(
        "purchase.bill.link.wizard", required=True, ondelete="cascade")
    move_line_id = fields.Many2one(
        "account.move.line", string="Строка документа", required=True, readonly=True)
    name = fields.Char(string="Наименование", readonly=True)
    currency_id = fields.Many2one(related="wizard_id.currency_id", string="Валюта")
    doc_quantity = fields.Float(
        string="Кол-во по документу", readonly=True, digits="Product Unit of Measure")
    doc_amount = fields.Monetary(
        string="Сумма без налога", readonly=True, currency_field="currency_id",
        help="Сумма строки документа БЕЗ НАЛОГА (price_subtotal) — не "
             "меняется применением визарда ни при каком варианте "
             "количества. Не путать с гросс-суммой из УПД: строка заказа "
             "может быть с налогом, документ — без (и наоборот), поэтому "
             "сопоставление и деление здесь ведутся по сумме без налога.")

    # Заказ ЭТОЙ строки — не related на шапку, а обычное поле со значением
    # по умолчанию из шапки на момент построения строк. Так пользователь
    # может для одной строки взять другой заказ того же поставщика, не
    # трогая заказ остальных строк и не завязывая domain на `parent.` (тот
    # ломается вне формы визарда — например, в тестах или списковых экшенах).
    order_id = fields.Many2one("purchase.order", string="Заказ строки")
    purchase_line_id = fields.Many2one(
        "purchase.order.line", string="Строка заказа",
        domain="[('order_id', '=', order_id), ('display_type', '=', False)]")
    initial_purchase_line_id = fields.Many2one(
        "purchase.order.line", string="Связь на момент открытия", readonly=True,
        help="Служебное поле, не для правки. То, что РЕАЛЬНО стояло в "
             "`account.move.line.purchase_line_id` на момент открытия "
             "визарда (не подсказка, если она была). Только по нему "
             "«Применить» отличает осознанное снятие связи (эта строка "
             "непуста, а «Строка заказа» пользователь очистил) от "
             "«подсказки не было — снимать нечего».")
    suggested_purchase_line_id = fields.Many2one(
        "purchase.order.line", string="Подсказано визардом", readonly=True,
        help="Служебное поле, не для правки. Строка заказа, которую подставил "
             "САМ визард — в отличие от «Связь на момент открытия», где то, "
             "что уже стояло в базе. Только по нему смена заказа в шапке "
             "понимает, какую ячейку можно пересобрать: свою прошлую "
             "подсказку — да, существующую связь и ручной выбор пользователя "
             "— нет.")
    qty_remaining = fields.Float(
        string="Остаток по заказу", compute="_compute_qty_remaining",
        digits="Product Unit of Measure",
        help="qty_to_invoice выбранной строки заказа на момент открытия "
             "визарда/выбора строки.")
    qty_source = fields.Selection(
        QTY_SOURCE_SELECTION, string="Количество", default="order", required=True,
        help="«Из заказа» (по умолчанию) — берём остаток по строке заказа, "
             "цена пересчитывается так, чтобы сумма строки документа не "
             "изменилась. «Из документа» — берём количество как в документе "
             "(например, если по заказу уже была частичная поставка).")
    computed_quantity = fields.Float(
        string="Количество к записи", compute="_compute_plan",
        digits="Product Unit of Measure")
    computed_price_unit = fields.Float(
        string="Цена к записи", compute="_compute_plan", digits="Product Price")
    can_apply = fields.Boolean(string="Можно применить", compute="_compute_plan")
    note = fields.Text(string="Предупреждение", compute="_compute_plan")

    # ------------------------------------------------------------------
    @api.depends("purchase_line_id")
    def _compute_qty_remaining(self):
        for line in self:
            line.qty_remaining = (
                line.purchase_line_id.qty_to_invoice if line.purchase_line_id else 0.0)

    @api.depends("purchase_line_id", "qty_source", "doc_quantity", "doc_amount", "move_line_id")
    def _compute_plan(self):
        for line in self:
            line.computed_quantity = 0.0
            line.computed_price_unit = 0.0
            line.can_apply = False
            order_line = line.purchase_line_id
            if not order_line:
                line.note = _("Строка заказа не выбрана — сопоставьте вручную.")
                continue

            notes = []
            move = line.wizard_id.move_id
            if move and order_line.order_id.currency_id != move.currency_id:
                line.note = _(
                    "Валюта заказа (%s) не совпадает с валютой документа "
                    "(%s) — сопоставьте вручную.") % (
                    order_line.order_id.currency_id.name, move.currency_id.name)
                continue

            qty_remaining = order_line.qty_to_invoice
            # У продукта с контролем «по полученному» и qty_received=0
            # штатный qty_to_invoice всегда 0 (в Odoo это буквально «нечего
            # выставлять, пока не приняли») — для НАШЕГО инструмента это не
            # повод отказывать: задумано «связь встанет, предупреждение,
            # не отказ» (такие строки встречаются регулярно). Поэтому при
            # «Из заказа» на такой строке подставляем количество документа —
            # предупреждение об этом добавляется ниже.
            receive_pending = (order_line.product_id.purchase_method == "receive"
                                and order_line.qty_received == 0)
            if line.qty_source == "order":
                qty = line.doc_quantity if receive_pending else qty_remaining
            else:
                qty = line.doc_quantity
            if qty <= 0:
                line.note = _(
                    "Количество для связи получилось нулевым или "
                    "отрицательным (остаток по заказу — %.4g) — сопоставьте "
                    "вручную.") % qty_remaining
                continue

            price_unit = round((line.doc_amount or 0.0) / qty, 2)
            # Сведение — строгое: 0.005 (полкопейки), не 0.01. При 0.01
            # порог "> 0.01" пропускал бы классический случай деления
            # (100.00 / 3 = 33.33, 33.33 * 3 = 99.99 — расхождение ровно
            # 0.01), а модуль обещает «сумма не меняется ни на копейку».
            if abs(round(price_unit * qty, 2) - round(line.doc_amount or 0.0, 2)) > 0.005:
                line.note = _(
                    "Сумма документа (%.2f) не сводится с выбранным "
                    "количеством (%.4g) при цене за единицу в 2 знака — "
                    "сопоставьте вручную; связь по этой строке применена не "
                    "будет.") % (line.doc_amount or 0.0, qty)
                continue

            if receive_pending:
                notes.append(_(
                    "Контроль по полученному: приёмка ещё не оформлена "
                    "(получено 0), поэтому количество к записи взято из "
                    "документа. Связь встанет, но статус заказа не "
                    "погаснет, пока не оформлено поступление."))
                # qty_to_invoice тут конструктивно 0 (см. выше) — для
                # предупреждений о задвоении сравниваем не с ним, а с тем,
                # сколько ещё НЕ выставлено от заказанного количества.
                # Иначе вторая УПД по тому же заказу на «по полученному»
                # продукте прошла бы вообще без единого предупреждения.
                ordered_remaining = order_line.product_qty - order_line.qty_invoiced
                if abs((line.doc_quantity or 0.0) - ordered_remaining) > 1e-4:
                    notes.append(_(
                        "В норме документ и заказ должны совпадать по "
                        "количеству — проверьте (документ: %.4g, заказано "
                        "и ещё не выставлено: %.4g).")
                        % (line.doc_quantity or 0.0, ordered_remaining))
                if qty > ordered_remaining + 1e-4:
                    notes.append(_(
                        "Превышение незакрытого количества по заказу "
                        "(заказано и ещё не выставлено: %.4g) — возможно, "
                        "по этому заказу уже выставлялся документ.")
                        % ordered_remaining)
            else:
                if abs((line.doc_quantity or 0.0) - qty_remaining) > 1e-4:
                    notes.append(_(
                        "В норме документ и заказ должны совпадать по "
                        "количеству — проверьте (документ: %.4g, остаток по "
                        "заказу: %.4g).") % (line.doc_quantity or 0.0, qty_remaining))
                if qty > qty_remaining + 1e-4:
                    notes.append(_(
                        "Превышение остатка по заказу (возможно, по этому "
                        "заказу уже выставлялся документ)."))
            doc_product = line.move_line_id.product_id
            if order_line.product_id and order_line.product_id != doc_product:
                notes.append(_(
                    "Продукт и счёт строки будут заменены на продукт заказа "
                    "(%s) — после применения проверьте счёт строки, при "
                    "необходимости поправьте вручную.") % order_line.product_id.display_name)

            line.computed_quantity = qty
            line.computed_price_unit = price_unit
            line.can_apply = True
            line.note = "\n".join(notes) if notes else False
