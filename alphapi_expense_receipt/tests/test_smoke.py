# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak)
# License: LGPL-3
from datetime import date

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestSmoke(TransactionCase):
    """Smoke: аддон установился, поля чека на месте, чек записывается в расход."""

    def test_receipt_written_to_expense(self):
        employee = self.env["hr.employee"].create({"name": "Сотрудник (smoke чека)"})
        expense = self.env["hr.expense"].create({
            "name": "smoke",
            "employee_id": employee.id,
            "total_amount": 0.0,
            "quantity": 1.0,
            "date": date(2031, 3, 1),
        })
        result = expense.alphapi_receipt_apply(
            "t=20310301T0900&s=10.00&fn=9999078900009999&i=1&fp=1&n=1")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(expense.alphapi_receipt_fn, "9999078900009999")
        self.assertEqual(expense.alphapi_receipt_op, "1")
