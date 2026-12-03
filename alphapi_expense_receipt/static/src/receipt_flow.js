/** @odoo-module */
// Copyright 2026 Альфа π (Sergey Pozdnyak)
// License: LGPL-3
//
// Общий поток «скан QR чека → расход → фото» для кнопки на карточке расхода и для
// кнопки в «Моих расходах». Сервисы передаются снаружи (useService в setup
// компонента), поэтому поток живёт столько же, сколько компонент.
//
// Камера для фото открывается кнопкой «Сфотографировать чек» в диалоге, а не сама:
// браузер телефона открывает камеру/выбор файла только в ответ на нажатие, а после
// сканирования и запроса к серверу это «разрешение на жест» уже истекло.
//
// Длинные многоабзацные тексты (дубль, расхождение, отказ) — диалогом, короткие
// (успех, «без фото», камера) — уведомлением.

import { AlertDialog, ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { checkFileSize } from "@web/core/utils/files";

import { errorMessage, readQrFromFile } from "./receipt_qr";
import { ReceiptChoiceDialog } from "./receipt_choice_dialog";
// Своё окно сканера, не штатное web/webclient/barcode: см. шапку receipt_scanner_dialog.js.
import { ReceiptScannerDialog } from "./receipt_scanner_dialog";

export const BUSY_NOTICE =
    "Сканирование уже идёт. Если окно камеры закрылось без снимка, подождите пару секунд " +
    "или обновите страницу.";

export const NO_PHOTO_WARNING =
    "Фото чека не приложено — сфотографируйте чек кнопкой «Сканировать чек» или " +
    "«Прикрепить квитанцию» на карточке расхода. Пока фото нет, расход виден в фильтре «Без чека».";

const PROBLEM_TITLES = {
    duplicate: "Чек уже прикреплён",
    occupied: "У расхода уже другой чек",
    mismatch: "Чек не совпадает с расходом",
};

// Выбор файла/камера: если событие cancel не пришло (старые браузеры), отменой
// считается возврат на страницу без файла через секунду; совсем никакого сигнала —
// через 5 минут. Снимок, пришедший позже, всё равно прикрепляется (onLateFiles).
// 3 с, а не 1: на слабых Android снимок из камеры приходит в страницу не сразу, и при
// секунде сотрудник сначала видел «Без фото», а потом «Фото прикреплено» (ревью 29.09).
const PICK_FOCUS_GRACE_MS = 3000;
const PICK_MAX_WAIT_MS = 5 * 60 * 1000;
// Держим ссылку на последнее поле выбора, пока браузер не вернул снимок.
let pendingPicker = null;

/**
 * Открыть камеру (или выбор файла) и дождаться снимка. Вызывать синхронно из
 * обработчика нажатия. Отмена — пустой список: событие cancel (Chrome 113+,
 * Safari 16.4+, Firefox 91+), иначе — возврат на страницу без файла.
 *
 * @param {Function} [onLateFiles] снимок пришёл после того, как ожидание уже
 *     закончилось пустым списком
 */
export function pickFiles({ accept = "image/*", capture = "environment", onLateFiles = null } = {}) {
    return new Promise((resolve) => {
        const input = document.createElement("input");
        input.type = "file";
        input.accept = accept;
        if (capture) {
            input.setAttribute("capture", capture);
        }
        pendingPicker = input;
        let finished = false;
        let left = false;
        let graceTimer = null;
        const onLeave = () => {
            left = true;
        };
        const onBack = () => {
            if (!left || finished) {
                return;
            }
            clearTimeout(graceTimer);
            graceTimer = setTimeout(() => {
                if (!input.files || !input.files.length) {
                    finish([]);
                }
            }, PICK_FOCUS_GRACE_MS);
        };
        const onVisibility = () => {
            if (document.visibilityState === "hidden") {
                onLeave();
            } else {
                onBack();
            }
        };
        const capTimer = setTimeout(() => finish([]), PICK_MAX_WAIT_MS);
        const finish = (files) => {
            if (finished) {
                return;
            }
            finished = true;
            clearTimeout(capTimer);
            clearTimeout(graceTimer);
            window.removeEventListener("blur", onLeave);
            window.removeEventListener("focus", onBack);
            document.removeEventListener("visibilitychange", onVisibility);
            resolve(files);
        };
        input.addEventListener("change", () => {
            const files = [...(input.files || [])];
            if (pendingPicker === input) {
                pendingPicker = null;
            }
            if (finished) {
                if (files.length && onLateFiles) {
                    onLateFiles(files);
                }
                return;
            }
            finish(files);
        });
        input.addEventListener("cancel", () => {
            if (pendingPicker === input) {
                pendingPicker = null;
            }
            finish([]);
        });
        window.addEventListener("blur", onLeave);
        window.addEventListener("focus", onBack);
        document.addEventListener("visibilitychange", onVisibility);
        input.click();
    });
}

/**
 * Загрузить файлы вложениями «ни к чему» (hr.expense, id 0) — как штатная кнопка
 * «Загрузить» в списке расходов. Привязку к расходу делает сервер после проверки.
 */
export async function uploadAttachments(http, files) {
    const raw = await http.post(
        "/web/binary/upload_attachment",
        {
            csrf_token: odoo.csrf_token,
            ufile: files,
            model: "hr.expense",
            id: 0,
        },
        "text"
    );
    let parsed;
    try {
        parsed = JSON.parse(raw);
    } catch (error) {
        return { ids: [], errors: ["Сервер не принял файл."] };
    }
    const list = Array.isArray(parsed) ? parsed : [parsed];
    return {
        ids: list.filter((item) => item && item.id).map((item) => item.id),
        errors: list.filter((item) => item && item.error).map((item) => item.error),
    };
}

export class ReceiptFlow {
    /**
     * @param {{orm, dialog, notification, http, action}} services
     */
    constructor(services) {
        this.orm = services.orm;
        this.dialog = services.dialog;
        this.notification = services.notification;
        this.http = services.http;
        this.action = services.action;
    }

    notify(message, type = "info", options = {}) {
        return this.notification.add(message, { type, ...options });
    }

    alert(title, body) {
        this.dialog.add(AlertDialog, { title, body, confirmLabel: "Понятно" });
    }

    /**
     * Окно сканера → строка QR или null (закрыли, камера не дала кадр). Если QR
     * прочитан с фото («Сфотографировать чек» в окне), снимок запоминается в
     * this.scannedFiles — photoStep прикрепит его без второго вопроса.
     */
    async scan() {
        this.scannedFiles = null;
        const result = await new Promise((resolve) => {
            let got = null;
            this.dialog.add(
                ReceiptScannerDialog,
                {
                    onResult: (value) => {
                        got = value;
                    },
                    onPhotoClick: () => pickFiles({ accept: "image/*", capture: "environment" }),
                },
                { onClose: () => resolve(got) }
            );
        });
        if (!result) {
            return null;
        }
        if (result.text) {
            return String(result.text).trim();
        }
        const files = (await result.photo) || [];
        if (!files.length) {
            return null;
        }
        const qr = await readQrFromFile(files[0]);
        if (!qr) {
            this.alert(
                "QR-код не распознан",
                "На фото не удалось прочитать QR-код чека.\n\nСфотографируйте сам QR крупно — " +
                    "чтобы он занимал заметную часть кадра, был резким, без бликов и ровным " +
                    "(придержите чек пальцем, чтобы бумага не выгибалась). Если QR на чеке смазан — " +
                    "заведите расход вручную и прикрепите фото кнопкой «Прикрепить квитанцию»."
            );
            return null;
        }
        this.scannedFiles = files;
        return qr;
    }

    /**
     * Да/нет-диалог → Promise<boolean>. Крестик и Esc — «нет».
     */
    confirm({ title, body, confirmLabel, cancelLabel }) {
        return new Promise((resolve) => {
            let confirmed = false;
            this.dialog.add(
                ConfirmationDialog,
                {
                    title,
                    body,
                    confirmLabel,
                    cancelLabel,
                    confirm: () => {
                        confirmed = true;
                    },
                    cancel: () => {},
                },
                { onClose: () => resolve(confirmed) }
            );
        });
    }

    /**
     * Выбор из вариантов → Promise<value|null>. Крестик, Esc, «Отмена» — null.
     */
    choose({ title, body, choices }) {
        return new Promise((resolve) => {
            let chosen = null;
            this.dialog.add(
                ReceiptChoiceDialog,
                {
                    title,
                    body,
                    choices,
                    onChoose: (value) => {
                        chosen = value;
                    },
                },
                { onClose: () => resolve(chosen) }
            );
        });
    }

    openExpense(expenseId) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "hr.expense",
            res_id: expenseId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    /**
     * Дубль, чужой чек на расходе, расхождение — диалогом (тексты многоабзацные).
     * У дубля, который пользователь вправе открыть, — кнопка «Открыть расход».
     *
     * @param {Object} result ответ сервера
     * @param {{retryLabel?: string, onRetry?: Function}} [retry] вторая кнопка
     *     «всё равно записать» (поток «Прикрепить квитанцию»)
     */
    showProblem(result, { retryLabel, onRetry } = {}) {
        const title = PROBLEM_TITLES[result.status] || "Чек не прикреплён";
        if (onRetry) {
            this.dialog.add(ConfirmationDialog, {
                title,
                body: result.message,
                confirmLabel: retryLabel || "Всё равно записать",
                cancelLabel: "Не записывать",
                confirm: () => {
                    onRetry();
                },
                cancel: () => {},
            });
            return;
        }
        if (result.status === "duplicate" && result.expense_id && result.can_open) {
            this.dialog.add(ConfirmationDialog, {
                title,
                body: result.message,
                confirmLabel: "Открыть расход",
                cancelLabel: "Закрыть",
                confirm: () => {
                    this.openExpense(result.expense_id);
                },
                cancel: () => {},
            });
            return;
        }
        this.alert(title, result.message);
    }

    /**
     * Записать чек в расход; при расхождении суммы/даты — спросить. Результат
     * сервера со status "ok" или null (отказались, дубль, у расхода другой чек).
     */
    async apply(expenseId, qr) {
        let result = await this.orm.call("hr.expense", "alphapi_receipt_apply", [[expenseId], qr], {
            force: false,
        });
        if (result.status === "mismatch") {
            const confirmed = await this.confirm({
                title: PROBLEM_TITLES.mismatch,
                body: result.message,
                confirmLabel: "Всё равно прикрепить",
                cancelLabel: "Отмена",
            });
            if (!confirmed) {
                return null;
            }
            result = await this.orm.call("hr.expense", "alphapi_receipt_apply", [[expenseId], qr], {
                force: true,
            });
        }
        if (result.status !== "ok") {
            this.showProblem(result);
            return null;
        }
        return result;
    }

    /**
     * Диалог «Сфотографируйте чек» → снимки (массив, пустой — отменили камеру) или
     * null («Без фото»).
     */
    askPhoto(result, onLateFiles) {
        const lines = [];
        if (result.already) {
            lines.push(`Чек уже прикреплён к расходу «${result.expense_name}».`);
        } else {
            lines.push(`Реквизиты чека ${result.receipt.label} записаны в расход «${result.expense_name}».`);
        }
        if (result.attachment_count) {
            lines.push(
                `У расхода уже есть вложения (${result.attachment_count}). Если среди них нет фото ` +
                    "или PDF этого чека — сфотографируйте его."
            );
        } else {
            lines.push(
                "Сфотографируйте чек целиком, чтобы читались QR-код и сумма: фото чека с QR " +
                    "подтверждает расход."
            );
        }
        return new Promise((resolve) => {
            let picking = false;
            this.dialog.add(
                ConfirmationDialog,
                {
                    title: "Фото чека",
                    body: lines.join("\n\n"),
                    confirmLabel: "Сфотографировать чек",
                    cancelLabel: "Без фото",
                    confirm: () => {
                        // Синхронно, внутри нажатия: иначе телефон не откроет камеру.
                        picking = true;
                        pickFiles({ accept: "image/*", capture: "environment", onLateFiles }).then(
                            resolve
                        );
                    },
                    cancel: () => {},
                },
                {
                    onClose: () => {
                        if (!picking) {
                            resolve(null);
                        }
                    },
                }
            );
        });
    }

    /**
     * Загрузить снимки и привязать к расходу. true — привязаны.
     */
    async linkPhotos(expenseId, files) {
        for (const file of files) {
            if (!checkFileSize(file.size, this.notification)) {
                return false;
            }
        }
        const { ids, errors } = await uploadAttachments(this.http, files);
        if (errors.length) {
            this.notify(errors.join(" "), "danger", { title: "Фото не загрузилось" });
        }
        if (!ids.length) {
            this.notify(NO_PHOTO_WARNING, "warning", { title: "Без фото чека" });
            return false;
        }
        const linked = await this.orm.call("hr.expense", "alphapi_receipt_link_photo", [
            [expenseId],
            ids,
        ]);
        this.notify(linked.message, "success");
        return true;
    }

    /**
     * Фото чека к расходу: диалог → камера → загрузка → привязка на сервере.
     * true — фото привязано.
     *
     * @param {Function} [onLateLinked] снимок пришёл уже после «отмены» (старый
     *     браузер без события cancel) и всё-таки привязан — например, перечитать форму
     */
    async photoStep(expenseId, result, onLateLinked) {
        // QR прочитан с фото — это фото и прикрепляем, без второго вопроса.
        if (this.scannedFiles && this.scannedFiles.length) {
            const scanned = this.scannedFiles;
            this.scannedFiles = null;
            return this.linkPhotos(expenseId, scanned);
        }
        const onLateFiles = async (files) => {
            let linked = false;
            try {
                linked = await this.linkPhotos(expenseId, files);
            } catch (error) {
                this.alert("Фото не прикреплено", errorMessage(error));
                return;
            }
            // Сбой перечитывания формы — не «фото не прикреплено»: оно уже привязано.
            if (linked && onLateLinked) {
                try {
                    await onLateLinked();
                } catch (error) {
                    console.debug("alphapi_expense_receipt: форма не перечитана после позднего фото", error);
                }
            }
        };
        const files = await this.askPhoto(result, onLateFiles);
        if (!files || !files.length) {
            this.notify(NO_PHOTO_WARNING, "warning", { title: "Без фото чека" });
            return false;
        }
        return this.linkPhotos(expenseId, files);
    }

    /**
     * Поток из «Моих расходов»: скан → поиск расхода под чек → выбор или новый
     * черновик → фото → карточка расхода.
     *
     * @param {Function} [reload] перезагрузить список/канбан
     */
    async listFlow(reload) {
        const qr = await this.scan();
        if (!qr) {
            return;
        }
        await this.receiptToExpense(qr, reload);
    }

    /**
     * Файл чека, загруженный штатной кнопкой «Загрузить» / «Сканировать» в «Моих
     * расходах» или перетащенный в список: QR прочитан — тот же поток, что после скана,
     * а сам файл ложится в расход вместо вопроса о фото.
     */
    async uploadFlow(qr, files, reload) {
        this.scannedFiles = files;
        await this.receiptToExpense(qr, reload);
    }

    /**
     * QR прочитан → поиск расхода под чек → выбор или новый черновик → фото →
     * карточка расхода.
     */
    async receiptToExpense(qr, reload) {
        const found = await this.orm.call("hr.expense", "alphapi_receipt_find", [qr]);
        if (found.status === "duplicate") {
            this.showProblem(found);
            return;
        }
        const receipt = found.receipt;
        const candidates = found.candidates || [];
        let result = null;
        if (candidates.length) {
            const single = candidates.length === 1;
            // Расход, в который записать нельзя (уже отправлен), показываем, но
            // неактивным: иначе сотрудник заведёт на ту же покупку второй расход.
            const choices = candidates.map((candidate) => ({
                value: candidate.id,
                label: single && candidate.writable ? `Прикрепить к «${candidate.label}»` : candidate.label,
                hint: candidate.hint,
                primary: single && candidate.writable,
                disabled: !candidate.writable,
            }));
            choices.push({
                value: "new",
                label: "Это другая покупка — завести новый расход",
                hint: "",
                primary: false,
                disabled: false,
            });
            const choice = await this.choose({
                title: single ? "Прикрепить чек к этому расходу?" : "К какому расходу прикрепить чек?",
                body: single
                    ? `Чек ${receipt.label}. Найден расход без чека с той же суммой и близкой датой.`
                    : `Чек ${receipt.label}. Нашлось несколько расходов без чека с той же суммой ` +
                      "и близкой датой — выберите нужный.",
                choices,
            });
            if (choice === null) {
                return;
            }
            if (choice !== "new") {
                result = await this.apply(choice, qr);
                if (!result) {
                    return;
                }
            }
        }
        if (!result) {
            const mode = await this.choose({
                title: "Чем платили?",
                body:
                    `Чек ${receipt.label}. Расхода без чека с этой суммой и датой (±3 дня) нет — ` +
                    "заведём новый черновик.",
                choices: [
                    {
                        value: "own_account",
                        label: "Личной картой или наличными",
                        hint: "Свои деньги — компания возместит",
                        primary: true,
                        disabled: false,
                    },
                    {
                        value: "company_account",
                        label: "Картой компании",
                        hint: "Корпоративная карта — возмещать не нужно",
                        primary: false,
                        disabled: false,
                    },
                ],
            });
            if (!mode) {
                return;
            }
            result = await this.orm.call("hr.expense", "alphapi_receipt_create", [qr, mode]);
        }
        if (reload) {
            await reload();
        }
        await this.photoStep(result.expense_id, result);
        this.notify(result.message, "success");
        if (result.can_open) {
            await this.openExpense(result.expense_id);
        } else if (reload) {
            await reload();
        }
    }
}
