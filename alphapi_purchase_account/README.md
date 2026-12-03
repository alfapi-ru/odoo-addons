# Expense account on purchase order lines (Odoo 16)

In Odoo 16 the expense account of a purchase is visible only on the vendor bill
line. The purchase order has no such field, so the buyer cannot say in advance where
the cost should be posted, and a wrong default is noticed only after the bill is
created. This module puts the account on the purchase order line: it is filled the
same way the bill would fill it, can be corrected on the order and is carried over
to the bill.

The module also contains a guard for service products. A service is created with
the control policy On ordered quantities, because with the Odoo default (On received
quantities) nothing fills the received quantity of a service line, and a bill
cannot be created from the order.

Field labels and help texts are in Russian. The logic is not specific to any
country or chart of accounts.

## What it adds

| Model | What | Purpose |
|---|---|---|
| `purchase.order.line` | Field `account_id` «Счёт»: stored, computed, editable | The expense account the bill line will get |
| `purchase.order.line` | Override of `_prepare_account_move_line` | Passes the account from the order line to the bill line |
| `purchase.order` form | Column «Счёт» in the order lines, after the analytic distribution, and the same field in the line form | Shows and edits the account |
| `product.template` | Overrides of `create` and `write`, an onchange on `detailed_type` | The control policy guard for services |
| Module | Function `fix_service_purchase_method(env)`, called from `post_init_hook` and from the 16.0.1.1.0 migration | Fixes the services that already exist |

There are no new models, menus, access rules or settings.

## Installation

1. Put the `alphapi_purchase_account` folder into your addons path.
2. Update the apps list and install the module. Dependencies: `purchase`,
   `account`. No extra Python packages.

Two things happen on installation:

- All existing service products with the control policy On received quantities,
  archived ones included, are switched to On ordered quantities. Goods are not
  touched. The number of changed products and their ids are written to the log.
  The same fix runs on upgrade from a version below 16.0.1.1.0.
- The new field is stored, so Odoo computes it for the existing order lines.

## Configuration

None. The field is shown to users of the Billing group
(`account.group_account_invoice`).

## Usage

### Account on the order line

1. On a purchase order line, pick a product. «Счёт» is filled from the expense
   account of the product, otherwise of its category, with the fiscal position of
   the order applied, in the company of the line. The call is the same one the
   vendor bill uses: `product_tmpl_id.get_product_accounts(fiscal_pos)['expense']`.
2. Change the account if the default does not fit. Deprecated accounts, receivable
   and payable accounts and accounts of other companies are not offered; an account
   cannot be created from this field.
3. Create the bill. The account from the order line goes to the bill line. Both
   ways are covered: Create Bill on the order (`action_create_invoice`) and
   auto-complete of an order from the bill side. If the account on the order line
   is empty, the bill line gets its account the standard way.

The account is recomputed when the product, the company or the fiscal position of
the order changes, and a manual choice is then reset. The field help warns about
the product change.

### Control policy guard for services

The guard works on `product.template.purchase_method` (Control Policy):

- A service is always created with `purchase` (On ordered quantities), even when
  `receive` is passed in the values. This covers the form, import, XML-RPC,
  duplication and creation through `product.product`.
- When an existing product is switched to the service type and the policy is not
  written in the same call, `receive` is replaced with `purchase`. In the form the
  value changes at once, before saving.
- A direct change of the policy on a saved service is not blocked. Whoever really
  wants On received quantities for a service (the vendor bill only after the
  service is confirmed) can still set it.

A service is recognised by the computed `type`, through the standard
`_detailed_type_mapping`, so detailed types that other modules map to `service`
are covered too. A Python constraint is deliberately not used: a `ValidationError`
raised while another module creates a service product during its installation or
upgrade would abort the whole operation.

Changing the policy on a product does not recompute existing purchase order lines:
in standard Odoo the quantity to bill depends on the received quantity, the ordered
quantity and the order state. The module does not change that. On lines that are
already stuck, enter the received quantity by hand.

## For developers

- `purchase.order.line._compute_account_id()` depends on `product_id`,
  `company_id` and `order_id.fiscal_position_id`. Extend it to change the default.
- `purchase.order.line._prepare_account_move_line(move=False)` adds `account_id` to
  the values when the order line has an account.
- `fix_service_purchase_method(env)`, importable from the module package, is
  idempotent: it searches service templates with `purchase_method = 'receive'`
  and writes `purchase` to them.

## Tests

`tests/test_purchase_method_guard.py` covers the guard: a service created with
`receive` gets `purchase`; a consumable keeps `receive`; switching a product to the
service type switches the policy; a manual `receive` on a saved service is kept; a
copy of a service gets `purchase`; the fix function repairs a stuck product and can
be run twice. The tests only create products and need neither demo data nor a chart
of accounts, so they suit a clean Odoo 16 Community database.

The account field on the order line and its transfer to the bill are not covered by
automated tests yet.

Run: `--test-enable --test-tags /alphapi_purchase_account` (the tests are
`post_install`).

## License and support

LGPL-3, the same license as Odoo Community. Provided as is.
Questions and bug reports are welcome in the repository Issues.

Author: Alfa Pi, [alfapi.ru](https://alfapi.ru).
