/** @odoo-module */
// Copyright 2026 Альфа π (Sergey Pozdnyak)
// License: LGPL-3
//
// Кнопка «Сканировать чек» в шапке карточки расхода (view_widgets:
// alphapi_receipt_scan): сохранить запись → камера → QR → реквизиты в расход
// (расхождение суммы/даты — вопрос) → диалог «Фото чека» → камера → вложение.

import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";

import { Component, useState } from "@odoo/owl";

import { BUSY_NOTICE, ReceiptFlow } from "./receipt_flow";

export class ReceiptScanWidget extends Component {
    setup() {
        this.flow = new ReceiptFlow({
            orm: useService("orm"),
            dialog: useService("dialog"),
            notification: useService("notification"),
            http: useService("http"),
            action: useService("action"),
        });
        this.state = useState({ busy: false });
    }

    get hasReceipt() {
        return Boolean(this.props.record.data.alphapi_receipt_fn);
    }

    async isDirty() {
        const record = this.props.record;
        return typeof record.isDirty === "function" ? await record.isDirty() : record.isDirty;
    }

    async reload() {
        const record = this.props.record;
        await record.load();
        record.model.notify();
    }

    /**
     * Фото пришло после «Без фото» (старый браузер без события отмены): форму не
     * перечитываем, если сотрудник уже начал её править, — иначе правки пропадут.
     */
    async reloadAfterLatePhoto() {
        if (await this.isDirty()) {
            this.flow.notify(
                "Фото чека прикреплено. Сохраните карточку — оно появится во вложениях.",
                "info"
            );
            return;
        }
        await this.reload();
    }

    async onClick() {
        if (this.state.busy) {
            this.flow.notify(BUSY_NOTICE, "info");
            return;
        }
        this.state.busy = true;
        try {
            const record = this.props.record;
            // Сохраняем только новую или изменённую запись: save() проверяет
            // обязательную «Категорию» даже у чистой записи, а расход, заведённый
            // сканом из списка, как раз без категории — скан не стартовал бы.
            // Не сохранилось — форма сама подсветит незаполненные поля.
            if (!record.resId || (await this.isDirty())) {
                if (!(await record.save())) {
                    return;
                }
            }
            const expenseId = record.resId;
            if (!expenseId) {
                return;
            }
            const qr = await this.flow.scan();
            if (!qr) {
                return;
            }
            const result = await this.flow.apply(expenseId, qr);
            if (!result) {
                return;
            }
            await this.reload();
            this.flow.notify(result.message, "success");
            if (await this.flow.photoStep(expenseId, result, () => this.reloadAfterLatePhoto())) {
                await this.reload();
            }
        } finally {
            this.state.busy = false;
        }
    }
}

ReceiptScanWidget.template = "alphapi_expense_receipt.ReceiptScanWidget";
ReceiptScanWidget.props = {
    ...standardWidgetProps,
};
ReceiptScanWidget.extractProps = () => ({});

registry.category("view_widgets").add("alphapi_receipt_scan", ReceiptScanWidget);
