# Russian Print Forms: Payment Invoice and Service Acceptance Act (Odoo 18)

Adds two documents to Odoo 18 Community in the layout Russian accountants expect.
Standard Odoo reports stay in place; the new forms are added next to them.

- **Payment invoice** («Счёт на оплату»), printed from a sales order: recipient bank
  details box, tax ID (INN), order lines, amount in words, payment purpose, signature.
- **Service acceptance act** («Акт сдачи-приёмки оказанных услуг»), printed from a
  posted customer invoice: both parties with their details, basis (contract reference
  from the order plus invoice number), service lines, amount in words, signatures
  of both parties.

## Who it is for

The module was built for a contractor registered as self-employed in Russia
(professional income tax, «НПД»). In the current version:

- both documents state that VAT is not applicable, with a note about the
  professional income tax regime;
- the KPP field is printed as a dash;
- the title of the standard Odoo invoice report becomes «Акт №» (Act No.).

It is not suitable as is for VAT payers or for companies that have a KPP.
It is easy to extend: all document logic lives in `models/`, the layout in `report/`.

## What it adds

| Model | Field | Purpose |
|---|---|---|
| Bank | Correspondent account | Not present in Odoo, required on a Russian invoice |
| Company | Signature facsimile | Printed above the signature line |
| Company | Print logo | Raster logo for the header: the PDF engine does not print SVG reliably |
| Company | Print tagline | Text to the right of the logo; `\|` starts a new line; empty = no header |
| Sales order | Payment bank account | Which bank details to print |
| Sales order | Invoice date | Set when the order is created; not changed by confirmation or reposting |

## Installation

1. Put the `alphapi_print_ru` folder into your addons path.
2. Update the apps list and install the module.
   Dependencies: `sale`, `account`. The amount in words uses `num2words`,
   which Odoo already requires.

The module works with or without the Russian language installed; the documents
themselves are always printed in Russian.

## Configuration

1. On the company, fill in the tax ID (INN) and upload the signature facsimile;
   optionally add a print logo and tagline.
2. Create the company bank account; on the bank, fill in the BIC and the
   correspondent account.
3. On the sales order, check the payment bank account field.

Printing: sales order → Print → «Счёт на оплату»; posted customer invoice → Print →
«Акт сдачи-приёмки оказанных услуг». An act is not printed for a draft or cancelled
invoice: the module tells which document does not qualify.

## Tests

`tests/test_smoke.py` checks the data prepared for both documents, the header logic
and the refusal for drafts, cancelled invoices and vendor bills. The suite passes on
a clean Odoo 18 Community database.

## License and support

LGPL-3, the same license as Odoo Community. Provided as is.
Questions and bug reports are welcome in the repository Issues.

Author: Alfa Pi, [alfapi.ru](https://alfapi.ru).
