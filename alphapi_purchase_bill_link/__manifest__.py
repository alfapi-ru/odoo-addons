# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak). License LGPL-3.
{
    "name": "Link Vendor Bills to Purchase Orders",
    "summary": "Wizard on a draft vendor bill that picks the purchase order "
               "and matches the lines, so that purchase_line_id is set",
    "description": """
Link Vendor Bills to Purchase Orders
====================================

In Odoo 16 the link between a vendor bill and a purchase order is a single
field, ``account.move.line.purchase_line_id``. It moves ``qty_invoiced`` on the
order, settles ``invoice_status`` and shows the purchase orders button on the
bill. The standard way, Create Bill on the order, sets the link but knows
nothing about the vendor's document: its number, date and line amounts. The
opposite ways (import of an electronic document, the standard Upload button,
a bill typed by hand) do not set the link at all, and the order stays «to
bill» after the bill has been entered.

The module adds the button «Связать с заказом» (Link to order) to the form of
a **draft** vendor bill (``account.move``, ``in_invoice``, ``state = 'draft'``).
The wizard:

- picks the purchase order by vendor. The order is filled in automatically
  only when exactly one order that is not fully billed exists and its untaxed
  total equals the untaxed total of the bill to the cent; otherwise the user
  chooses. Fully billed orders are left out of this check but stay in the list
  for a manual choice, and the billing status is shown in the order name;
- matches the bill lines to the order lines in three passes of decreasing
  reliability (untaxed amount, then product, then the only free line to the
  only free line) and drops candidates whose unit of measure belongs to
  another category. This runs both when the order is filled in automatically
  and right after the user picks the order in the header;
- by default takes the quantity from what remains to bill on the order line
  and recomputes the unit price, so the line amount of the bill does not
  change; the check is strict, to half a cent. A switch on the line takes the
  quantity from the document instead;
- warns about a difference from the remaining quantity, the control policy On
  received quantities, an exceeded remainder and the replacement of the
  product and account of the line by those of the order, but does not block
  the link;
- copies the analytic distribution and the unit of measure from the order
  line (through the standard
  ``purchase.order.line._prepare_account_move_line``); taxes are NOT taken
  from the order and stay as on the bill, because otherwise the bill total
  would change; the discount of the line is reset to zero, the new unit
  price already accounts for it; fills ``invoice_origin`` and posts a note in
  the chatter saying what was linked to what;
- never replaces a link that already exists (standard Create Bill, manual
  entry, a previous run) with a suggestion and cannot erase it when there is
  nothing to suggest (several candidate orders). A deliberate empty choice of
  the order line on such a line removes the link (``purchase_line_id`` and,
  when no other line refers to the order, its name in ``invoice_origin``).

The matching engine (``purchase.bill.match``) is an abstract model, so that
other code, for example an import of electronic documents, can reuse it
without copying the logic.

Out of scope, deliberately: creating a purchase order from a bill, credit
notes and refunds (``in_refund``: the wizard refuses with a clear message),
posted bills, and any change to the standard Upload button.

The user interface is in Russian.
""",
    "version": "16.0.1.2.0",
    "author": "Альфа π (Sergey Pozdnyak)",
    "website": "https://alfapi.ru",
    "maintainer": "tech@alfapi.ru",
    "license": "LGPL-3",
    "category": "Accounting",
    "depends": ["account", "purchase"],
    "data": [
        "security/ir.model.access.csv",
        "wizard/purchase_bill_link_wizard_views.xml",
        "views/account_move_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
