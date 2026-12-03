/** @odoo-module */
// Copyright 2026 Альфа π (Sergey Pozdnyak)
// License: LGPL-3
//
// «Прикрепить квитанцию» на карточке расхода (штатный виджет attach_document):
// 1) на телефоне выбор файла ограничен картинками и PDF — телефон предлагает камеру;
// 2) после штатной загрузки пробуем прочитать QR чека из загруженных файлов и, если
//    он нашёлся, записать реквизиты в расход. Совпало — уведомление; расхождение
//    (с кнопкой «Всё равно записать»), дубль, ошибка — диалог. Штатную загрузку это
//    не ломает: вложение уже сохранено, любой сбой распознавания — молча
//    (console.debug).
// Другие модели виджет использует как раньше — патч проверяет resModel.

import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { AttachDocumentWidget } from "@web/views/widgets/attach_document/attach_document";

import { errorMessage, looksLikeReceiptQr, readQrFromFile } from "./receipt_qr";
import { ReceiptFlow } from "./receipt_flow";

const EXPENSE_MODEL = "hr.expense";

patch(AttachDocumentWidget.prototype, "alphapi_expense_receipt.AttachDocumentWidget", {
    setup() {
        this._super(...arguments);
        this.alphapiReceiptFlow = new ReceiptFlow({
            orm: this.env.services.orm,
            dialog: useService("dialog"),
            notification: useService("notification"),
            http: useService("http"),
            action: useService("action"),
        });
        // Только на телефоне: там такой accept даёт камеру в выборе файла. На
        // компьютере оставляем штатный «*» — там прикладывают что угодно.
        if (this.props.record.resModel === EXPENSE_MODEL && this.env.isSmall) {
            this.fileInput.accept = "image/*,application/pdf";
        }
    },

    async onFileUploaded(files) {
        // _super вызывается до первого await: после него this._super уже другой.
        const result = await this._super(...arguments);
        if (this.props.record.resModel === EXPENSE_MODEL) {
            try {
                await this._alphapiReadReceipt();
            } catch (error) {
                console.debug("alphapi_expense_receipt: чек из вложения не разобран", error);
            }
        }
        return result;
    },

    async _alphapiReadReceipt() {
        const files = [...(this.fileInput.files || [])];
        let qr = null;
        for (const file of files) {
            try {
                const text = await readQrFromFile(file);
                if (text && looksLikeReceiptQr(text)) {
                    qr = text.trim();
                    break;
                }
            } catch (error) {
                console.debug("alphapi_expense_receipt: QR из файла не прочитан", file && file.name, error);
            }
        }
        if (!qr) {
            return;
        }
        await this._alphapiApplyReceipt(qr, false);
    },

    async _alphapiApplyReceipt(qr, force) {
        const record = this.props.record;
        const flow = this.alphapiReceiptFlow;
        let result;
        try {
            result = await this.env.services.orm.call(
                EXPENSE_MODEL,
                "alphapi_receipt_apply",
                [[record.resId], qr],
                { force }
            );
        } catch (error) {
            flow.alert(
                "Чек не прикреплён",
                `QR чека прочитан, но реквизиты не записаны.\n\n${errorMessage(error)}`
            );
            return;
        }
        if (result.status === "ok") {
            await record.load();
            record.model.notify();
            let message = "QR чека прочитан, реквизиты записаны.";
            if (result.already) {
                message = "QR чека прочитан: этот чек уже прикреплён к расходу.";
            } else if (result.filled) {
                message += " Сумма и дата расхода заполнены из чека.";
            }
            flow.notify(message, "success");
            return;
        }
        if (result.status === "mismatch") {
            flow.showProblem(result, {
                retryLabel: "Всё равно записать",
                onRetry: () => this._alphapiApplyReceipt(qr, true),
            });
            return;
        }
        flow.showProblem(result);
    },
});
