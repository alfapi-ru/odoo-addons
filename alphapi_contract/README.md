# Contract registry (Odoo 16)

Odoo 16 Community has no place to keep the contract itself: its number, the
counterparty's number, the signed scan, the addenda and how much of it has been
invoiced and paid. This module adds a registry of contracts with customers
(outgoing) and vendors (incoming), numbers them by a configurable mask and links
them to sales orders, purchase orders, invoices, vendor bills, payments and events.

Field labels, menus and messages are in Russian. Numbering, addenda, amounts and
links are not specific to any country. One part is Russian: the government
contract identifier for line 8 of the tax invoice («счёт-фактура») and of the UPD.

## What it adds

| Where | What | Purpose |
|---|---|---|
| Model `alphapi.contract` «Договор» | Registry record with chatter and activities; kanban, list, activity and form views | One contract or one addendum |
| Model `alphapi.contract.type` «Вид договора» | Name, code, number mask, direction, number preview | Builds the contract number |
| Wizard `alphapi.contract.legend.settings` | Five text fields | Labels of the five document states |
| `sale.order`, `purchase.order`, `account.move`, `account.payment`, `event.event` | Field `contract_id` «Договор» on the form | Link of the document to a contract |
| `account.move` | Field `gov_contract_ident` «Идентификатор госконтракта»: computed, not stored | Text for line 8 of the tax invoice and UPD |
| `sale.order`, `purchase.order` | Override of `_prepare_invoice` | Carries the contract from the order to the invoice or bill |
| `account.payment.register` | Overrides of `_create_payment_vals_from_wizard` and `_create_payment_vals_from_batch` | Carries the contract from the paid documents to the payment |
| `ir.sequence` | `alphapi.contract.out` and `alphapi.contract.in`: no gap, yearly date ranges, no company | Counters of the two directions |
| Data | Five example contract types (codes «П», «К», «Р», «Л», «А»), loaded once | A starting point for your own types |

Menus:

| Menu | Opens | Group |
|---|---|---|
| «Договоры» → «Исходящие» | Outgoing contracts | `sales_team.group_sale_salesman` |
| «Договоры» → «Входящие» | Incoming contracts | `purchase.group_purchase_user` |
| «Договоры» → «Настройка» → «Виды договоров» | Contract types | `sales_team.group_sale_manager` |
| «Договоры» → «Настройка» → «Значения цветов» | Labels of the document states | `sales_team.group_sale_manager` |
| Sales → «Договоры (исходящие)» | Outgoing contracts | `sales_team.group_sale_salesman` |
| Purchase → «Договоры (входящие)» | Incoming contracts | `purchase.group_purchase_user` |
| Accounting → Customers → «Договоры» | Outgoing contracts | `account.group_account_invoice` |

## Installation

1. Put the `alphapi_contract` folder into your addons path.
2. Update the apps list and install the module. Dependencies: `base`, `mail`,
   `sale`, `purchase`, `account`, `event`, `project`. No extra Python packages.

`project` is needed for the coloured state dot: the views use the widgets
`status_with_color` and `project_state_selection` of that app.

## Configuration

### Number mask

«Договоры» → «Настройка» → «Виды договоров». A contract type has:

- «Код в номере»: a short code that goes into the number, for example «П»;
- «Шаблон номера»: the mask. Placeholders: `{n}` is the counter, `{code}` the
  code of the type, `{mm}` the month, `{yyyy}` or `{yy}` the year. The default
  `{n}-{code}-{mm}-{yyyy}` gives «110-П-08-2026». Month and year are those of the
  day the contract is created, not of the signing date;
- «Где доступен»: outgoing, incoming or both registries;
- «Пример номера»: what a number created today would look like. An unknown
  placeholder shows a warning here and stops the creation of a contract.

A contract without a type gets the default mask with an empty code: «110-08-2026».

The counter `{n}` is one per direction and per calendar year: sequences
`alphapi.contract.out` and `alphapi.contract.in` (Settings → Technical →
Sequences). They are shared by all companies of the database.

### Access

| Group | Contracts | Contract types |
|---|---|---|
| Sales: User (`sales_team.group_sale_salesman`) | read, write, create | read |
| Purchase: User (`purchase.group_purchase_user`) | read, write, create | read |
| Billing (`account.group_account_invoice`) | read, write | read |
| Sales: Administrator (`sales_team.group_sale_manager`) | as a sales user | read, write, create; state labels |
| Settings (`base.group_system`) | everything, deletion included | everything |

There are no record rules: a user who can read contracts sees both directions
and all companies. The direction is separated by menus only.

### State labels

«Договоры» → «Настройка» → «Значения цветов» renames the five document states.
The labels are stored in system parameters `alphapi_contract.status_<key>` and
replace the standard ones in the selection of the field «Состояние».

## Usage

1. Open «Договоры» → «Исходящие» (or «Входящие») and create a record. Choose
   «Вид договора» and «Контрагент». After saving, «Номер» is filled by the mask.
2. Correct the number by hand if needed. A number that already exists in the same
   direction is refused. A manual number that is ahead of the counter moves the
   counter of its year up, so the next automatic number does not repeat it.
   Gaps are allowed.
3. For an incoming contract, or when the customer numbers the contract, fill
   «№ контрагента» and «Дата контрагента».
4. Fill «Сумма договора». For a framework contract tick «Рамочный (сумма не
   фиксирована)»: the payment status is then counted from the invoiced amount.
5. Attach «Проект договора». Move the contract with the buttons «На согласование»,
   «Подписан», «Расторгнут», «Вернуть в черновик». «Подписан» sets «Дата
   подписания» to today if it is empty. A contract is in force from signing until
   it is terminated: there are no validity dates and no expired status.
6. Attach «Скан подписанного». The dot «Состояние» changes by itself: «В работе»
   (draft), «Не подписан» (in negotiation), «Нет оригинала» (signed, no scan),
   «Действует» (signed, scan attached), «Не действует» (terminated). It can be
   set by hand, for example for a contract signed electronically; a manual value
   is kept until the status or the scan changes.
7. Addenda: tab «Допсоглашения» on the main contract, or the field «Основной
   договор» on a new record. In the form an addendum takes the direction,
   counterparty, brand, currency and type from the main contract. Only a main
   contract is offered as «Основной договор», so an addendum has no addenda of
   its own.
8. Link documents: field «Договор» on a sales order, purchase order, invoice,
   vendor bill, payment and event. An invoice created from a sales order and a bill
   created from a purchase order take the contract from the order. A payment
   created with Register Payment takes the contract of the paid documents when
   they all have the same one. A payment can also be linked by hand: this is how
   an advance without an invoice is counted.
9. Read the amounts on the contract: «Сумма с допсоглашениями», «Выставлено»,
   «Оплачено», «Остаток» and the badge «Оплата» («Не оплачен», «Частично»,
   «Оплачен», «Переплата»). The smart buttons «Заказы» or «Закупки», «Счета»,
   «Платежи», «События» and «Допсоглашения» open the linked documents of the
   contract and its addenda. A button whose model the user cannot read shows 0.
   «События» shows the event of the contract, the events that point back to it
   through the field «Договор» of the event, and the events of the linked sales
   orders: through the field `event_id` of the order when the database has one,
   otherwise through the lines of the order (module `event_sale`).

How the amounts are counted:

- «Выставлено»: totals of posted invoices (for an incoming contract, vendor bills)
  linked to the contract or its addenda; credit notes are subtracted.
- «Оплачено»: the paid part of those invoices (total minus amount due), plus
  posted payments linked to the contract that are not reconciled with them. The
  rights of the user are not raised: a user who cannot read invoices gets no
  invoiced and paid amounts, and a user who cannot read payments (for example a
  sales or purchase user without the billing group) gets no advances in
  «Оплачено». Invoiced and paid by invoices stay exact for whoever can read invoices.
- «Остаток»: «Сумма с допсоглашениями» minus «Оплачено»; for a framework contract,
  «Выставлено» minus «Оплачено».

The registry opens as a kanban grouped by the month taken from the number, with
filters by document state, payment status, year, drafts and addenda.

## Government contract identifier and the UPD export

Some customers require line 8 of the tax invoice and of the UPD, the identifier
of the government contract, to be filled.

1. On the contract, fill «№ контрагента» and, if known, «Дата контрагента», then
   tick «Госконтракт».
2. The identifier is «<№ контрагента> от <ДД.ММ.ГГГГ>». The date is «Дата
   контрагента», otherwise «Дата подписания», otherwise the number alone. Spaces
   inside the number are collapsed. The registry number of the contract is never
   used.
3. The flag is refused without «№ контрагента» and when the identifier is not 20
   to 25 characters long: this is the limit of the attribute `ИдГосКон` in the FNS
   format 5.03.
4. An invoice linked to such a contract shows «Идентификатор госконтракта»
   (`account.move.gov_contract_ident`). The field is not stored: a change on the
   contract is visible at once. It is empty without the flag and without a contract.

The module only provides the value. It contains no printed forms and does not
depend on an EDI module. To write the identifier into the UPD XML built by
[`alphapi_edi_diadoc`](../alphapi_edi_diadoc/), connect the field to the extension
point of its builder in a small module of your own that depends on both:

```python
from odoo import models


class EdiDiadocBuilder(models.AbstractModel):
    _inherit = "edi.diadoc.builder"

    def _gov_contract_ident(self, move):
        ident = super()._gov_contract_ident(move)
        return ident or (move.gov_contract_ident or "")
```

The builder checks the same 20 to 25 characters and stops the export otherwise.
A printed form can read the same field, so paper and XML show one value.

## Limits

- Amounts are added as they are, without currency conversion. Keep the contract,
  its invoices and its payments in one currency.
- The amounts and the payment status are not stored. The filters «Не оплачен» and
  «Переплата» compute the status for every contract of the registry, so they slow
  down as the registry grows.
- The server checks that the direction of the contract matches the document for
  invoices, bills and payments. On sales and purchase orders only the field domain
  restricts the choice.
- «Контрагент» is required for every status except draft in the form only, not on
  the server.
- «Бренд» works with partner groups from the OCA module
  `base_partner_company_group` (fields `company_group_id` and
  `company_group_member_ids`), which is not a dependency. Without it (or another
  module that provides brands) the field is hidden everywhere in the form, and the
  kanban shows no brand. The list view keeps an empty «Бренд» column, which you can
  switch off in the column menu. With the module, a brand is offered from the
  brands of the chosen counterparty; with no counterparty chosen, any brand is
  offered, and the list of them is built on the server, so on a database with
  thousands of brands the form loads a long list of ids.
- The manifest keys `icon_class` and `icon_color` and the method
  `_setup_sidebar_icon` serve a third-party backend theme. Plain Odoo ignores them.
- No printed contract forms and no contract templates.

## Tests

`tests/test_gov_contract_ident.py` covers the government contract identifier on
the invoice: number with the counterparty's date, fallback to the signing date,
the number alone, whitespace, an empty value without the flag or without a
contract, the two refusals on the contract form, and the immediate effect of a
change on the contract.

The tests pass on a clean Odoo 16 Community database, where there is no chart of
accounts and no journals: `tests/common.py` creates a sales journal when the
company has none and leaves an existing setup alone. The test invoices stay in
draft. The tests do not need `alphapi_edi_diadoc`.

`tests/test_registry.py` runs as ordinary users, not as the administrator: a sales
user and a purchase user create, save and reopen a contract in the form and read
the counters, amounts and payment status; a billing user sees the payment of a
posted invoice; the events of the linked orders are taken from the order or from
its lines, whichever the database has; the field «Бренд» follows the brand
mechanism of the database; numbers are consecutive and a repeated number is
refused.

The transfer of the contract between documents is not covered by automated tests
yet.

Run: `--test-enable --test-tags /alphapi_contract` (the tests are `post_install`).

## License and support

LGPL-3, the same license as Odoo Community. Provided as is.
Questions and bug reports are welcome in the repository Issues.

Author: Alfa Pi, [alfapi.ru](https://alfapi.ru).
