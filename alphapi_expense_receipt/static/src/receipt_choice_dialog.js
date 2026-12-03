/** @odoo-module */
// Copyright 2026 Альфа π (Sergey Pozdnyak)
// License: LGPL-3
//
// Простой диалог выбора для телефона: крупные кнопки-варианты (заголовок + подсказка)
// и «Отмена». Нужен в двух местах потока из «Моих расходов»: «к какому расходу
// прикрепить чек» и «чем платили». Закрытие крестиком или Esc — то же, что «Отмена».

import { Dialog } from "@web/core/dialog/dialog";

import { Component } from "@odoo/owl";

export class ReceiptChoiceDialog extends Component {
    choose(value) {
        this.props.onChoose(value);
        this.props.close();
    }
}

ReceiptChoiceDialog.template = "alphapi_expense_receipt.ReceiptChoiceDialog";
ReceiptChoiceDialog.components = { Dialog };
ReceiptChoiceDialog.props = {
    close: Function,
    title: String,
    body: { type: String, optional: true },
    // [{ value, label, hint?, primary?, disabled? }] — disabled: показать, но не дать
    // выбрать (расход уже отправлен, чек в него записать нельзя).
    choices: Array,
    onChoose: Function,
};
