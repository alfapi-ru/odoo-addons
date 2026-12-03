# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak)
# License: LGPL-3
{
    "name": "Expense Receipt QR Scan",
    "summary": "Scan the QR code of a Russian cash register receipt with a phone: the "
               "receipt details and a photo go to the right expense, a repeated scan "
               "of the same receipt is rejected",
    "description": """
Expense Receipt QR Scan
=======================

Every Russian cash register receipt carries a QR code with the purchase date and
time, the total, the fiscal drive number (FN), the fiscal document number (FD), the
fiscal sign (FP) and the operation type. An employee scans this code with a phone:
the receipt details and a photo of the receipt go to the right expense
(``hr.expense``), an existing one or a new draft. A repeated scan of the same
receipt is rejected with a message that names the expense already holding it.

The module sends nothing to external services. Receipt data comes from the QR code
only: the receipt is not verified with the tax service (FNS) or a fiscal data
operator (OFD), so the seller, the seller's tax ID and the receipt lines are not
available. The user interface is in Russian.

What it adds
------------

- Receipt fields on the expense: raw QR string, FN, FD, FP, register time (local
  time of the place of purchase, not converted to UTC), receipt total and operation
  type. One receipt belongs to one expense: a unique constraint on (FN, FD, FP) and
  a check before writing.
- Button «Сканировать чек» on the expense form: camera, QR code, receipt details
  written to the expense, then a photo of the receipt that becomes the main
  attachment. A draft with a zero amount takes its amount and date from the
  receipt; a different amount or date asks for confirmation.
- Button «Сканировать чек» in «Мои расходы» (list and kanban): the scan looks for an
  expense without a receipt that has the same amount and a date within three days.
  One match asks for confirmation, several offer a choice, none creates a new draft
  after the question «Чем платили?».
- «Прикрепить квитанцию» on the expense form and the standard «Загрузить» /
  «Сканировать» button in «Мои расходы»: the QR code is read from the uploaded image
  or PDF, and the receipt details are written without a separate scan.
- Search filter «Без чека» (expenses with no attachments) and the button
  «Открепить чек».

Access
------

Only internal users (``base.group_user``) can call the methods. Notes in the expense
chatter are written with ``_message_log``, so the user needs no email address.

Company card drafts
-------------------

The search for a matching expense also covers company-paid drafts of any employee
whose reference has the form ``bsl<number>``. This is the mark left by a separate
bank statement addon that creates an expense draft for each card purchase. There is
no dependency on that addon, and this module never changes the reference.

Third-party code
----------------

The QR decoder is zxing-wasm 3.1.4, a WebAssembly build of zxing-cpp, shipped in
``static/lib/zxing-wasm`` with its MIT license file. It is loaded on the first scan
from the module's own static files.
""",
    "version": "16.0.1.3.0",
    "author": "Альфа π (Sergey Pozdnyak)",
    "website": "https://alfapi.ru",
    "maintainer": "tech@alfapi.ru",
    "license": "LGPL-3",
    "category": "Human Resources/Expenses",
    "depends": [
        # Модель hr.expense, форма и поиск расходов, JS-контроллеры «Моих расходов»
        # (ExpenseListController / ExpenseKanbanController) и шаблоны их кнопок
        # hr_expense.ListButtons / hr_expense.KanbanButtons — всё это расширяем.
        "hr_expense",
        # Виджет attach_document, диалоги, загрузка вложений /web/binary/upload_attachment;
        # pdf.js и запасной ZXing лежат в web/static/lib.
        "web",
    ],
    "data": [
        "views/hr_expense_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "alphapi_expense_receipt/static/src/receipt_qr.js",
            "alphapi_expense_receipt/static/src/receipt_choice_dialog.js",
            "alphapi_expense_receipt/static/src/receipt_choice_dialog.xml",
            "alphapi_expense_receipt/static/src/receipt_scanner_dialog.js",
            "alphapi_expense_receipt/static/src/receipt_scanner_dialog.xml",
            "alphapi_expense_receipt/static/src/receipt_scanner_dialog.scss",
            "alphapi_expense_receipt/static/src/receipt_flow.js",
            "alphapi_expense_receipt/static/src/receipt_scan_widget.js",
            "alphapi_expense_receipt/static/src/receipt_scan_widget.xml",
            "alphapi_expense_receipt/static/src/expense_views_patch.js",
            "alphapi_expense_receipt/static/src/expense_buttons.xml",
            "alphapi_expense_receipt/static/src/attach_document_patch.js",
        ],
    },
    "installable": True,
    "application": False,
    "auto_install": False,
}
