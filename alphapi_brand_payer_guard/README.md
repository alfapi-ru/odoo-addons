# Brand Payer Guard: documents go to the legal entity, not to the company group (Odoo 16)

Keeps invoices, vendor bills, purchase orders and sales orders off a «brand» card.
A brand here is a company group from the OCA module `base_partner_company_group`:
a partner that other partners point to with the field «Company group». When a
document is about to be issued to such a card, the module suggests the legal entity
that pays, puts it in by itself when there is only one, or stops the document when
the choice is not obvious.

Standard code is not replaced: the module extends `account.move`, `sale.order`,
`purchase.order`, `account.payment` and `res.partner` through `_inherit` and calls
`super()`.

## The error it prevents

A group of companies trades under one name. In the contacts there is a card with
that name, the brand, and under it the legal entities: for example the brand
«Acme» and the companies «Acme Trading LLC» and «Acme Services LLC», each with the
brand in «Company group». Managers know the customer by the brand name, so the
brand card is what they pick in a new invoice or order.

The brand card is not a legal entity. It has no tax id and no bank account, and
it never pays: money always comes from, or goes to, one of the legal entities.
A document issued to the brand can be neither paid nor closed properly:

- the printed invoice and the closing documents are built from a card without
  requisites, so they come out wrong;
- the money arrives from the legal entity. A payment registered on the brand does
  not match the bank statement line of the legal entity: it stays as an extra
  advance on the brand, and a second payment appears on the legal entity.

The module catches this at the moment the document is created, posted or
confirmed, before the wrong partner gets into the books.

## What the module does

A partner is treated as a brand when its `company_group_member_ids` is not empty,
that is when at least one partner has it in «Company group». The partners in that
list are called members below.

| Document | In the form, when a brand is picked | On posting or confirmation |
|---|---|---|
| Customer invoice, vendor bill, refund (`account.move`) | One member: it replaces the brand in the partner field, a warning explains it. Several members: a warning lists them and asks to pick one | `_post`: one member is substituted; several members or a brand-of-a-brand chain: posting is refused |
| Purchase order (`purchase.order`) | The same as for invoices | `button_confirm`: one member is substituted; several members or a chain: confirmation is refused |
| Sales order (`sale.order`) | The customer is not changed. One member: it is put into the invoice address, with a warning. Several members: a warning asks to set the invoice address by hand | `action_confirm`: if the invoice address is a brand, its only member is put there; with several members confirmation is refused |
| Payment (`account.payment`) | A warning with the list of members. Nothing is changed | Nothing |

**Invoices, bills and refunds.** The posting check covers the move types
`out_invoice`, `in_invoice`, `out_refund` and `in_refund`. It is placed on `_post`,
not on `action_post`, so automatic posting and other code that calls `_post`
directly are covered as well. When the brand has exactly one member, the module:

1. writes the member into the partner field; Odoo recomputes what depends on the
   partner by itself (fiscal position, payment terms, due date, recipient bank);
2. sets the account of the payment term lines to the receivable account of the
   member for sales documents, or to its payable account for purchase documents,
   read in the company of the document;
3. if the fiscal position has changed, maps the taxes already set on the invoice
   lines through the new one (`map_tax`), without recomputing them from the
   product, so a tax chosen by hand is kept;
4. compares the document total before and after. If it differs, posting is refused
   with both amounts in the message, and the substitution is rolled back together
   with the error: the draft stays exactly as it was;
5. leaves a note in the chatter saying that the document was moved from the brand
   to the legal entity.

Posting is refused when the brand has several members (the message lists them) and
when the only member is a brand itself. Journal entries and receipts are not
checked at posting.

**Purchase orders.** `button_confirm` follows the same steps without the
accounting part: the vendor is replaced by the only member, line taxes are mapped
if the fiscal position has changed, the total is compared, a note goes to the
chatter. Several members or a chain stop the confirmation.

**Sales orders.** The payer of a sales order is the invoice address
(`partner_invoice_id`): Odoo copies it to the partner of the invoice. So the brand
may stay as the customer, and only the invoice address is guarded. On
`action_confirm` the module looks at the invoice address (or at the customer, if
the address is empty): if it is a brand with one member, the member is written to
the invoice address and a note goes to the chatter; with several members the
confirmation is refused with the list of members. This works for orders created by
copying or import too, where the form hint never ran.

The module also changes the domain of the invoice address field on the sales order
form. Instead of all partners of the company it offers the customer with its
contacts and the partners whose «Company group» is the customer.

**Payments.** Only a form warning: a payment registered on the brand will not match
the statement line that comes from the legal entity. The partner is neither
replaced nor blocked. Who really paid is known from the bank statement, not from
the group, and payments are also created by statement import and other automatic
code that a hard check would break.

## What it adds

| Where | What | Purpose |
|---|---|---|
| `res.partner` | Method `_alphapi_brand_members()` | Returns the members of a brand, an empty recordset for an ordinary partner. Every check goes through it |
| `account.move` | Onchange on `partner_id`, override of `_post`, method `_alphapi_substitute_brand_payer(member)` | The hint in the form, the check on posting, the substitution itself |
| `purchase.order` | Onchange on `partner_id`, override of `button_confirm`, method `_alphapi_substitute_brand_payer(member)` | The same for purchase orders |
| `sale.order` | Onchange on `partner_id`, override of `action_confirm` | The invoice address hint and the check on confirmation |
| `account.payment` | Onchange on `partner_id` | The warning |
| `sale.order` form | Inherited view `view_sale_order_form_payer_domain` | The domain of the invoice address field |

There are no new fields, models, menus, access rules, settings or scheduled
actions. Nothing is changed in existing documents on installation.

## Installation

1. Get the OCA module `base_partner_company_group` for Odoo 16 from the repository
   [OCA/partner-contact](https://github.com/OCA/partner-contact), branch `16.0`,
   and put it into your addons path. It adds the fields `company_group_id` and
   `company_group_member_ids` to partners.
2. Put the `alphapi_brand_payer_guard` folder into your addons path.
3. Update the apps list and install the module. Dependencies:
   `base_partner_company_group`, `account`, `sale`, `purchase`. No extra Python
   packages.

## Configuration

The module has no settings. It works from the partner data:

- Create a company card for the brand. On the card of each legal entity of the
  group fill «Company group» with the brand (the field comes from the OCA module
  and is shown for companies, next to the tax id).
- A card becomes a brand as soon as one partner points to it, and stops being one
  when the last link is removed.
- The invoice address is shown on the sales order form only to users of the group
  `account.group_delivery_invoice_address` (the «Customer Addresses» option in the
  settings). Without it the field is hidden, but the substitution on confirmation
  works all the same.

## Usage

- **New invoice or bill.** Pick the brand as the partner. With one legal entity it
  appears in the field instead of the brand, and a warning says so; pick another
  partner if this is not the one. With several legal entities pick one of those
  listed in the warning.
- **Draft that already sits on a brand** (created by import, copied, made from
  another document). Post it as usual. It is moved to the only legal entity and
  the chatter shows the note; or the error message names the legal entities to
  choose from.
- **Sales order.** Leave the brand as the customer if this is how the customer is
  known, and put the legal entity into the invoice address. With one legal entity
  this happens by itself, in the form or on confirmation. The invoice created from
  the order goes to the invoice address.
- **Purchase order.** The same as an invoice: the vendor must be a legal entity,
  and a brand with one legal entity is replaced on confirmation.
- **Payment.** When the warning appears, replace the brand with the legal entity
  that actually paid.

To change what counts as a member, override `res.partner._alphapi_brand_members()`
in your own module: for example, to add a many-to-many link between payers and
brands. To keep the original brand on the document, extend
`_alphapi_substitute_brand_payer()` on `account.move` and `purchase.order`; it
returns the brand and the total before the substitution.

## Limitations

- **Contacts of a legal entity count as members.** The OCA module propagates
  «Company group» from a company to its contacts, and this module counts every
  partner in `company_group_member_ids`. A brand whose only legal entity has
  contact persons is therefore treated as a brand with several members: nothing is
  substituted, and posting or confirmation is refused until the partner is set by
  hand. The contact persons appear in the list of «legal entities» in the message.
- **Purchase orders keep the terms of the draft.** In Odoo 16 the fiscal position,
  payment terms and currency of a purchase order are filled by the form onchange
  only. When the vendor is replaced on confirmation, they are not recomputed, so
  the tax mapping has nothing to do there unless another module changes the fiscal
  position.
- **Sales orders are checked less strictly.** On confirmation the module checks
  only that the invoice address is not a brand. It does not check that the address
  belongs to the group of the customer, and it does not detect a brand-of-a-brand
  chain: the only member is written to the invoice address even if it is a brand
  itself. The invoice created from such an order is caught by the posting check.
- **Form hints work in forms only.** Records created by import, API or copying get
  no hint. Invoices, bills and orders are still caught on posting or confirmation;
  payments are not checked anywhere else.
- **Not every document type is covered.** Receipts and journal entries are not
  checked on posting. The partner hint on `account.move` works for any move type,
  journal entries included.
- **A changed total stops posting.** If the legal entity has a fiscal position that
  changes the taxes, the document is not posted and not changed. Set the partner by
  hand and check the amounts.
- **One refusal stops the whole batch.** When several documents are posted or
  confirmed together, an error on one of them cancels the operation for all.
- **A legal entity belongs to one brand.** «Company group» in the OCA module is a
  single link. Several brands for one payer need an extension, see Usage.
- **Messages are in Russian.** Warnings, errors and chatter notes are Russian
  strings in the code; no translation files are shipped.

## Tests

`tests/test_post_substitution.py` holds 8 tests, all on posting of invoices:

- a customer invoice on a brand with one member is posted, the partner is the
  member, the total is the same;
- the account of the payment term line is the receivable account of the member,
  while before posting it was not;
- the substitution is recorded in the chatter;
- the check works through `_post` as well as through `action_post`;
- a vendor bill is moved in the same way and gets the payable account of the
  member;
- a brand with two members blocks posting, the draft is untouched;
- a brand whose only member is a brand itself blocks posting;
- an ordinary partner is posted without any change.

Form hints, sales orders, purchase orders, payments and the refusal on a changed
total are not covered by automated tests yet.

The tests need neither demo data nor a chart of accounts. `tests/common.py` creates
what is missing and only that: receivable, payable, income and expense accounts and
the default account properties when the company has none, plus fresh sale and
purchase journals. The suite passes on a clean Odoo 16 Community database with the
OCA module in the addons path:

```
odoo -d <database> -i alphapi_brand_payer_guard --test-enable \
    --test-tags /alphapi_brand_payer_guard --stop-after-init
```

## License and support

AGPL-3, because the module extends the OCA module `base_partner_company_group`,
which is licensed under AGPL-3. Provided as is.
Questions and bug reports are welcome in the repository Issues.

Author: Alfa Pi, [alfapi.ru](https://alfapi.ru).
