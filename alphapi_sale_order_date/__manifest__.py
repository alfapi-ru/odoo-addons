# -*- coding: utf-8 -*-
{
    "name": "Sale Order Date: Kept on Re-confirmation",
    "summary": "The order date survives a repeated confirmation and can be "
               "edited on a confirmed sales order",
    "description": """
Sale Order Date: Kept on Re-confirmation
========================================

Standard Odoo 16 overwrites the order date of a sales order (``date_order``) on
every confirmation: ``sale.order.action_confirm()`` writes
``_prepare_confirmation_values()``, and that method always returns
``{'state': 'sale', 'date_order': fields.Datetime.now()}``. The usual way to
correct a confirmed order (cancel, set to quotation, change the lines, confirm
again) therefore moves the document to the current date: an order of January
lands in July and distorts sales reports by period. The date cannot be put back
by hand, because the field is read-only on a confirmed order.

The module changes two things.

1. The date is stamped by the first confirmation only. After that it is pinned
   (flag ``date_order_pinned``) and a repeated confirmation leaves it alone. The
   flag is also raised when the date is written to a saved order, so a date
   changed by hand on a saved quotation survives the first confirmation too. A
   date passed when the order is created does not raise the flag.

2. The field is editable in the Sales Order state. In standard Odoo it is
   read-only in the states ``sale``, ``done`` and ``cancel``
   (``states=READONLY_FIELD_STATES``); the module lifts the restriction for
   ``sale`` and keeps it for locked (``done``) and cancelled orders. There is no
   separate access group: whoever can edit the order can edit its date.

On installation the orders that are already confirmed (``sale`` and ``done``)
are marked as pinned. Otherwise the first re-confirmation after installation
would overwrite their date once more. Nothing else is changed in the data.

The standard confirmation is not replaced: ``super()`` runs as it is, and the
module then puts the remembered date back on the orders whose date is pinned.
Odoo sources are not patched: the module uses ``_inherit`` only.
""",
    "version": "16.0.1.0.0",
    "author": "Альфа π (Sergey Pozdnyak)",
    "website": "https://alfapi.ru",
    "maintainer": "tech@alfapi.ru",
    "license": "LGPL-3",
    "category": "Sales",
    "depends": [
        "sale",
    ],
    "data": [],
    "post_init_hook": "post_init_pin_confirmed_orders",
    "installable": True,
    "application": False,
    "auto_install": False,
}
