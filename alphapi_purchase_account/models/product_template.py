# -*- coding: utf-8 -*-
from odoo import api, models


class ProductTemplate(models.Model):
    _inherit = "product.template"

    # ------------------------------------------------------------------
    # Гард «Контроль счетов» для услуг
    #
    # Заводское значение purchase_method — 'receive' («по полученному
    # количеству»). Для складского товара оно верно, для услуги смертельно:
    # складского поступления у услуги не бывает (stock.picking по заказу не
    # создаётся), поэтому qty_received сам никогда не заполнится, qty_to_invoice
    # остаётся 0, invoice_status='no', и поступление с заказа кнопкой не создать.
    #
    # Режим гарда — МЯГКИЙ (страховка, а не запрет):
    #   * при создании услуга всегда получает 'purchase';
    #   * при переводе существующей карточки в тип «Услуга» — тоже;
    #   * прямую ручную правку поля на сохранённой карточке НЕ трогаем.
    # Так закрыт заводской дефолт, но осознанное исключение (политика «счёт
    # только после подтверждения оказания», у услуг qty_received правится
    # руками) остаётся возможным.
    #
    # constrains здесь сознательно не используется: ValidationError посреди
    # установки или обновления стороннего модуля, заводящего сервисный
    # продукт, уронил бы всё обновление базы.
    # ------------------------------------------------------------------

    @api.model
    def _alphapi_vals_is_service(self, vals):
        """Услуга ли это по значениям создания.

        Тип приходит либо как detailed_type (UI, импорт), либо как type
        (легаси-вызовы XML-RPC). Приводим через штатный маппинг, чтобы
        сервисные подтипы (event и прочие расширения, которые ядро мапит
        в type='service') тоже считались услугой."""
        raw_type = vals.get("detailed_type") or vals.get("type") or "consu"
        return self._detailed_type_mapping().get(raw_type, raw_type) == "service"

    @api.model_create_multi
    def create(self, vals_list):
        """Новая карточка-услуга рождается с «по заказанному количеству».

        Покрывает все пути создания: форму, импорт, XML-RPC, дублирование
        (copy несёт старое значение в vals) и создание через product.product —
        делегация _inherits вызывает product.template.create()."""
        for vals in vals_list:
            if self._alphapi_vals_is_service(vals) and vals.get("purchase_method") != "purchase":
                vals["purchase_method"] = "purchase"
        return super().create(vals_list)

    def write(self, vals):
        """Карточку перевели в тип «Услуга» — переставляем и контроль счетов.

        Только когда сам purchase_method в этой же записи не задан: если
        пользователь меняет тип и политику одновременно, его выбор главнее."""
        res = super().write(vals)
        if ("detailed_type" in vals or "type" in vals) and "purchase_method" not in vals:
            to_fix = self.filtered(
                lambda tmpl: tmpl.type == "service" and tmpl.purchase_method == "receive"
            )
            if to_fix:
                super(ProductTemplate, to_fix).write({"purchase_method": "purchase"})
        return res

    @api.onchange("detailed_type")
    def _alphapi_onchange_type_purchase_method(self):
        """Показать правильное значение в форме сразу, до сохранения.

        Со штатными onchange на смену типа не конфликтует: ни один из них
        purchase_method не трогает."""
        if self.type == "service" and self.purchase_method == "receive":
            self.purchase_method = "purchase"
