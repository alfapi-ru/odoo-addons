# Link vendor bills to purchase orders (Odoo 16)

In Odoo 16 a vendor bill is tied to a purchase order by one field,
`account.move.line.purchase_line_id`. It moves the billed quantity on the order,
settles the billing status of the order and shows the purchase orders button on the
bill. Create Bill on the order sets this field. A bill that came any other way (an
imported electronic document, the standard Upload button, a bill typed by hand) has
no link, so the order stays «to bill» although the bill is already in the books, and
the accountant has to repair every line by hand.

This module adds a wizard to the draft vendor bill. It finds the purchase order of
the vendor, matches the bill lines to the order lines, shows what will be written
and sets the link on confirmation. The amount of every bill line stays the same.

Field labels, messages and help texts are in Russian. The logic is not specific to
any country or chart of accounts.

## What it adds

| Where | What | Purpose |
|---|---|---|
| Vendor bill form | Button «Связать с заказом» in the header, visible on a draft bill of type `in_invoice` | Opens the wizard |
| `purchase.bill.link.wizard`, `purchase.bill.link.line` | Transient models: the wizard and one row per bill line | Order choice, line matching, preview and apply |
| `purchase.bill.match` | Abstract model without a table | The matching engine, reusable from other code |
| `purchase.order` | Override of `name_get` | Adds the billing status to the order name, only under the context key `purchase_bill_link_show_status` |
| Access rights | Full access to the two wizard models and **read** access to `purchase.order` and `purchase.order.line` for the Billing (`account.group_account_invoice`) and Billing Administrator (`account.group_account_manager`) groups | An accountant without purchase rights can see the orders in the wizard |

There are no new menus, settings or stored fields on existing models.

## Installation

1. Put the `alphapi_purchase_bill_link` folder into your addons path.
2. Update the apps list and install the module. Dependencies: `account`,
   `purchase`. No extra Python packages.

Nothing is changed in existing data on installation.

## Configuration

None. Note the access rights above: after installation the users of the Billing
group can read purchase orders.

## Usage

1. Open a draft vendor bill and press «Связать с заказом».
2. «Заказ на закупку» is filled in by itself only when the vendor has exactly one
   order that is not fully billed and its untaxed total equals the untaxed total of
   the bill to the cent. Otherwise choose the order. The list contains the confirmed
   and locked orders of the vendor (the commercial partner and its contacts) in
   the company and currency of the bill. Each name ends with the billing status:
   «счёт не выставлялся», «к выставлению счёта» or «выставлен счёт». Fully billed
   orders stay in the list, because a second document for the same order is a
   normal case.
3. Check the table, one row per product line of the bill. «Строка заказа» is
   filled in where the match is unambiguous. Three passes are made: by the untaxed
   line amount, then by product when only one order line has it, then the only
   free bill line to the only free order line. Order lines with a unit of measure
   of another category are never suggested. A line that was linked before the
   wizard was opened shows its existing link.
4. Correct what is wrong. «Заказ» in a row lets one line refer to another order.
   Changing «Заказ на закупку» in the header rebuilds only the suggestions of the
   wizard itself: rows chosen by hand and links that existed before stay.
5. «Количество» decides the quantity to write:
   - «Из заказа» (default): the quantity that remains to bill on the order line
     («Остаток по заказу»). The unit price is recomputed as the line amount divided
     by this quantity.
   - «Из документа»: the quantity of the bill line, for example for a partial
     delivery.

   «К записи (кол-во)» and «К записи (цена)» show the result.
6. Read the block under the table. A yellow row will be linked, but something
   deserves a look: the bill quantity differs from the remainder of the order, the
   product is controlled On received quantities and nothing has been received yet,
   the remainder is exceeded, or the product of the bill line differs from the
   product of the order line and will be replaced. A red row will not be linked:
   no order line is chosen, the quantity is zero or negative, the currency of the
   order differs, or the amount cannot be reproduced with a unit price of two
   decimals.
7. Press «Применить». For every row that can be applied the bill line gets the
   link, the product, the unit of measure and the analytic distribution of the order
   line, and the quantity and unit price from the wizard. Taxes stay as they are on
   the bill, the discount is set to zero. The order names are added to the source
   document field of the bill (`invoice_origin`), and a note in the chatter lists
   what was linked, what was unlinked and what was skipped and why. One failed row
   does not stop the others.

To remove a link, open the wizard again, clear «Строка заказа» in the row and press
«Применить». Only `purchase_line_id` is removed, and the order name leaves
`invoice_origin` when no other line refers to that order; quantity, price and
product stay. An empty cell on a row that had no link is ignored.

A row whose link existed before and where neither «Строка заказа» nor «Количество»
was changed is not rewritten.

The billed quantity and the billing status of the order change as soon as the link
is set on the draft. This is standard Odoo behaviour.

## Limits

- Draft vendor bills only. For credit notes, refunds and other document types the
  wizard refuses with a message. A posted bill has to be reset to draft first.
- The module links a bill to an existing order. It does not create orders.
- No fuzzy matching by line description: only exact matches by amount, product or
  the single remaining line. Everything ambiguous is left to the user.
- The unit price is always rounded to two decimals. A row whose amount cannot be
  reproduced this way to half a cent is refused.
- A bill line with a tax included in the price is refused on apply and reported
  in the chatter note.
- Taxes are neither compared nor synchronised between the order and the bill.
  Matching uses untaxed amounts.
- After the product of a line is replaced, check the account of the line.
- No translations are shipped; the interface texts are Russian.

## For developers

`purchase.bill.match` is an `AbstractModel`; call it through the environment. A
module that does not depend on this one can test for it with
`"purchase.bill.match" in self.env`.

- `candidate_orders(move)`: all candidate orders for a vendor bill, including the
  fully billed ones; orders «to bill» come first.
- `suggest_order(move)`: the order for automatic selection, or an empty recordset.
- `suggest_line_map(order, move_lines, taken_order_lines=None)`: a dict
  `{account.move.line id: purchase.order.line}`. Pass only the lines without a
  link; `taken_order_lines` are order lines already used by other lines of the
  same bill.
- `prepare_line_vals(order_line, move, move_line, doc_vals)`: values for the bill
  line, built on the standard `purchase.order.line._prepare_account_move_line`.
  `doc_vals` holds `name`, `quantity` and `price_unit`. Raises `UserError` for a
  line with a price-included tax. Write the result through
  `move.write({"invoice_line_ids": [(1, line_id, vals)]})`, so that the tax and
  payment term lines of the bill are recomputed.

`purchase.order._bill_link_status_labels()` returns the status labels and can be
overridden. Put `context="{'purchase_bill_link_show_status': 1}"` on a
`purchase.order` many2one field to get the status in the names of its list.

## Tests

`tests/test_purchase_bill_link.py` covers the matching engine and the wizard:
automatic and manual choice of the order, the three matching passes and the unit of
measure filter, both quantity modes, the half-cent check, the warnings, taxes of the
order not leaking into the bill, existing links surviving a second run and a change
of the order, removal of a link, the order name with the billing status, and the
`force_save` attributes in the wizard view.

The suite passes on a clean Odoo 16 Community database without demo data and
without a chart of accounts: `tests/common.py` creates the missing accounts, the
default account properties, a purchase journal and the company country, and leaves
a database that already has them untouched.

Run: `--test-enable --test-tags /alphapi_purchase_bill_link` (the tests are
`post_install`).

## License and support

LGPL-3, the same license as Odoo Community. Provided as is.
Questions and bug reports are welcome in the repository Issues.

Author: Alfa Pi, [alfapi.ru](https://alfapi.ru).
