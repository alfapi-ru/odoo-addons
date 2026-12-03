/** @odoo-module */
// Copyright 2026 Альфа π (Sergey Pozdnyak)
// License: LGPL-3
//
// Кнопка «Сканировать чек» в «Моих расходах» — и в списке, и в канбане (на телефоне
// список не mobile-friendly, открывается канбан). Шаблоны кнопок расширены в
// expense_buttons.xml, методы — патчем штатных контроллеров hr_expense (те же
// классы, что у кнопок «Сканировать/Загрузить»), так что работают все вьюхи расходов
// с js_class hr_expense_tree / hr_expense_dashboard_tree / hr_expense_kanban /
// hr_expense_dashboard_kanban. На отчётах (hr.expense.sheet) кнопка скрыта по isExpense.
//
// Штатная «Загрузить» / «Сканировать» (и перетаскивание файла в список): если загружен
// один файл и в нём читается QR чека — вместо пустого расхода с именем файла идёт наш
// поток (найти расход под чек или завести новый, файл — в расход). Нет QR или файлов
// несколько — штатное поведение.

import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";

import { ExpenseListController } from "@hr_expense/views/list";
import { ExpenseKanbanController } from "@hr_expense/views/kanban";

import { BUSY_NOTICE, ReceiptFlow } from "./receipt_flow";
import { readQrFromFile } from "./receipt_qr";

const ReceiptScanButton = {
    setup() {
        this._super(...arguments);
        this.alphapiReceiptFlow = new ReceiptFlow({
            orm: useService("orm"),
            dialog: useService("dialog"),
            notification: useService("notification"),
            http: useService("http"),
            action: useService("action"),
        });
        this.alphapiReceiptBusy = false;
    },

    async alphapiReload() {
        // Как ExpenseListController.onClick в hr_expense/views/list.js.
        await this.model.root.load();
        this.render(true);
    },

    async onAlphapiScanReceipt() {
        if (this.alphapiReceiptBusy) {
            // Старые iPhone не сообщают об отмене камеры — не молчать на повторное нажатие.
            this.alphapiReceiptFlow.notify(BUSY_NOTICE, "info");
            return;
        }
        this.alphapiReceiptBusy = true;
        try {
            await this.alphapiReceiptFlow.listFlow(() => this.alphapiReload());
        } finally {
            this.alphapiReceiptBusy = false;
        }
    },

    async onChangeFileInput() {
        // _super в патче Odoo 16 действует только до первого await — берём заранее.
        const standard = this._super.bind(this);
        const input = this.fileInput && this.fileInput.el;
        const files = input ? [...(input.files || [])] : [];
        if (!this.isExpense || files.length !== 1 || this.alphapiReceiptBusy) {
            return standard(...arguments);
        }
        let qr = null;
        try {
            qr = await readQrFromFile(files[0]);
        } catch (error) {
            qr = null;
        }
        if (!qr) {
            return standard(...arguments);
        }
        this.alphapiReceiptBusy = true;
        try {
            await this.alphapiReceiptFlow.uploadFlow(qr, files, () => this.alphapiReload());
        } finally {
            this.alphapiReceiptBusy = false;
            input.value = "";
        }
    },
};

patch(ExpenseListController.prototype, "alphapi_expense_receipt.ExpenseListController", ReceiptScanButton);
patch(ExpenseKanbanController.prototype, "alphapi_expense_receipt.ExpenseKanbanController", ReceiptScanButton);
