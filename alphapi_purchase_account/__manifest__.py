# -*- coding: utf-8 -*-
{
    "name": "Expense Account on Purchase Order Lines",
    "summary": "Shows the expense account on the purchase order line, lets the "
               "buyer change it and carries it over to the vendor bill",
    "description": """
Expense Account on Purchase Order Lines
=======================================

In Odoo 16 the expense account (``account.move.line.account_id``) is visible only
on the vendor bill line. A purchase order has no such field, so the buyer cannot
say in advance where the cost should be posted. The account is taken from the
product, otherwise from the product category, and a wrong default is noticed
only after the bill is created.

The module adds the field «Счёт» (``account_id``) to the purchase order line.

1. The value is computed with the same call the vendor bill uses:
   ``product_tmpl_id.get_product_accounts(fiscal_pos)['expense']``, in the company
   of the line (account properties are company dependent). The order shows the
   account the bill would get, and it can be corrected before the bill exists.

2. When the bill is created, the account from the order line is passed to the
   bill line (``_prepare_account_move_line``). Both ways are covered: the Create
   Bill button on the order, including batch creation from the list, and
   auto-complete of an order from the bill side. With an empty account on the
   order line the standard behaviour applies.

The field is recomputed when the product on the line changes, and a manual
choice is reset; the field help says so.

The field is shown to users of the Billing group
(``account.group_account_invoice``). Deprecated accounts and receivable or
payable accounts are not offered.

Control policy guard for services (since 16.0.1.1.0)
----------------------------------------------------
The default of ``product.template.purchase_method`` (Control Policy) is
``receive``, On received quantities. It suits a stockable product, but not a
service: no receipt is created for a service line, so ``qty_received`` is never
filled by itself, ``qty_to_invoice`` stays 0, ``invoice_status`` stays ``no`` and
a bill cannot be created from the order.

The guard is soft, a safety net and not a ban:

- a service is always created with ``purchase``, On ordered quantities: form,
  import, XML-RPC, duplication, creation through ``product.product``;
- when an existing product is switched to the service type, the policy is
  switched too;
- a direct manual change of the field on a saved product is allowed. The
  received quantity of a service line is entered by hand, so ``receive`` remains
  a meaningful policy: the vendor bill only after the service is confirmed.

The type is checked through the computed ``type`` (standard
``_detailed_type_mapping``), not ``detailed_type``, so service subtypes added by
other modules are covered as well.

A Python constraint is deliberately not used: a ``ValidationError`` raised while
another module creates a service product during its installation or upgrade
would abort the whole operation.

Existing products are fixed on rollout: ``post_init_hook`` (installation) and
``migrations/16.0.1.1.0/post-migration.py`` (upgrade) call one idempotent
function, ``fix_service_purchase_method``. It switches every service from
``receive`` to ``purchase`` and does not touch goods.

Changing the policy on a product does not recompute existing purchase order
lines. This is standard Odoo behaviour: ``qty_to_invoice`` depends on
``qty_received``, the ordered quantity and the order state, not on the product.
Lines that are already stuck are fixed one by one by entering the received
quantity. The module does not extend the dependencies, because a recompute
would change ``invoice_status`` on historical orders.

Odoo sources are not patched: the module uses ``_inherit`` only.
""",
    "version": "16.0.1.1.0",
    "author": "Альфа π (Sergey Pozdnyak)",
    "website": "https://alfapi.ru",
    "maintainer": "tech@alfapi.ru",
    "license": "LGPL-3",
    "category": "Purchases",
    "depends": [
        "purchase",
        "account",
    ],
    "data": [
        "views/purchase_order_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
    "auto_install": False,
}
