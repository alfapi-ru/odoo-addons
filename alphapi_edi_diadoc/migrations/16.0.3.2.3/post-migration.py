# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
"""Заполнение реквизитов основания передачи по уже выставленным счетам.

ВНИМАНИЕ: при обновлении ОДНОГО этого модуля шаг не находит ни одного заказа и
заполняет ноль счетов — и это не ошибка кода, а устройство загрузки. Модуль
зависит только от `account`, поэтому в момент post-migration модель `sale.order`
ещё не поднята в реестре, и мягкая проверка в _edi_basis_sale_orders честно
возвращает «заказов нет». Шаг отрабатывает, только если в той же загрузке
поднимается модуль продаж (например, обновляются оба аддона сразу).

Историю на боевой базе (счета 2026) заполнили снаружи — отдельным скриптом
со снимком и записью в журнал.
Шаг оставлен для установки на чистую базу, где модуль ставится вместе со всем
графом зависимостей. Проверено 2026-07-28: 16.0.3.2.1 — прямой вызов compute
кладёт значения только в кэш (0 сохранено); 16.0.3.2.2 — add_to_compute+flush
не отработал; 16.0.3.2.3 — явный write, но заказы уже не находятся по причине
выше.

Трогаем только счета, где все три реквизита пусты, — ручные правки менеджеров
при повторных обновлениях не затираются.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

CHUNK = 500


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Move = env["account.move"]
    moves = Move.search([
        ("move_type", "in", ("out_invoice", "out_refund")),
        ("x_edi_basis_doc_name", "=", False),
        ("x_edi_basis_doc_number", "=", False),
        ("x_edi_basis_doc_date", "=", False),
    ])
    _logger.info("alphapi_edi_diadoc: основание передачи — заполняю %s счетов",
                 len(moves))
    filled = 0
    for index in range(0, len(moves), CHUNK):
        chunk = moves[index:index + CHUNK]
        values = chunk._edi_basis_values()
        for move in chunk:
            vals = values.get(move.id) or {}
            if not vals.get("x_edi_basis_doc_number"):
                continue  # заказа-источника нет — основание оставляем пустым
            move.write(vals)
            filled += 1
        env.invalidate_all()
        _logger.info("alphapi_edi_diadoc: основание передачи — обработано %s из %s",
                     min(index + CHUNK, len(moves)), len(moves))
    _logger.info("alphapi_edi_diadoc: основание передачи проставлено у %s счетов "
                 "из %s (остальные — без заказа-источника)", filled, len(moves))
