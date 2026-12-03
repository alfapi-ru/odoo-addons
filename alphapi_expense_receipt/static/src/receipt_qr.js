/** @odoo-module */
// Copyright 2026 Альфа π (Sergey Pozdnyak)
// License: LGPL-3
//
// Чтение QR кассового чека: кадр камеры, картинка, PDF (pdf.js — последняя,
// предпоследняя и первая страницы в canvas). Распознаватель — zxing-cpp в сборке для
// браузера (static/lib/zxing-wasm, пакет zxing-wasm 3.1.4, MIT): JS-версия ZXing из
// Odoo на реальных термочеках почти не читает (29.09.2026: 2 из 7 кадров и 0 из 1 фото
// пилота против 7/7 и 5/5 у zxing-cpp). Запасные — встроенный BarcodeDetector и ZXing
// из Odoo. Библиотеки грузятся при первой попытке. Любой сбой — null.

import { loadJS } from "@web/core/assets";

const ZXING_WASM_JS = "/alphapi_expense_receipt/static/lib/zxing-wasm/reader.iife.js";
const ZXING_WASM_BIN = "/alphapi_expense_receipt/static/lib/zxing-wasm/zxing_reader.wasm";
const WASM_OPTIONS = { formats: ["QRCode"], tryHarder: true, maxNumberOfSymbols: 4 };
const ZXING_URL = "/web/static/lib/zxing-library/zxing-library.js";
const PDFJS_URL = "/web/static/lib/pdfjs/build/pdf.js";
const PDFJS_WORKER_URL = "/web/static/lib/pdfjs/build/pdf.worker.js";
// Длинная сторона картинки при распознавании: сначала крупно (мелкий QR на фото всего
// чека), затем мельче — бинаризатору ZXing иногда так легче. Холст не больше 2000 px,
// не больше двух проходов.
const IMAGE_SIDES = [2000, 1200];
// У электронных чеков QR — на последней странице (проверено на 4 PDF с прода: стр. 11
// из 11, 3/3, 7/7, 1/1). Смотрим последнюю, предпоследнюю и первую — не больше трёх.
const PDF_MAX_PAGES = 3;
const PDF_SCALE = 2;
// Потолок холста страницы: длинный «ленточный» чек при масштабе 2 иначе даёт холст
// в десятки мегапикселей, а Safari на iOS такой не рисует.
const PDF_MAX_SIDE = 4096;
const PHOTO_MAX_SIDE = 4096;
const IMAGE_NAME = /\.(jpe?g|jfif|pjpe?g|pjp|png|webp|gif|bmp|heic|heif|avif)$/i;

/**
 * Похоже ли содержимое QR на чек: есть t, s, fn и fp. Точную проверку делает сервер;
 * здесь — чтобы не слать на сервер QR оплаты по реквизитам со счёта и прочее.
 */
export function looksLikeReceiptQr(text) {
    if (!text || typeof text !== "string") {
        return false;
    }
    const has = (key) => new RegExp(`(^|[?&;\\s])${key}=`, "i").test(text);
    return has("t") && has("s") && has("fn") && has("fp");
}

/**
 * Текст ошибки RPC/JS для уведомления.
 */
export function errorMessage(error) {
    if (!error) {
        return "";
    }
    const data = error.data || (error.error && error.error.data);
    if (data && data.message) {
        return data.message;
    }
    if (error.message) {
        return error.message;
    }
    if (error.error && error.error.message) {
        return error.error.message;
    }
    return String(error);
}

function pickReceipt(texts) {
    return texts.find((text) => looksLikeReceiptQr(text)) || null;
}

let wasmReady = null;

// По умолчанию библиотека тянет .wasm с jsdelivr — подменяем на свой статический файл.
function getZxingWasm() {
    if (!wasmReady) {
        wasmReady = (async () => {
            await loadJS(ZXING_WASM_JS);
            const lib = window.ZXingWASM;
            if (!lib) {
                throw new Error("zxing-wasm не загрузился");
            }
            await lib.prepareZXingModule({
                overrides: {
                    locateFile: (path, prefix) => (path.endsWith(".wasm") ? ZXING_WASM_BIN : prefix + path),
                },
                fireImmediately: true,
            });
            return lib;
        })();
        // Сбой загрузки не запоминаем: следующая попытка загрузит заново.
        wasmReady.catch(() => {
            wasmReady = null;
        });
    }
    return wasmReady;
}

async function detectWasm(canvas) {
    try {
        const lib = await getZxingWasm();
        const ctx = canvas.getContext("2d", { willReadFrequently: true });
        const results = await lib.readBarcodes(ctx.getImageData(0, 0, canvas.width, canvas.height), WASM_OPTIONS);
        return results.map((result) => result.text).filter(Boolean);
    } catch (error) {
        console.debug("alphapi_expense_receipt: zxing-wasm не справился", error);
        return [];
    }
}

const WASM_SEEN_OPTIONS = { formats: ["QRCode"], tryHarder: true, returnErrors: true, maxNumberOfSymbols: 4 };
// Спасение «вижу QR, но не читается» (изогнутая бумага, лёгкая нерезкость): вырезать
// код по найденной позиции, увеличить, поднять контраст, другие бинаризаторы. На
// снимках пилота 29.09 спасло 1 из 3 таких случаев.
const RESCUE_SCALES = [2, 3];
const RESCUE_BINARIZERS = ["LocalAverage", "GlobalHistogram"];
const RESCUE_MAX_SIDE = 1600;

function boxOf(position) {
    const points = [position.topLeft, position.topRight, position.bottomLeft, position.bottomRight];
    const xs = points.map((point) => point.x);
    const ys = points.map((point) => point.y);
    const x = Math.min(...xs);
    const y = Math.min(...ys);
    return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
}

async function rescueBox(lib, source, width, height, box) {
    const margin = Math.max(box.w, box.h) * 0.25;
    const sx = Math.max(0, box.x - margin);
    const sy = Math.max(0, box.y - margin);
    const sw = Math.min(width - sx, box.w + 2 * margin);
    const sh = Math.min(height - sy, box.h + 2 * margin);
    if (sw < 8 || sh < 8) {
        return null;
    }
    for (const scale of RESCUE_SCALES) {
        const ratio = Math.min(scale, RESCUE_MAX_SIDE / Math.max(sw, sh));
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(sw * ratio));
        canvas.height = Math.max(1, Math.round(sh * ratio));
        const ctx = canvas.getContext("2d", { willReadFrequently: true });
        ctx.imageSmoothingQuality = "high";
        ctx.filter = "grayscale(1) contrast(1.6)"; // где filter не поддержан — без него
        ctx.drawImage(source, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
        const data = ctx.getImageData(0, 0, canvas.width, canvas.height);
        for (const binarizer of RESCUE_BINARIZERS) {
            const results = await lib.readBarcodes(data, {
                formats: ["QRCode"],
                tryHarder: true,
                binarizer,
                maxNumberOfSymbols: 1,
            });
            const text = pickReceipt(results.map((result) => result.text).filter(Boolean));
            if (text) {
                return text;
            }
        }
    }
    return null;
}

/**
 * Кадр камеры или картинка на canvas → { text, seen }: text — QR чека или null;
 * seen — рамки QR, которые видны, но не прочитались (для подсказки в окне
 * сканера), в координатах canvas. Без zxing-cpp — встроенный детектор браузера.
 *
 * @param {{rescue?: boolean}} [options] rescue: пробовать спасти увиденный QR
 */
export async function readReceiptFrame(canvas, { rescue = true } = {}) {
    let lib;
    try {
        lib = await getZxingWasm();
    } catch (error) {
        return { text: pickReceipt(await detectNative(canvas)), seen: [] };
    }
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    const results = await lib.readBarcodes(ctx.getImageData(0, 0, canvas.width, canvas.height), WASM_SEEN_OPTIONS);
    const text = pickReceipt(results.filter((result) => result.isValid).map((result) => result.text));
    if (text) {
        return { text, seen: [] };
    }
    const seen = results.filter((result) => !result.isValid && result.position).map((result) => boxOf(result.position));
    if (rescue) {
        for (const box of seen.slice(0, 2)) {
            const rescued = await rescueBox(lib, canvas, canvas.width, canvas.height, box);
            if (rescued) {
                return { text: rescued, seen: [] };
            }
        }
    }
    return { text: null, seen };
}

async function detectNative(canvas) {
    if (!("BarcodeDetector" in window)) {
        return [];
    }
    try {
        const formats = await window.BarcodeDetector.getSupportedFormats();
        if (!formats.includes("qr_code")) {
            return [];
        }
        const detector = new window.BarcodeDetector({ formats: ["qr_code"] });
        const codes = await detector.detect(canvas);
        return codes.map((code) => code.rawValue).filter(Boolean);
    } catch (error) {
        console.debug("alphapi_expense_receipt: BarcodeDetector не справился", error);
        return [];
    }
}

let zxingReader = null;

async function detectZXing(canvas) {
    if (!zxingReader) {
        await loadJS(ZXING_URL);
        const ZXing = window.ZXing;
        if (!ZXing) {
            return [];
        }
        // Как ZXingBarcodeDetector из web/webclient/barcode: MultiFormatReader с
        // подсказками, только QR, TRY_HARDER (повороты).
        const hints = new Map([
            [ZXing.DecodeHintType.POSSIBLE_FORMATS, [ZXing.BarcodeFormat.QR_CODE]],
            [ZXing.DecodeHintType.TRY_HARDER, true],
        ]);
        zxingReader = new ZXing.MultiFormatReader();
        zxingReader.setHints(hints);
    }
    const ZXing = window.ZXing;
    try {
        const source = new ZXing.HTMLCanvasElementLuminanceSource(canvas);
        const bitmap = new ZXing.BinaryBitmap(new ZXing.HybridBinarizer(source));
        const text = zxingReader.decode(bitmap).getText();
        return text ? [text] : [];
    } catch (error) {
        // NotFoundException — обычное «кода нет».
        return [];
    }
}

/**
 * Прочитать QR чека с canvas: zxing-cpp, затем встроенный детектор браузера, затем
 * (кроме кадров камеры — медленно) ZXing из Odoo.
 *
 * @param {{legacy?: boolean}} [options] legacy: false — без ZXing из Odoo
 */
export async function decodeCanvas(canvas, { legacy = true } = {}) {
    const wasm = pickReceipt(await detectWasm(canvas));
    if (wasm) {
        return wasm;
    }
    const native = pickReceipt(await detectNative(canvas));
    if (native || !legacy) {
        return native;
    }
    return pickReceipt(await detectZXing(canvas));
}

function drawScaled(source, width, height, maxSide) {
    const ratio = Math.min(1, maxSide / Math.max(width, height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(width * ratio));
    canvas.height = Math.max(1, Math.round(height * ratio));
    const ctx = canvas.getContext("2d");
    // Белая подложка: у PNG с прозрачностью фон иначе чёрный, и QR не читается.
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
    return canvas;
}

async function withImage(file, callback) {
    if (window.createImageBitmap) {
        let bitmap = null;
        try {
            bitmap = await window.createImageBitmap(file);
        } catch (error) {
            bitmap = null;
        }
        if (bitmap) {
            try {
                return await callback(bitmap, bitmap.width, bitmap.height);
            } finally {
                if (bitmap.close) {
                    bitmap.close();
                }
            }
        }
    }
    const url = URL.createObjectURL(file);
    try {
        const image = new Image();
        await new Promise((resolve, reject) => {
            image.onload = resolve;
            image.onerror = reject;
            image.src = url;
        });
        return await callback(image, image.naturalWidth, image.naturalHeight);
    } finally {
        URL.revokeObjectURL(url);
    }
}

async function readQrFromImage(file) {
    return withImage(file, async (source, width, height) => {
        if (!width || !height) {
            return null;
        }
        // Сначала в полном разрешении (мелкий QR на фото всего чека) со спасением
        // увиденного, но не прочитанного кода; потом прежние проходы.
        try {
            const full = await readReceiptFrame(drawScaled(source, width, height, PHOTO_MAX_SIDE));
            if (full.text) {
                return full.text;
            }
        } catch (error) {
            console.debug("alphapi_expense_receipt: полноразмерный проход не удался", error);
        }
        for (const side of IMAGE_SIDES) {
            if (side > Math.max(width, height) && side !== IMAGE_SIDES[0]) {
                continue; // мельче оригинала уже пробовали
            }
            const text = await decodeCanvas(drawScaled(source, width, height, side));
            if (text) {
                return text;
            }
        }
        return null;
    });
}

async function getPdfjs() {
    if (!window.pdfjsLib) {
        await loadJS(PDFJS_URL);
    }
    const lib = window.pdfjsLib || window["pdfjs-dist/build/pdf"];
    if (lib && lib.GlobalWorkerOptions && !lib.GlobalWorkerOptions.workerSrc) {
        lib.GlobalWorkerOptions.workerSrc = PDFJS_WORKER_URL;
    }
    return lib || null;
}

/**
 * Номера страниц PDF в порядке просмотра: последняя, предпоследняя, первая — без
 * повторов, не больше трёх.
 */
export function pdfPageOrder(count) {
    const order = [];
    for (const number of [count, count - 1, 1]) {
        if (number >= 1 && number <= count && !order.includes(number)) {
            order.push(number);
        }
    }
    return order.slice(0, PDF_MAX_PAGES);
}

async function readQrFromPdf(file) {
    const pdfjsLib = await getPdfjs();
    if (!pdfjsLib) {
        return null;
    }
    const data = new Uint8Array(await file.arrayBuffer());
    const pdf = await pdfjsLib.getDocument({ data }).promise;
    try {
        for (const number of pdfPageOrder(pdf.numPages)) {
            const page = await pdf.getPage(number);
            const base = page.getViewport({ scale: 1 });
            const scale = Math.min(PDF_SCALE, PDF_MAX_SIDE / Math.max(base.width, base.height, 1));
            const viewport = page.getViewport({ scale });
            const canvas = document.createElement("canvas");
            canvas.width = Math.ceil(viewport.width);
            canvas.height = Math.ceil(viewport.height);
            await page.render({ canvasContext: canvas.getContext("2d"), viewport }).promise;
            const text = await decodeCanvas(canvas);
            if (text) {
                return text;
            }
        }
    } finally {
        pdf.destroy();
    }
    return null;
}

/**
 * QR чека из файла (картинка или PDF) или null.
 */
export async function readQrFromFile(file) {
    const type = (file && file.type) || "";
    const name = (file && file.name) || "";
    try {
        if (type === "application/pdf" || /\.pdf$/i.test(name)) {
            return await readQrFromPdf(file);
        }
        // Тип бывает пустым (.jfif, сохранённое из мессенджера) — пробуем как картинку.
        if (type.startsWith("image/") || IMAGE_NAME.test(name) || !type) {
            return await readQrFromImage(file);
        }
    } catch (error) {
        console.debug("alphapi_expense_receipt: QR из файла не прочитан", error);
    }
    return null;
}
