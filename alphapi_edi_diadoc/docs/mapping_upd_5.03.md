# Mapping: Odoo invoice ↔ UPD 5.03

FNS format 5.03 (order No. ЕД-7-26/970@ as amended by No. ЕД-7-26/1032@).
File encoding: `windows-1251`.

## Outgoing: customer invoice → UPD (function `СЧФДОП`)

Root: `<Файл ИдФайл ВерсФорм="5.03" ВерсПрог="alphapi_edi_diadoc ...">`
→ `<Документ КНД="1115131" Функция="СЧФДОП" ...>`.

«KPP» below means the value found by the rule from the README: an existing `iec` or
`kpp` field, otherwise the module's own `x_edi_kpp`.

| XML element / attribute | Source in Odoo | Note |
|---|---|---|
| `Файл/@ИдФайл` | generated | equals the file name without `.xml` (a Diadoc requirement) |
| `Документ/@ДатаИнфПр`, `@ВремИнфПр` | current date and time | the moment the file is built |
| `Документ/@НаимЭконСубСост` | `company.partner_id.name`, `vat`, KPP | «Name, ИНН/КПП …/…» |
| `СвСчФакт/@НомерДок` | `account.move.name` | invoice number |
| `СвСчФакт/@ДатаДок` | `account.move.invoice_date` | format `ДД.ММ.ГГГГ` |
| `СвСчФакт/СвПРД` | `account.move._edi_upd_advance_payments()` | line 5: advances only |
| `СвПрод/@ОКПО` | `company.okpo`, if the field exists | optional |
| `СвПрод/ИдСв/СвЮЛУч/@НаимОрг` | `company.partner_id.name` | |
| `СвПрод/…/@ИННЮЛ`, `@КПП` | `company.vat`, KPP | |
| `СвПрод/Адрес/АдрИнф/@АдрТекст` | company zip, state, city, street | free text |
| `СвПокуп/…` | `move.commercial_partner_id` | `vat`, KPP, name, address. A 12-digit INN means an individual entrepreneur: branch `СвИП` (`@ИННФЛ` and `ФИО` from the card name «ИП Фамилия Имя Отчество», no KPP) instead of `СвЮЛУч` |
| `ДенИзм/@КодОКВ`, `@НаимОКВ` | `move.currency_id` | RUB only (643) |
| `ДопСвФХЖ1/@ИдГосКон` | `_gov_contract_ident(move)` | line 8, empty by default |
| `ТаблСчФакт/СведТов` (lines) | `invoice_line_ids` with `display_type='product'` | tax, section and note lines are dropped |
| `СведТов/@НаимТов` | `line.name` | |
| `СведТов/@СтТовБезНДС` | `line.price_subtotal` | net amount of the line |
| `СведТов/@СтТовУчНал` | `line.price_total` | with VAT |
| `СведТов/@НалСт` | rate from `line.tax_ids` | «0%», «5%», «7%», «10%», «18%», «20%», «22%», otherwise «без НДС» |
| `СведТов/@ОКЕИ_Тов`, `@КолТов`, `@ЦенаТов`, `@НаимЕдИзм` | `uom.x_okei_code`, `quantity`, net price | **goods only** (when OKEI is set); left out for services |
| `СведТов/Акциз/БезАкциз` | constant | «без акциза» |
| `СведТов/СумНал/СумНал` | `price_total − price_subtotal` | VAT of the line; for «без НДС» → `СумНал/БезНДС` |
| `ВсегоОпл/@СтТовБезНДСВсего` | `move.amount_untaxed` | |
| `ВсегоОпл/@СтТовУчНалВсего` | `move.amount_total` | |
| `ВсегоОпл/СумНалВсего/СумНал` | `move.amount_tax` | |
| `СвПродПер/СвПер/@СодОпер`, `@ВидОпер` | module settings | operation content and type |
| `СвПродПер/СвПер/@ДатаПер` | `move.invoice_date` | |
| `СвПер/ОснПер/@РеквНаимДок`, `@РеквНомерДок`, `@РеквДатаДок` | `x_edi_basis_doc_name`, `_number`, `_date` on the invoice | transfer basis; all three or none (`БезДокОснПер`) |
| `СвПер/СвЛицПер/РабОргПрод/@Должность` + `ФИО` | signer (see README) | employee of the seller, without personal INN |
| `Подписант/@Должн`, `@СпосПодтПолном`, `ФИО` | signer + `x_edi_signer_auth_mode` | |

### Signer source

Priority: ① the signer chosen in the wizard → ② `res.company.x_edi_signer_partner_id`
with a position → ③ an authorised person from the `res.company.authorized.person`
model, if the database has it → ④ otherwise an error. The name is split from the
contact name «Фамилия Имя [Отчество]»; the patronymic is optional.

### Format constants (in code)

`ВерсФорм=5.03`, `КНД=1115131`, `Функция=СЧФДОП`, `НаимДокОпр`, `ПоФактХЖ`, OKV
currency codes, text values of VAT rates.
XSD: `data/schemas/ON_NSCHFDOPPR_1_997_01_05_03_05.xsd`.

## Incoming: UPD 5.03 → vendor bill (`in_invoice`)

Code: `models/edi_diadoc_parser.py`, `wizard/edi_diadoc_import_wizard.py`.
The same root `<Файл ВерсФорм="5.03">` → `<Документ Функция="…">` is read, but the
functions **СЧФДОП**, **ДОП** and **СЧФ** are all accepted; 5.01 and 5.02 are
rejected with a clear message.

| Source in XML | Target | Note |
|---|---|---|
| `Файл/@ИдФайл` | `account.move.edi_upd_file_id` | key of the exact duplicate check |
| `Файл/@ВерсФорм` | check only | only «5.03» is accepted |
| `Документ/@Функция` | text in `account.move.narration` | kept as is |
| `СвСчФакт/@НомерДок`, `@ДатаДок` | `account.move.ref` = «УПД №{number} от {ISO date} (Диадок)»; `invoice_date` | |
| `СвПрод/ИдСв/СвЮЛУч/@ИННЮЛ`, `@КПП` | lookup of `res.partner` (`vat` = INN, `is_company`; several found → narrowed by KPP) | not found, or several and KPP does not help → the file is not imported |
| `СвПрод/ИдСв/СвИП/@ИННФЛ` + `ФИО` | vendor is an entrepreneur: the same lookup by 12-digit `vat` | no KPP. `СвФЛУч` and `СвИнНеУч` are out of scope; the error names the branch |
| `СвПокуп/ИдСв/СвЮЛУч/@ИННЮЛ` (or `СвИП/@ИННФЛ`) | compared with `env.company.vat` | mismatch → «the document is not addressed to us» |
| `ТаблСчФакт/СведТов` (lines) | `account.move.invoice_line_ids` | one to one |
| `СведТов/@НаимТов` | `line.name` | also the input for the import rule lookup |
| `СведТов/@КолТов` | `line.quantity` | no attribute (a service) → `1.0` |
| `СведТов/@СтТовУчНал` | `line.price_unit` = amount / quantity | price with VAT, because no tax is set on the line |
| none | `line.tax_ids` = empty | `НалСт` from the file is not converted into taxes |
| import rule, or no rule | `line.product_id`, or `line.account_id` = the account for lines without a rule | see `edi.diadoc.import.rule` |
| `ВсегоОпл/@СтТовУчНалВсего` | compared with `move.amount_total` after creation | a difference larger than line rounding → the draft is removed, the error goes to the summary |

### Duplicate check

1. **Exact**: `account.move.edi_upd_file_id == Файл/@ИдФайл`.
2. **Heuristic**: an `in_invoice` or `in_refund` of the same vendor
   (`commercial_partner_id`) with the same document date whose `ref` contains the
   UPD number. This also catches bills entered by hand earlier.

### Totals: two levels

- **In the parser** (`edi.diadoc.parser.parse_upd_xml`): the sum of `СтТовУчНал`
  over all lines must equal `ВсегоОпл/@СтТовУчНалВсего` within rounding, otherwise
  the file is rejected before any draft is created.
- **After the draft is created** (`wizard._create_move`): `move.amount_total` is
  compared with the same total again, after Odoo's own rounding.

### XSD on import

For outgoing files an invalid XML is never returned. On import a mismatch with the
FNS schema is a **warning**, not a blocker: files from different vendors and EDI
operators sometimes contain deviations that Diadoc itself lets through.
