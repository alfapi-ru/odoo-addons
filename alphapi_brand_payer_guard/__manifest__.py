# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License AGPL-3.
{
    "name": "Brand Payer Guard",
    "summary": "Keeps invoices, bills, sales and purchase orders off a company "
               "group card: suggests or substitutes the legal entity that pays",
    "description": """
Brand Payer Guard
=================

A «brand» here is a company group card from the OCA module
``base_partner_company_group``: a partner that other partners point to with
``company_group_id``. Such a card unites several legal entities under one
commercial name, but it has no tax id and no bank account of its own. The party
that pays or gets paid is always one of the legal entities. A document issued to
the brand prints without requisites and does not match the bank statement line
that comes from the legal entity.

The module keeps documents off the brand card. A partner counts as a brand when
its ``company_group_member_ids`` is not empty.

Customer invoices, vendor bills and refunds (``account.move``)
--------------------------------------------------------------
* Form: when a brand is picked as the partner and it has one member, the member
  replaces it and a warning explains the change. With several members the
  warning lists them and asks to pick one.
* Posting (``_post``, so automatic posting is covered too), move types
  ``out_invoice``, ``in_invoice``, ``out_refund``, ``in_refund``: a brand with
  one member is replaced by that member. The receivable or payable account of
  the payment term lines is taken from the member, and line taxes are mapped
  through the fiscal position if it has changed. The document total is compared
  before and after: if it has changed, posting is refused and the document stays
  as it was. A note is left in the chatter.
* Posting is refused when the brand has several members, or when its only member
  is a brand itself.
* Journal entries and receipts are not checked at posting.

Purchase orders (``purchase.order``)
------------------------------------
The same as for invoices: substitution or a warning in the form; on
``button_confirm`` a brand with one member is replaced by it, several members or
a brand-of-a-brand chain stop the confirmation.

Sales orders (``sale.order``)
-----------------------------
The payer of a sales order is the invoice address (``partner_invoice_id``): Odoo
copies it to the invoice partner. So a brand may stay as the customer.

* Form: when the customer is a brand with one member, the member is put into the
  invoice address; the customer is not changed. With several members a warning
  asks to pick the invoice address by hand.
* ``action_confirm``: if the invoice address is still a brand, its only member
  is put there and a note is left in the chatter; with several members the
  confirmation is refused.
* The domain of the invoice address field on the order form is extended: the
  contacts of the customer plus the partners whose company group is the
  customer.

Payments (``account.payment``)
------------------------------
Form only: a warning that money comes from a legal entity, with the list of
members. Nothing is substituted or blocked, because payments are also created
by bank statement import and other automatic code.

For developers
--------------
``res.partner._alphapi_brand_members()`` returns the members of a brand (an
empty recordset for an ordinary partner). All checks go through it, so another
module can override it to add its own brand-to-payer links.

Odoo and OCA sources are not patched: the module uses ``_inherit`` only. It adds
no fields, models, menus or access rules, and changes no data on installation.
User messages are in Russian.
""",
    "version": "16.0.1.5.0",
    "author": "Альфа π (Sergey Pozdnyak)",
    "website": "https://alfapi.ru",
    "maintainer": "tech@alfapi.ru",
    "license": "AGPL-3",
    "category": "Tools",
    "depends": [
        "base_partner_company_group",
        "account",
        "sale",
        "purchase",
    ],
    "data": [
        "views/sale_order_payer_domain.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
