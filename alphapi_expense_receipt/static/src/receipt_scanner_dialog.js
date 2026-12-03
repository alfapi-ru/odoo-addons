/** @odoo-module */
// Copyright 2026 Альфа π (Sergey Pozdnyak)
// License: LGPL-3
//
// Своё окно сканера QR чека вместо штатного web/webclient/barcode. Штатное берёт
// камеру в разрешении по умолчанию, ищет все форматы и без встроенного BarcodeDetector
// распознаёт JS-версией ZXing — на реальных термочеках она почти не читает.
//
// Здесь: камера до 1920×1080 с непрерывной фокусировкой; кадр ~8 раз в секунду в
// zxing-cpp (receipt_qr.readReceiptFrame). Чтобы было видно, что поиск идёт: рамка-
// прицел с бегущей линией, обводка найденного QR (жёлтая — вижу, но не читается;
// зелёная — прочитан) и подсказка («поднесите ближе», «держите ровно»). QR на чеках
// мелкий, а ближе ~10 см телефон не фокусируется — поэтому зум 2×/3× (где камера
// умеет), фонарик и фокус касанием экрана.
//
// «Сфотографировать чек» доступна сразу: снимок камеры телефона резче видео, QR
// читается уже с фото, и это же фото ложится в расход. Камеру для снимка открывает
// onPhotoClick из потока — синхронно, внутри нажатия.

import { Dialog } from "@web/core/dialog/dialog";

import { Component, onMounted, onWillUnmount, useRef, useState } from "@odoo/owl";

import { readReceiptFrame } from "./receipt_qr";

const FRAME_MAX_SIDE = 1920;
const SCAN_INTERVAL_MS = 120;
// QR уже в рамке кадра меньше этой доли ширины — просим поднести ближе / увеличить.
const SMALL_QR_SHARE = 0.18;
const SEEN_FORGET_MS = 800;
const FOCUS_RESET_MS = 2000;

const HINTS = {
    search: "Ищу QR-код… Поместите его в рамку, 10–20 см от камеры.",
    small: "QR далеко — поднесите ближе или увеличьте (2×).",
    blurry: "QR вижу, но он нечёткий — держите ровно, без бликов; коснитесь экрана для фокуса.",
    found: "Прочитано!",
};

function cameraErrorText(error) {
    const name = error && error.name;
    if (name === "NotAllowedError" || name === "SecurityError") {
        return "Браузер не дал доступ к камере. Разрешите сайту камеру (значок замка слева от адреса) и попробуйте снова.";
    }
    if (name === "NotFoundError" || name === "OverconstrainedError") {
        return "Камера не найдена.";
    }
    if (name === "NotReadableError") {
        return "Камера занята другим приложением — закройте его и попробуйте снова.";
    }
    return `Камера не запустилась: ${(error && error.message) || error}`;
}

export class ReceiptScannerDialog extends Component {
    setup() {
        this.videoRef = useRef("video");
        this.overlayRef = useRef("overlay");
        this.state = useState({
            status: "starting",
            error: "",
            hint: HINTS.search,
            hintKind: "search",
            zoomLevels: [],
            zoom: 1,
            torchAvailable: false,
            torch: false,
        });
        this.canvas = document.createElement("canvas");
        this.stream = null;
        this.track = null;
        this.timer = null;
        this.busy = false;
        this.done = false;
        this.lastSeenAt = 0;
        this.focusTimer = null;
        onMounted(() => this.start());
        onWillUnmount(() => this.stop());
    }

    async start() {
        const media = navigator.mediaDevices;
        if (!media || !media.getUserMedia) {
            this.state.status = "error";
            this.state.error =
                "Этот браузер не даёт доступа к камере. Откройте сайт по адресу https:// в Chrome или Safari.";
            return;
        }
        try {
            this.stream = await media.getUserMedia({
                audio: false,
                video: {
                    facingMode: { ideal: "environment" },
                    width: { ideal: 1920 },
                    height: { ideal: 1080 },
                },
            });
        } catch (error) {
            this.state.status = "error";
            this.state.error = cameraErrorText(error);
            return;
        }
        if (this.done) {
            this.stopTracks();
            return;
        }
        [this.track] = this.stream.getVideoTracks();
        this.readCapabilities();
        await this.applyAdvanced({ focusMode: "continuous" }, (caps) => caps.focusMode && caps.focusMode.includes("continuous"));
        const video = this.videoRef.el;
        if (!video) {
            this.stopTracks();
            return;
        }
        video.srcObject = this.stream;
        try {
            await video.play();
        } catch (error) {
            console.debug("alphapi_expense_receipt: video.play", error);
        }
        this.state.status = "scanning";
        this.timer = setInterval(() => this.tick(), SCAN_INTERVAL_MS);
    }

    capabilities() {
        try {
            return (this.track && this.track.getCapabilities && this.track.getCapabilities()) || {};
        } catch (error) {
            return {};
        }
    }

    readCapabilities() {
        const caps = this.capabilities();
        if (caps.zoom && caps.zoom.max > 1) {
            const levels = [1, 2, 3].filter((level) => level >= caps.zoom.min && level <= caps.zoom.max);
            if (levels.length > 1) {
                this.state.zoomLevels = levels;
                try {
                    this.state.zoom = (this.track.getSettings && this.track.getSettings().zoom) || 1;
                } catch (error) {
                    this.state.zoom = 1;
                }
            }
        }
        this.state.torchAvailable = Boolean(caps.torch);
    }

    async applyAdvanced(constraint, supported = () => true) {
        if (!this.track || !supported(this.capabilities())) {
            return false;
        }
        try {
            await this.track.applyConstraints({ advanced: [constraint] });
            return true;
        } catch (error) {
            console.debug("alphapi_expense_receipt: камера не приняла настройку", constraint, error);
            return false;
        }
    }

    async setZoom(level) {
        if (await this.applyAdvanced({ zoom: level })) {
            this.state.zoom = level;
        }
    }

    async toggleTorch() {
        const next = !this.state.torch;
        if (await this.applyAdvanced({ torch: next })) {
            this.state.torch = next;
        }
    }

    /**
     * Касание кадра — сфокусироваться в этой точке (где камера умеет), через 2 с
     * вернуть непрерывную фокусировку.
     */
    async onVideoTap(ev) {
        const video = this.videoRef.el;
        if (!video || !this.track) {
            return;
        }
        const rect = video.getBoundingClientRect();
        const point = {
            x: Math.min(1, Math.max(0, (ev.clientX - rect.left) / rect.width)),
            y: Math.min(1, Math.max(0, (ev.clientY - rect.top) / rect.height)),
        };
        const caps = this.capabilities();
        const mode = caps.focusMode && caps.focusMode.includes("single-shot") ? "single-shot" : null;
        const constraint = mode ? { focusMode: mode, pointsOfInterest: [point] } : { pointsOfInterest: [point] };
        await this.applyAdvanced(constraint);
        clearTimeout(this.focusTimer);
        this.focusTimer = setTimeout(() => {
            this.applyAdvanced({ focusMode: "continuous" }, (c) => c.focusMode && c.focusMode.includes("continuous"));
        }, FOCUS_RESET_MS);
    }

    setHint(kind) {
        if (this.state.hintKind !== kind) {
            this.state.hintKind = kind;
            this.state.hint = HINTS[kind];
        }
    }

    /**
     * Обводка увиденных QR поверх видео (object-fit: contain — с учётом полей).
     */
    drawSeen(boxes, color) {
        const overlay = this.overlayRef.el;
        const video = this.videoRef.el;
        if (!overlay || !video) {
            return;
        }
        const width = video.clientWidth;
        const height = video.clientHeight;
        if (overlay.width !== width || overlay.height !== height) {
            overlay.width = width;
            overlay.height = height;
        }
        const ctx = overlay.getContext("2d");
        ctx.clearRect(0, 0, width, height);
        if (!boxes.length || !this.canvas.width) {
            return;
        }
        const scale = Math.min(width / this.canvas.width, height / this.canvas.height);
        const offsetX = (width - this.canvas.width * scale) / 2;
        const offsetY = (height - this.canvas.height * scale) / 2;
        ctx.lineWidth = 4;
        ctx.strokeStyle = color;
        for (const box of boxes) {
            ctx.strokeRect(offsetX + box.x * scale - 6, offsetY + box.y * scale - 6, box.w * scale + 12, box.h * scale + 12);
        }
    }

    async tick() {
        if (this.busy || this.done) {
            return;
        }
        const video = this.videoRef.el;
        if (!video || video.readyState < 2 || !video.videoWidth) {
            return;
        }
        this.busy = true;
        try {
            const ratio = Math.min(1, FRAME_MAX_SIDE / Math.max(video.videoWidth, video.videoHeight));
            const canvas = this.canvas;
            canvas.width = Math.round(video.videoWidth * ratio);
            canvas.height = Math.round(video.videoHeight * ratio);
            canvas.getContext("2d", { willReadFrequently: true }).drawImage(video, 0, 0, canvas.width, canvas.height);
            const { text, seen } = await readReceiptFrame(canvas);
            if (this.done) {
                return;
            }
            if (text) {
                this.setHint("found");
                this.drawSeen([{ x: canvas.width * 0.2, y: canvas.height * 0.2, w: canvas.width * 0.6, h: canvas.height * 0.6 }], "#28a745");
                if ("vibrate" in navigator) {
                    navigator.vibrate(100);
                }
                this.finish({ text });
                return;
            }
            const now = Date.now();
            if (seen.length) {
                this.lastSeenAt = now;
                this.drawSeen(seen, "#ffc107");
                const widest = Math.max(...seen.map((box) => box.w));
                this.setHint(widest < canvas.width * SMALL_QR_SHARE ? "small" : "blurry");
            } else if (now - this.lastSeenAt > SEEN_FORGET_MS) {
                this.drawSeen([], "");
                this.setHint("search");
            }
        } catch (error) {
            console.debug("alphapi_expense_receipt: кадр не разобран", error);
        } finally {
            this.busy = false;
        }
    }

    onPhoto() {
        // Синхронно, внутри нажатия: иначе телефон не откроет камеру.
        const photo = this.props.onPhotoClick();
        this.finish({ photo });
    }

    finish(result) {
        if (this.done) {
            return;
        }
        this.done = true;
        this.stop();
        this.props.onResult(result);
        this.props.close();
    }

    stop() {
        clearInterval(this.timer);
        clearTimeout(this.focusTimer);
        this.timer = null;
        this.stopTracks();
    }

    stopTracks() {
        if (this.stream) {
            this.stream.getTracks().forEach((track) => track.stop());
            this.stream = null;
            this.track = null;
        }
    }
}

ReceiptScannerDialog.template = "alphapi_expense_receipt.ReceiptScannerDialog";
ReceiptScannerDialog.components = { Dialog };
ReceiptScannerDialog.props = {
    close: Function,
    // { text } — QR прочитан; { photo: Promise<File[]> } — выбрано фото
    onResult: Function,
    // открыть камеру для снимка → Promise<File[]>; зовётся синхронно в нажатии
    onPhotoClick: Function,
};
