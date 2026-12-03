# Kontur.Diadoc EDI: UPD 5.03 export and import (Odoo 16)

Russian companies exchange invoices electronically as XML files in a format fixed by
the Federal Tax Service (FNS). The main document is the UPD, the universal transfer
document («УПД»): an invoice and a delivery act in one file. This module covers both
directions for format version **5.03**:

- **Outgoing.** Builds the UPD XML (function `СЧФДОП`) from a posted customer
  invoice, validates it offline against the official FNS XSD and gives you the file.
- **Incoming.** Reads UPD XML files received from vendors (functions `СЧФДОП`, `ДОП`
  and `СЧФ`) and creates draft vendor bills.

The module does not call the Diadoc API and does not sign anything. You upload the
outgoing file in the Kontur.Diadoc web interface, sign it there with your qualified
electronic signature and choose the recipient; incoming files are downloaded from
Diadoc and loaded into Odoo.

Depends on `account` and `account_edi` only. The user interface is in Russian.

## Limits

- Currency: RUB only.
- Outgoing: buyers are Russian legal entities (10-digit INN) and individual
  entrepreneurs (12-digit INN). VAT rates 0, 5, 7, 10, 18, 20 and 22 %, and
  «без НДС» (no VAT) for anything else.
- Incoming: the line price is taken with VAT included and no tax is set on the bill
  line. This suits a buyer who does not deduct input VAT (for example, on the
  simplified tax system). A VAT payer has to set taxes on the draft by hand.
- Formats 5.01 and 5.02 are rejected on import with a clear message.

## Installation

1. Put the `alphapi_edi_diadoc` folder into your addons path.
2. The Python package `lxml` is required; Odoo already depends on it.
3. Update the apps list and install the module.

## Configuration

Settings → Accounting → «ЭДО Контур.Диадок (УПД 5.03)»:

1. **«Включить ЭДО Контур.Диадок»**: the main switch, off by default.
2. **«Идентификатор ящика ЭДО (Диадок)»**: your Diadoc box identifier, a code like
   `2BM-<INN>-<KPP>-…`. It is shown in the box details in Diadoc and goes into the
   file name and the `ИдФайл` attribute.
3. **«Подписант»** and **«Должность подписанта»**: who signs the document, see below.
4. Default operation content and operation type for the transfer block.
5. **«Счёт для нераспознанных строк входящих УПД»**: the account for incoming lines
   that match no import rule. If it is empty, the module looks for an account with
   code «90.02», then «26». It can be changed per file in the import preview.

### Tax registration code (KPP)

Odoo 16 Community has no KPP field, and a UPD for a legal entity needs one. The
module takes the KPP from one of two places:

1. a field `iec` or `kpp` on the partner or company, if another localisation module
   already provides one. Then only that field is used;
2. otherwise `x_edi_kpp`, the module's own field «КПП (для ЭДО)» on the partner
   form. It is shown and read only when the database has no other KPP field, so
   there is never a duplicate. The format (9 characters) is checked on entry.

For your own company the KPP is taken from the company record, then from its partner.
A legal entity with an empty KPP stops the export with a message that says whose
KPP is missing. An individual entrepreneur has no KPP and does not need one.

### Signer

The signer's name and position are never hard-coded. The source, by priority:

1. the signer chosen in the export wizard for this particular document;
2. the company field «Подписант ЭДО» (`res.company.x_edi_signer_partner_id`) with a
   position. The contact name must be written as «Фамилия Имя [Отчество]»;
3. an authorised person, if the database has the `res.company.authorized.person`
   model from another module: the one linked to the UPD report, or the director.

If none is set, the export stops and tells you where to fill it in.

### Unit codes (OKEI)

For **goods**, set the OKEI code on the unit of measure (field «Код ОКЕИ», for
example 796 for pieces, 166 for kilograms). **Services** need no code: the line is
written without unit and quantity, as is usual for services.

## Outgoing UPD

One entry point: **Action (⚙) → «Сформировать УПД 5.03 (Диадок)»**, available in the
invoice list and inside an open invoice.

- **One invoice.** Open a posted customer invoice, run the action, change the signer
  if needed, press «Сформировать и проверить». If the XSD check passes, download the
  `.xml` file.
- **Several invoices.** Select them in the list and run the action. You get a ZIP
  with one XML per invoice. Invoices of the wrong type or not posted are skipped, and
  the wizard lists the reasons.

The file is encoded in `windows-1251`, as FNS requires. Do not rename it and do not
re-save it in UTF-8: Diadoc checks that the file name matches `ИдФайл`.

Then upload the file to Diadoc, sign and send it. See
[`docs/manual_upload_diadoc.md`](docs/manual_upload_diadoc.md).

### Transfer basis (column 8, element `ОснПер`)

A customer invoice gets three fields for the basis document: name, number and date
(tab «Прочая информация»). When the Sales app is installed, they are filled from
the sales order behind the invoice: the name «Счет на оплату» with the order number
and date. They can be edited by hand, for example when the basis is a contract. All three
empty means «no basis document» (`БезДокОснПер`). Partly filled is not accepted by
the format, so the module stops and says what is missing.

### Line 5: payment documents (element `СвПРД`)

Filled only for advances: incoming payments reconciled with the invoice and dated
no later than the invoice. The number comes from the payment field «№ платёжного
поручения плательщика». If it is empty, the attribute is left out; the internal
payment number is never used instead. The selection is one method,
`account.move._edi_upd_advance_payments()`, so a printed form can call the same
method and show the same payments as the XML.

## Incoming UPD

Incoming files become **draft vendor bills**. The module never posts anything:
checking and confirming is done by a person.

### Two entry points

1. **Wizard «Импорт УПД из Диадока»** (Accounting → Vendors; group
   `alphapi_edi_diadoc.group_edi_diadoc_user`). Two steps:
   - **«Предпросмотр»** parses every file and builds a table with one row per file:
     number, date, vendor, line count, lines without a rule, total, status
     («К импорту», «Пропущен», «Ошибка») and a message. Nothing is written to the
     database. For a row to be imported you can change the account for lines
     without a rule.
   - **«Обновить предпросмотр»** rebuilds the table and keeps the accounts you have
     already set, matching rows by file name.
   - **«Импортировать»** creates a draft for each row marked «К импорту». The
     duplicate check runs again right before creation. One bad file does not stop
     the rest: its row gets «Ошибка» with the reason.

   You can load several XML files at once or one `.zip` with several files inside.

2. **The standard «Upload» button** on the vendor bills list. The module registers
   a decoder with priority 5, ahead of `account_edi`. A file recognised as a UPD
   becomes a filled draft; any other file is passed on to the other decoders.

### Assigning lines to products

Lines are matched by **keywords** in the item name, using the list «Правила импорта
УПД (Диадок)» (Accounting → Configuration): priority, keyword, product. The first
match by priority wins; the search is case-insensitive and looks for a substring. A
line with no match goes to the account for lines without a rule. Rules are not
shipped with the module: you create them after installation.

### Vendor lookup

The vendor is found by INN among companies, then among any contacts with that INN
(the parent company is taken). If several companies share the INN, the KPP from the
file narrows the choice. Not found or still ambiguous: the file is not imported and
the message says why. The module does not create vendors.

### Duplicates

Before creating a draft the module looks for an existing bill:

- **exact**: by the file identifier (`ИдФайл`) stored on a bill created earlier;
- **heuristic**: a bill of the same vendor with the same document date whose
  reference contains the UPD number. This catches bills entered by hand.

A duplicate is skipped and the summary links to the existing bill. Files that match
by vendor, date and amount but differ in number produce a warning only: this may be
the same document in another form (`СЧФ` and its `ДОП`).

### Totals check

After the draft is created, its total is compared with the UPD total. If the
difference is larger than line rounding, the draft is removed and the summary shows
an error; such a document has to be entered by hand.

## Extension points

- `edi.diadoc.builder._build_dop_sv_fhzh(move)`: nodes of `ДопСвФХЖ1`, for example
  line 5b with references to advance invoices.
- `edi.diadoc.builder._gov_contract_ident(move)`: government contract identifier,
  line 8 (`ДопСвФХЖ1/@ИдГосКон`). Empty by default. The XSD allows 20 to 25
  characters; a value outside this range stops the export.
- `edi.diadoc.builder._party_node`, `_subj_name`, `_make_file_id`,
  `_resolve_signer`: reusable when you build other FNS documents on the same parties
  and signer.

## Documentation

- [`docs/mapping_upd_5.03.md`](docs/mapping_upd_5.03.md): the full mapping between
  Odoo fields and XML elements, in both directions.
- [`docs/manual_upload_diadoc.md`](docs/manual_upload_diadoc.md): uploading the file
  to Diadoc step by step.
- XSD schema: `data/schemas/ON_NSCHFDOPPR_1_997_01_05_03_05.xsd` (FNS order
  No. ЕД-7-26/970@ as amended by No. ЕД-7-26/1032@).

## Tests

`tests/` covers the import (parser, duplicates, line assignment, per-file accounts),
the selection of advances for line 5, the government contract identifier and the
KPP sources. The suite passes on a clean Odoo 16 Community database: the tests
create the accounts and journals they need.

## Not done yet

The Diadoc API: fetching incoming documents and sending outgoing ones without the
web interface, and EDI statuses on the invoice.

## License and support

LGPL-3, the same license as Odoo Community. Provided as is.
Questions and bug reports are welcome in the repository Issues.

Author: Alfa Pi, [alfapi.ru](https://alfapi.ru).
