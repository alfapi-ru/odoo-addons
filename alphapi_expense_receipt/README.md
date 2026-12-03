# Expense Receipt QR Scan: Russian cash register receipts (Odoo 16)

An employee scans the QR code of a cash register receipt with a phone, and the receipt
details together with a photo of the receipt go to the right expense (`hr.expense`):
an existing one or a new draft. A repeated scan of the same receipt is rejected with a
message that says which expense already holds it.

Every receipt printed by a Russian cash register carries a QR code in a format fixed
by the Federal Tax Service (FNS). It is a short string such as
`t=20310314T1021&s=1234.50&fn=<FN>&i=<FD>&fp=<FP>&n=1` with six values: date and time of
the purchase (`t`), total (`s`), fiscal drive number (`fn`, «ФН»), fiscal document
number (`i`, «ФД»), fiscal sign (`fp`, «ФП») and operation type (`n`: 1 for a purchase,
2 and 4 for refunds, 3 for a payout to the customer). The three fiscal numbers
together identify a receipt.

The module makes no requests to external services. All receipt data comes from the QR
code only: the receipt is not verified with FNS or with a fiscal data operator (OFD),
so the seller, the seller's tax ID and the receipt lines are not available.

The user interface is in Russian.

## What it adds

**Fields on the expense** (read-only, shown on the form in the group «Чек» once a
receipt is attached):

| Field | Label | Purpose |
|---|---|---|
| `alphapi_receipt_amount` | «Сумма по чеку» | Receipt total, in the company currency |
| `alphapi_receipt_local_dt` | «Время кассы» | Date and time by the register clock: local time of the place of purchase, stored as text and not converted to UTC |
| `alphapi_receipt_op` | «Признак расчёта» | Operation type from the QR code |
| `alphapi_receipt_fn` | «ФН» | Fiscal drive number |
| `alphapi_receipt_fd` | «ФД» | Fiscal document number |
| `alphapi_receipt_fp` | «ФП» | Fiscal sign |
| `alphapi_receipt_qr` | «Строка QR чека» | The QR string as scanned; visible in developer mode |
| `alphapi_has_attachment` | «Есть вложения» | Computed and searchable: the expense has at least one attachment |

One receipt belongs to one expense. This is enforced twice: by a unique constraint on
(«ФН», «ФД», «ФП») and by a check before writing, which returns a readable message
with the name, employee and date of the expense that already holds the receipt.

**Buttons and filters**

- «Сканировать чек» in the header of the expense form, next to «Прикрепить
  квитанцию».
- «Сканировать чек» in «Мои расходы», in both the list and the kanban view: a large
  primary button on a phone, a secondary one on a desktop. It is shown for expenses
  only, not for expense reports.
- «Открепить чек» in the group «Чек»: clears the receipt fields and keeps the
  attachments.
- Search filter «Без чека»: expenses with no attachments at all.

**Scanner dialog.** The module has its own scanner window instead of the standard
Odoo barcode scanner. It opens the rear camera at up to 1920×1080 with continuous
focus and decodes a frame about eight times a second, QR codes only. A frame with a
moving line shows that the search is running; a detected code is outlined, yellow
while it is seen but not yet decoded. Hints under the picture tell the user to move
closer or to hold the receipt steady. Where the camera supports it, the dialog offers
zoom (1×, 2×, 3×), a torch and focus by tapping the picture. The button
«Сфотографировать чек» takes a still photo instead: the QR code is read from the
photo, and the same photo is attached to the expense.

**Choice dialog.** A simple dialog with large buttons, used to pick one of several
matching expenses and to answer «Чем платили?».

## Installation

1. Put the `alphapi_expense_receipt` folder into your addons path.
2. Update the apps list and install the module.
   Dependencies: `hr_expense` and `web`. No extra Python packages are needed.

The live camera scanner needs a browser that gives the page access to the camera:
open Odoo over HTTPS and allow the camera for the site. Without camera access the
dialog shows an explanation, and the receipt can still be attached as a photo or a
PDF file.

## Configuration

There are no settings. Two things have to be in place in the database:

- the user who scans has an employee record linked to the user, in the current
  company. Without it a new expense cannot be created, and the module says so;
- the receipt total is treated as an amount in the company currency. The QR code
  carries no currency.

## Usage

### From the expense form

Press «Сканировать чек». A new or changed record is saved first, then the scanner
opens.

- The receipt details are written to the expense. A draft with a zero amount takes
  its amount and date from the receipt.
- If the amount or the date of the expense differs from the receipt, the module lists
  the differences and offers «Всё равно прикрепить». The expense amount and date are
  not changed.
- If the expense already has another receipt, or the receipt is attached to another
  expense, nothing is written and a dialog explains what to do.
- Then the dialog «Фото чека» offers «Сфотографировать чек». The photo is linked to
  the expense, becomes its main attachment and is copied to the expense report if the
  expense is already in one. «Без фото» skips the step, and the expense stays in the
  filter «Без чека» until a file is attached.

### From «Мои расходы»

Press «Сканировать чек» in the list or the kanban view. After the scan the module
looks for an expense without a receipt that matches the scanned one:

- the amount in the company currency is equal to the receipt total;
- the date is within three days of the receipt date;
- the expense is not refused;
- it is either an expense of the current user's employee, with any payment mode, or a
  company card draft (see below).

One match: the module asks «Прикрепить чек к этому расходу?». Several: it offers a
choice, the closest in time first. An expense that can no longer be changed by the
user (already submitted) is shown as inactive with an explanation. No match, or the
answer «Это другая покупка — завести новый расход»: the module asks «Чем платили?»
(«Личной картой или наличными» or «Картой компании») and creates a draft named
«Чек от <date and time>» with no category. Then come the photo step and the expense
form, where the user chooses the category.

### From a file

- «Прикрепить квитанцию» on the expense form. On a phone the file picker is limited to
  images and PDF, so the phone offers its camera; on a desktop any file can be
  attached, as before. After the standard upload the module tries to read a receipt
  QR code from the uploaded files. If it finds one, the details are written and a
  notification appears. A mismatch opens a dialog with «Всё равно записать»; a
  duplicate or an error opens a dialog. If there is no QR code, nothing else happens.
- The standard «Загрузить» / «Сканировать» button in «Мои расходы». When exactly one
  file is uploaded and a receipt QR code can be read from it, the file goes through
  the same flow as a scan (find a matching expense or create a new one) and is
  attached to that expense. Otherwise the standard behaviour is kept.

In an image the QR code is searched in several passes at different sizes. In a PDF
the module looks at the last page, the one before it and the first page, in this
order.

### Receipts that are refused

Refund receipts and payout receipts (operation types 2, 3 and 4) are refused with an
explanation, and so is any QR code that is not a cash register receipt: a link, a
bank payment code, a product marking code. The receipt of a self-employed person
(the «Мой налог» service) has a different QR code and is refused too; it can be
attached by hand with «Прикрепить квитанцию».

## Access rules

- All methods are for internal users (`base.group_user`) only. A portal user is
  refused before anything is read.
- The user's own expense, or any expense the user may change under the usual
  access rules (an approver, an accountant), is written without `sudo`.
- An expense of another employee is written only when it is a company card draft
  (see below), and only after that check. Any other case is refused with an
  explanation; if the user cannot read the expense, the message does not reveal its
  name or the employee.
- A photo is linked only if the attachment was created by the current user, belongs
  to the model `hr.expense` and is not linked to any record yet.
- The duplicate check searches the whole database under `sudo`. The message shows
  the name, the employee and the date of the expense that holds the receipt.
- «Открепить чек» is available on a draft to whoever may change it, and after
  submission to the expense manager only.
- Every action leaves a note in the expense chatter: who did it, the receipt total,
  the register time and the three fiscal numbers. The notes are written with
  `_message_log`, so the user needs no email address and nobody is subscribed.

## Company card drafts

The search in «Мои расходы» also covers company-paid drafts of any employee whose
reference (the `reference` field) has the form `bsl<number>`, limited to the companies
allowed for the user. Such drafts are expected to come from a separate bank statement
addon, not included here, that creates an expense draft for each card purchase and
marks it this way; the time of the purchase is taken from the text «дата операции:
ДД/ММ/ГГГГ ЧЧ:ММ» in the expense description, if it is there. There is no dependency
on that addon. Without it the search simply covers the user's own expenses. The
module never changes the reference, and a new expense created by a scan has an empty
one.

## Limits

- The live scanner works in a browser over HTTPS with camera permission. The Odoo
  mobile app has not been tested.
- No connection to FNS or OFD: the receipt is not checked for authenticity, and the
  seller and the receipt lines are not loaded.
- Only purchase receipts are accepted, one receipt per expense.
- Zoom, torch and tap-to-focus appear only when the browser reports that the camera
  supports them.
- The photo step is started by a button and not automatically: a phone browser opens
  the camera only in response to a tap.
- Cancelling the phone camera is detected by the `cancel` event of the file input
  (Chrome 113+, Safari 16.4+, Firefox 91+). In older browsers the module waits three
  seconds after the user returns to the page. A photo that arrives later is still
  attached.
- Files attached before the module was installed are not parsed.
- The texts are in Russian and are not prepared for translation: the messages are
  plain strings in Python and JavaScript.

## Third-party components

- **zxing-wasm 3.1.4**, a WebAssembly build of the zxing-cpp barcode library, in
  `static/lib/zxing-wasm/` (`reader.iife.js`, `zxing_reader.wasm`). The wrapper is
  under the MIT license (`static/lib/zxing-wasm/LICENSE`); zxing-cpp, compiled into
  the `.wasm` file, is under the Apache License 2.0
  (`static/lib/zxing-wasm/LICENSE.zxing-cpp`). The files are taken from the published
  npm package and are not modified. The library is loaded on the first scan, and the
  module points it at the local `.wasm` file instead of the CDN the library uses by
  default.
- pdf.js and the JavaScript ZXing library that ship with Odoo (`web/static/lib`) are
  used from their standard location: pdf.js to render PDF pages, ZXing and the
  browser's own `BarcodeDetector` as fallbacks for images and PDF files.

## Tests

`tests/test_receipt.py` covers the QR parser (field order, seconds, URL form, leading
zeros, refused codes) and the server side of every flow: writing a receipt to an
expense, mismatch and forced writing, duplicates between employees and the database
constraint, the search for a matching expense, company card drafts, access for portal
users and for users without an email address, creation of a new expense, linking of
a photo, the filter «Без чека» and detaching. `tests/test_smoke.py` checks that the
module installs and a receipt is written. The tests create their own users, employees
and expenses; the suite passes on a clean Odoo 16 Community database.

The browser part (camera, decoding, dialogs) has no automated tests.

## License and support

LGPL-3, the same license as Odoo Community. Provided as is.
Questions and bug reports are welcome in the repository Issues.

Author: Alfa Pi, [alfapi.ru](https://alfapi.ru).
