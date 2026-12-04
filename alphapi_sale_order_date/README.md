# Sale order date: kept on re-confirmation, editable on a confirmed order (Odoo 16)

Standard Odoo 16 sets the order date of a sales order to the current moment every
time the order is confirmed, and makes the field read-only once the order is
confirmed. This module stamps the date on the first confirmation only and lets
users correct it on a confirmed order.

Standard code is not replaced: the module extends `sale.order.action_confirm` and
`sale.order.write` through `super()` and redefines the `states` attribute of one
field.

## The problem

What standard Odoo 16 Community does (`addons/sale/models/sale_order.py`, line
numbers as in the `odoo:16` Docker image, build 20250909):

- `action_confirm()` (line 802) calls
  `self.write(self._prepare_confirmation_values())` (line 825), and
  `_prepare_confirmation_values()` (lines 843–854) always returns
  `{'state': 'sale', 'date_order': fields.Datetime.now()}`. There is no check
  whether the order has been confirmed before.
- A confirmed order can be cancelled and returned to a quotation
  (`action_draft()`, lines 728–735, accepts cancelled and sent orders) and then
  confirmed again. Calling `action_confirm()` on an order that is already in the
  Sales Order state is allowed as well: only locked and cancelled orders are
  refused (lines 840–841).
- `date_order` is declared with `states=READONLY_FIELD_STATES` (lines 96–101), and
  that constant (lines 17–20) makes the field read-only in the states `sale`,
  `done` and `cancel`.

The scenario where this hurts: an order was confirmed in January; in July somebody
has to change it, so the order is cancelled, set to quotation, edited and confirmed
again. The order date becomes the July date. The Sales Analysis report takes its
date from this field (`sale/report/sale_report.py`), the order list is sorted by it
and the search view filters and groups by it, so all of them now show a July order.
The date cannot be put back in the form, because the field is read-only on a
confirmed order.

## What the module does

**The date is stamped by the first confirmation only.** The first confirmation
works as in standard Odoo: the date becomes the moment of confirmation. The module
then marks the order with the flag `date_order_pinned`. On any later confirmation
the standard code still runs in full and writes the current moment, and right after
it the module writes the remembered date back.

**A date written by hand is pinned too.** Any `write()` that contains `date_order`
raises the flag, so:

- a date corrected on a confirmed order survives a later re-confirmation;
- a date changed on a saved quotation survives the first confirmation (standard
  Odoo would replace it with the moment of confirmation).

**The field is editable on a confirmed order.** The module redefines `states` of
`date_order`: the field stays read-only for locked (`done`) and cancelled orders
and becomes editable in the Sales Order state. There is no separate access group:
whoever can edit the order can edit its date.

Cancelling an order and setting it back to a quotation do not touch the date or
the flag. A duplicated order starts as a new quotation without the flag.

## What it adds

| Where | What | Purpose |
|---|---|---|
| `sale.order` | Field `date_order_pinned` «Дата заказа закреплена» (boolean, not copied, not shown on any view) | Marks an order whose date must not be overwritten by a confirmation |
| `sale.order` | Field `date_order`: `states` redefined to `done` and `cancel` only | Makes the date editable in the Sales Order state |
| `sale.order` | Override of `action_confirm` | Puts the pinned date back after the standard confirmation; pins the date of the first confirmation |
| `sale.order` | Override of `write` | Raises the flag when `date_order` is written |
| Module | `post_init_hook` `post_init_pin_confirmed_orders` | Pins the date of orders confirmed before installation |

There are no new models, views, menus, access rules or settings. The label and the
help text of the new field and the log message of the hook are in Russian.

## Installation

1. Put the `alphapi_sale_order_date` folder into your addons path.
2. Update the apps list and install the module. Dependency: `sale`. No extra
   Python packages.

The installation hook changes data: with one SQL `UPDATE` it sets
`date_order_pinned` to true on every sales order in the state `sale` or `done`,
in all companies. Without it, the first re-confirmation of an old order after
installation would overwrite its date once more. Quotations and cancelled orders
are not touched. No other column is changed: `date_order`, `write_date` and
`write_uid` stay as they were. The number of marked orders is written to the server
log. A module upgrade does not run the hook again.

## Usage

- Confirm, cancel, set to quotation and confirm again as usual: the order date
  stays the date of the first confirmation.
- To correct the date, open a confirmed order (state Sales Order), change «Order
  Date» and save. The new date is kept by later confirmations. A locked order has
  to be unlocked first.
- On a quotation the standard form shows the date only in developer mode
  (`groups="base.group_no_one"` in `sale/views/sale_order_views.xml`). The module
  does not change the form. A date changed there on a saved quotation is pinned.
- To make the next confirmation stamp the current moment again, clear
  `date_order_pinned` on the order, in a write that does not contain `date_order`.
  The field is not on the form: use import, a server action or an RPC call.

## Limitations and side effects

- **Every write of `date_order` counts as a manual change**, whoever makes it: a
  user in the form, an import, another module. Code that writes the date itself
  and does not want it pinned can pass the context key `sale_date_autostamp`.
  Passing `date_order_pinned: False` in the same values as the date does not
  help: the flag is raised anyway. Clear it with a separate write.
- **A date passed on creation is not pinned.** The flag is raised by `write()`
  only. A date set in the form of a new, not yet saved quotation, or passed to
  `create()` by an import, is replaced by the first confirmation, as in standard
  Odoo. The same holds for an order created directly in a confirmed state: it has
  no flag until its date is written or it is confirmed.
- **Orders that were cancelled at the time of installation are not marked** by the
  hook, even if they had been confirmed before. When such an order is set to
  quotation and confirmed, it gets the current date.
- **The date is put back after the standard confirmation has finished.** While
  `_action_confirm()` runs, including extensions from other modules, the order
  carries the current moment. After that, values derived from the order date are
  computed from the kept date: for example, the standard «Expected Date» of the
  order is the order date plus the customer lead time of the lines.
- **Changing the date of a confirmed order changes only the order.** The module
  adds no logic for documents already created from the order.
- Changes of the order date are not logged in the chatter: the field is not
  tracked in standard Odoo, and the module does not change that.

## Tests

`tests/` holds 25 tests:

- `test_confirmation.py`: the difference from standard Odoo on two identical
  orders (one is re-confirmed with the core function called directly, the other in
  the usual way); first confirmation; repeated confirmation after cancel and
  set to quotation; a second `action_confirm` on a confirmed order; a date passed to
  `create()`; an order created as confirmed; batch confirmation; duplication;
- `test_manual_edit.py`: the `states` of the field compared with the core
  constant; a manual date on a confirmed order and on a saved quotation; a write
  without the date; clearing the flag, alone and together with the date; the
  context key; a batch write;
- `test_hook.py`: the hook marks orders in `sale` and `done`, leaves a quotation
  and a cancelled order alone, does not change `date_order`, `write_date` or
  `write_uid`, accepts both NULL and false in the column, logs the number of
  marked orders and can be run twice; a control case shows what happens to an old
  order without the hook;
- `test_form_smoke.py`: an ordinary salesperson (group «User: Own Documents
  Only», no developer mode) creates a quotation in the form, confirms it, changes
  the date in the form and saves; the field stays read-only on locked and
  cancelled orders and hidden on a quotation.

The tests create their own customer, product and user and need neither demo data
nor a chart of accounts, so they suit a clean Odoo 16 Community database:

```
odoo -d <database> -i alphapi_sale_order_date --test-enable \
    --test-tags /alphapi_sale_order_date --stop-after-init
```

## License and support

LGPL-3, the same license as Odoo Community. Provided as is.
Questions and bug reports are welcome in the repository Issues.

Author: Alfa Pi, [alfapi.ru](https://alfapi.ru).
