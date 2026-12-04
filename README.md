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
| [`alphapi_account_statement_import_online_tochka`](alphapi_account_statement_import_online_tochka/) | Online Bank Statements: Tochka Bank | Tochka Bank (Russia) provider for the OCA Online Bank Statements framework: pulls at fixed hours of the day and backfills what a failed run missed |
| [`alphapi_brand_payer_guard`](alphapi_brand_payer_guard/) | Brand Payer Guard | Keeps invoices, bills, sales and purchase orders off a company group card: suggests or substitutes the legal entity that pays |
| [`alphapi_contract`](alphapi_contract/) | Contract Registry | Registry of outgoing and incoming contracts: numbering by a mask, addenda, amounts and payments, links to orders, invoices, payments and events |
| [`alphapi_dadata`](alphapi_dadata/) | DaData Company Lookup | Developer helper for the DaData API: Russian company lookup by tax ID (INN) and suggestions by name |
| [`alphapi_edi_diadoc`](alphapi_edi_diadoc/) | Kontur.Diadoc EDI: UPD 5.03 Export and Import | Russian universal transfer document (UPD) in FNS XML format 5.03: export from customer invoices, import into draft vendor bills, offline XSD validation |
| [`alphapi_expense_receipt`](alphapi_expense_receipt/) | Expense Receipt QR Scan | Scan the QR code of a Russian cash register receipt with a phone: the receipt details and a photo go to the right expense, a repeated scan of the same receipt is rejected |
| [`alphapi_mail_delivery`](alphapi_mail_delivery/) | Mail Delivery Retry | Retries an email after a temporary SMTP refusal, limits the batch per mail queue run, runs the mail queue every minute |
| [`alphapi_partner_career`](alphapi_partner_career/) | Contact Career Chain | One contact card per workplace: the cards of a person who changed jobs are linked into a career chain |
| [`alphapi_phone_format`](alphapi_phone_format/) | Russian Phone Format and Area Code Directory | Formats contact phone numbers as +7 (code) number, with the real length of the Russian area code |
| [`alphapi_purchase_account`](alphapi_purchase_account/) | Expense Account on Purchase Order Lines | Shows the expense account on the purchase order line, lets the buyer change it and carries it over to the vendor bill |
| [`alphapi_purchase_bill_link`](alphapi_purchase_bill_link/) | Link Vendor Bills to Purchase Orders | Wizard on a draft vendor bill that picks the purchase order and matches the lines, so that purchase_line_id is set |
| [`alphapi_sale_order_date`](alphapi_sale_order_date/) | Sale Order Date: Kept on Re-confirmation | The order date survives a repeated confirmation and can be edited on a confirmed sales order |

## License and support

LGPL-3 (see `LICENSE`) unless a module states otherwise: a module that extends an
AGPL-3 module of the Odoo Community Association is itself under AGPL-3, and says so in
its manifest and README. Everything is provided as is. Questions and bug reports are
welcome in Issues.

Website: [alfapi.ru](https://alfapi.ru) · email: tech@alfapi.ru
