# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak) <tech@alfapi.ru>
# License LGPL-3.
from odoo import api, fields, models, Command
from odoo.exceptions import UserError

CAREER_FIRED_PARAM = "alphapi_partner_career.fired_category_id"


class ResPartner(models.Model):
    _inherit = "res.partner"

    career_root_id = fields.Many2one(
        "res.partner",
        string="Карьера (корень)",
        index=True,
        copy=False,
        help="Корень карьерной цепочки. Все карточки одного физического человека "
             "ссылаются на один корень. Корень ссылается сам на себя.",
    )
    employment_date_start = fields.Date(
        string="Начало работы",
        copy=False,
    )
    employment_date_end = fields.Date(
        string="Окончание работы",
        copy=False,
    )
    career_count = fields.Integer(
        string="Карточек в карьере",
        compute="_compute_career_count",
    )

    def copy_data(self, default=None):
        """Фикс AccessError при копировании res.partner для не-администраторов.

        В сторонней сборке Odoo, для которой написан модуль, у контакта есть поле
        facsimile_internal (binary), закрытое группой «Administration / Access Rights».
        models.copy_data() читает self[name] для каждого копируемого поля — и падает с
        AccessError, если поле есть в БД, но пользователь не в нужной группе.

        Решение: подмешиваем facsimile_internal=False в default ДО вызова super().
        Odoo видит, что значение уже есть в default, и не читает self[name] для этого поля
        (copy_data исключает поля из default при построении vals).
        Ключ подмешивается только если такое поле есть у модели: в чистой Odoo его нет,
        и лишний ключ уронил бы create с «Invalid field».
        """
        default = dict(default or {})
        if "facsimile_internal" in self._fields:
            default.setdefault("facsimile_internal", False)
        return super().copy_data(default=default)

    @api.model
    def _career_fired_category_id(self):
        """id тега «Уволен» (res.partner.category).

        Порядок:
        1. параметр alphapi_partner_career.fired_category_id — число, и тег с таким id
           существует (архивный тоже подходит) → он;
        2. иначе тег с именем «Уволен» (точное совпадение, архивный тоже, как есть,
           без разархивирования) → он;
        3. иначе создаём тег «Уволен».
        Найденный или созданный id записывается в параметр. Мусор в параметре
        считается «не задан». Параметр и тег — через sudo(): у пользователя может не быть
        прав на системные параметры и на создание тегов.
        """
        icp = self.env["ir.config_parameter"].sudo()
        category = self.env["res.partner.category"].sudo().with_context(active_test=False)
        raw = icp.get_param(CAREER_FIRED_PARAM)
        try:
            param_id = int(raw)
        except (TypeError, ValueError):
            param_id = 0
        if param_id > 0 and category.browse(param_id).exists():
            return param_id
        tag = category.search([("name", "=", "Уволен")], order="id", limit=1)
        if not tag:
            tag = category.create({"name": "Уволен"})
        icp.set_param(CAREER_FIRED_PARAM, str(tag.id))
        return tag.id

    @api.depends("career_root_id")
    def _compute_career_count(self):
        for p in self:
            if p.career_root_id:
                p.career_count = self.with_context(active_test=False).search_count(
                    [("career_root_id", "=", p.career_root_id.id)]
                )
            else:
                p.career_count = 0

    def action_partner_change_job(self):
        """Действие «Сменить место работы».

        Алгоритм:
        1. Копируем текущую карточку (copy_data-фикс гарантирует успех для всех пользователей).
        2. На копии: career_root_id = корень цепочки, employment_date_start = сегодня.
        3. На оригинале: employment_date_end = сегодня (если ещё не заполнено), тег «Уволен»,
           active = False.
        ВАЖНО: копия делается ДО тегирования оригинала, чтобы тег «Уволен» не перешёл на новую.
        """
        if len(self) != 1:
            raise UserError(
                "Выберите ровно один контакт: «Сменить место работы» "
                "копирует одну карточку. Отметьте одного человека и повторите."
            )
        today = fields.Date.context_today(self)

        # Определяем корень цепочки; если поле ещё не заполнено — корень = сам контакт.
        # career_root_id оригинала проставляем в финальном write (ниже), а не отдельно,
        # чтобы при сбое copy() не осталось «полу-состояния».
        root = self.career_root_id or self

        # id тега «Уволен»: из параметра, иначе найденный или созданный тег
        fired_id = self._career_fired_category_id()

        # Копируем карточку ДО архивирования / тегирования оригинала
        new = self.copy({
            "career_root_id": root.id,
            "employment_date_start": today,
            "employment_date_end": False,
            "active": True,
        })
        # Страховка для цепочки 3+: если у оригинала уже был тег «Уволен» (его карточку
        # когда-то архивировали и реактивировали), он скопировался бы на новую — снимаем.
        new.write({"category_id": [Command.unlink(fired_id)]})

        # Архивируем оригинал одним write: дата окончания, тег «Уволен», корень цепочки, скрытие
        old_vals = {
            "employment_date_end": self.employment_date_end or today,
            "category_id": [Command.link(fired_id)],
            "active": False,
        }
        if not self.career_root_id:
            old_vals["career_root_id"] = root.id
        # Архивирующий write — в чистом контексте (та же мина с active_test, что и в
        # _career_link_existing): проверка сторонней сборки при архивировании иначе
        # может посчитать архивного пользователя за активного и ложно заблокировать архив.
        self.env["res.partner"].browse(self.ids).write(old_vals)

        # Открываем новую карточку для заполнения нового места работы
        return {
            "type": "ir.actions.act_window",
            "res_model": "res.partner",
            "res_id": new.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_open_career(self):
        """Смарт-кнопка «Карьера» — открывает все карточки цепочки (включая архивные)."""
        self.ensure_one()
        root = self.career_root_id or self
        return {
            "type": "ir.actions.act_window",
            "name": "Карьера",
            "res_model": "res.partner",
            "view_mode": "tree,form",
            "domain": [("career_root_id", "=", root.id)],
            "context": {"active_test": False},
        }

    def _career_full_set(self):
        """Расширить self до полного набора карточек: подтянуть всех членов уже
        существующих карьерных цепочек (включая архивных).

        Нужно, чтобы «привязать к архивной»/слить две частичные цепочки работало:
        достаточно указать любую карточку цепочки — остальные подтянутся сами.
        """
        Partner = self.with_context(active_test=False)
        ids = set(self.ids)
        roots = {p.career_root_id.id for p in self if p.career_root_id}
        if roots:
            ids |= set(Partner.search([("career_root_id", "in", list(roots))]).ids)
        return Partner.browse(list(ids))

    def _career_link_existing(self, current, transition_date=None):
        """Связать набор УЖЕ существующих карточек одного человека в одну карьеру.

        В отличие от action_partner_change_job (та копирует карточку под новое место),
        здесь все карточки уже есть — мы их только сшиваем: actual оставляем активной,
        прочие архивируем с тегом «Уволен». Ничего не создаём и не удаляем.

        self            — набор карточек (2..N), один физический человек.
        current         — карточка актуального места работы (останется активной).
        transition_date — дата перехода; по умолчанию сегодня. Ставится концом работы
                          уходящей активной карточке и началом — актуальной (только в
                          пустые поля). Уже-архивным историческим карточкам даты не трогаем.
        """
        full = self._career_full_set()
        if len(full) < 2:
            raise UserError(
                "Связать как карьеру можно минимум две карточки одного человека.\n"
                "Отметь все карточки этого человека (можно и архивные) и повтори."
            )
        if current not in full:
            raise UserError(
                "Актуальная карточка должна быть из набора связываемых.\n"
                "Выбери «актуальной» одну из отмеченных карточек."
            )
        today = transition_date or fields.Date.context_today(self)
        fired_id = self._career_fired_category_id()

        # Корень цепочки = самая ранняя по дате создания карточка (ссылается сама на себя).
        root = min(full, key=lambda p: p.create_date)
        full.write({"career_root_id": root.id})

        others = full - current
        # Кто архивируется ИМЕННО сейчас (был активен) — тем проставляем дату окончания.
        closing_now = others.filtered(lambda p: p.active and not p.employment_date_end)
        if closing_now:
            closing_now.write({"employment_date_end": today})
        # Архивирующий write — в ЧИСТОМ контексте, без active_test=False, который тащит
        # _career_full_set. Проверка сторонней сборки при архиве ищет связанных
        # пользователей через res.users.search(...); в контексте active_test=False этот
        # поиск возвращает И АРХИВНЫХ пользователей → ложно блокирует архив («связан с
        # активным пользователем», хотя пользователь уже выключен). Дефолтный контекст
        # оставляет в поиске только реально активных.
        self.env["res.partner"].browse(others.ids).write({
            "active": False,
            "category_id": [Command.link(fired_id)],
        })

        current_vals = {
            "active": True,
            "category_id": [Command.unlink(fired_id)],
        }
        if not current.employment_date_start:
            current_vals["employment_date_start"] = today
        current.write(current_vals)
        return root
