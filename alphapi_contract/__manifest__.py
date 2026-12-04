# -*- coding: utf-8 -*-
{
    "name": "Contract Registry",
    "summary": "Registry of outgoing and incoming contracts: numbering by a mask, "
               "addenda, amounts and payments, links to orders, invoices, "
               "payments and events",
    "description": """
Contract Registry
=================

A registry of contracts with customers (outgoing) and vendors (incoming) in one
model with a direction field. The user interface is in Russian. The field Brand appears only when the OCA module base_partner_company_group (or a multi-brand module) is installed.

Numbering
---------
Each direction has its own yearly counter (``ir.sequence`` with date ranges).
The displayed number is built by the mask of the contract type; the default
mask ``{n}-{code}-{mm}-{yyyy}`` gives «110-П-08-2026». The number is assigned on
creation and stays editable: a manual number pulls the counter of its year up,
a repeated number within a direction is refused, gaps are allowed.

Contract types
--------------
A type holds the short code that goes into the number and the mask. Placeholders:
``{n}``, ``{code}``, ``{mm}``, ``{yyyy}``, ``{yy}``.

Addenda
-------
An addendum is a record of the same model with a link to the main contract.
The contract and its addenda are counted together as one family.

Amounts and payments
--------------------
Agreed amount (the contract plus its addenda), invoiced, paid, residual and a
payment status: not paid, partially paid, paid, overpaid. Invoiced and paid are
taken from the posted invoices of the family; advances are posted payments
linked to the contract and not reconciled with those invoices. For a framework
contract the status is counted from the invoiced amount. A user who cannot read payments does not get advances in the sums.

Links to documents
------------------
The field ``contract_id`` is added to the sales order, purchase order, invoice
and vendor bill, payment and event. The contract goes from the order to the
invoice or bill created from it, and from the invoice to the payment created by
the register payment wizard. Customer documents accept outgoing contracts only,
vendor documents incoming ones; the check is done on the server for invoices
and payments.

Document state
--------------
A coloured dot on the card: in force, no original, not signed, not in force, in
progress. It is computed from the status and the uploaded scan and can be set by
hand; the five labels are configurable.

Government contract identifier
------------------------------
A contract can be marked as a government contract. A customer invoice linked to
it then gets a computed, non-stored field with the identifier for line 8 of the
Russian tax invoice and UPD: the counterparty's contract number and date. The
contract form refuses the flag without the counterparty's number and when the
identifier is not 20 to 25 characters long (the limit of the FNS format 5.03).
The module itself neither prints the line nor writes it to XML: a printed form
or an EDI export reads the field.

Access
------
The registry is open to sales users (outgoing) and purchase users (incoming);
the billing group reads and edits contracts from the Accounting menu without
creating or deleting them. Contract types and state labels are managed by the
sales administrator.
""",
    "version": "16.0.2.9.0",
    # Sidebar icon for a third-party backend theme (Remix Icon glyph + colour): the
    # theme reads these manifest keys into its own ir.module.module.icon_class /
    # icon_color fields. Plain Odoo ignores them.
    "icon_class": "ri-draft-line",
    "icon_color": "#3f7cd6",
    "author": "Альфа π (Sergey Pozdnyak)",
    "website": "https://alfapi.ru",
    "maintainer": "tech@alfapi.ru",
    "license": "LGPL-3",
    "category": "Sales",
    "depends": [
        "base",
        "mail",
        "sale",
        "purchase",
        "account",
        "event",
        "project",
    ],
    "data": [
        "security/ir.model.access.csv",
        "data/sequences.xml",
        "data/contract_types.xml",
        "views/contract_views.xml",
        "data/theme_icon.xml",
        "views/contract_type_views.xml",
        "views/linked_docs_views.xml",
    ],
    "installable": True,
    "application": True,
    "auto_install": False,
}
