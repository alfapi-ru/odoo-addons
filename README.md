# Odoo modules by Alfa Pi

Modules we built for our own work and for our clients, open to everyone who works
with Odoo. Each module lives in its own folder and is described in its README.

The branch name is the Odoo version:
[`16.0`](https://github.com/alfapi-ru/odoo-addons/tree/16.0) is for Odoo 16,
[`18.0`](https://github.com/alfapi-ru/odoo-addons/tree/18.0) is for Odoo 18.
A module lives in the branch of the version it runs on in production, so the
branches hold different modules. This is the `16.0` branch.

| Module | Name | What it does |
|---|---|---|
| [`alphapi_dadata`](alphapi_dadata/) | DaData Company Lookup | Developer helper for the DaData API: Russian company lookup by tax ID (INN) and suggestions by name |
| [`alphapi_edi_diadoc`](alphapi_edi_diadoc/) | Kontur.Diadoc EDI: UPD 5.03 Export and Import | Russian universal transfer document (UPD) in FNS XML format 5.03: export from customer invoices, import into draft vendor bills, offline XSD validation |
| [`alphapi_expense_receipt`](alphapi_expense_receipt/) | Expense Receipt QR Scan | Scan the QR code of a Russian cash register receipt with a phone: the receipt details and a photo go to the right expense, a repeated scan of the same receipt is rejected |
| [`alphapi_mail_delivery`](alphapi_mail_delivery/) | Mail Delivery Retry | Retries an email after a temporary SMTP refusal, limits the batch per mail queue run, runs the mail queue every minute |
| [`alphapi_purchase_account`](alphapi_purchase_account/) | Expense Account on Purchase Order Lines | Shows the expense account on the purchase order line, lets the buyer change it and carries it over to the vendor bill |

## License and support

LGPL-3 (see `LICENSE`), provided as is. Questions and bug reports are welcome in Issues.

Website: [alfapi.ru](https://alfapi.ru) · email: tech@alfapi.ru
