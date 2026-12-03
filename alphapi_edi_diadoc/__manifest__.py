# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak) <tech@alfapi.ru>
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl-3.0).
{
    "name": "Kontur.Diadoc EDI: UPD 5.03 Export and Import",
    "summary": "Russian universal transfer document (UPD) in FNS XML format 5.03: "
               "export from customer invoices, import into draft vendor bills, "
               "offline XSD validation",
    "description": """
Kontur.Diadoc EDI: UPD in FNS format 5.03
=========================================

Outgoing: builds the formalised XML of the universal transfer document («УПД»,
function СЧФДОП) from a posted customer invoice in FNS format 5.03 (order
No. ЕД-7-26/970@ as amended by No. ЕД-7-26/1032@), validates it offline against
the official XSD and returns the file for upload to the Kontur.Diadoc web
interface, where it is signed and the recipient is chosen.

Incoming: UPD 5.03 files from vendors (functions СЧФДОП, ДОП, СЧФ) are parsed
into draft vendor bills, by the wizard «Импорт УПД из Диадока» or by the standard
Upload button on the vendor bills list. Lines are assigned to products by a
keyword rule list; a line with no rule goes to a default account. The result is
always a draft: posting is done by a person after checking.

No Diadoc API and no electronic signature in the code.

Supported: RUB; VAT rates 0, 5, 7, 10, 18, 20, 22 % and «без НДС»; goods (OKEI
code from the unit of measure) and services; buyers and vendors that are legal
entities or individual entrepreneurs.

Tax registration code (KPP)
---------------------------
Odoo Community has no KPP field. If another localisation module provides one
(``iec`` or ``kpp``), the module reads that field. Otherwise it uses its own
partner field ``x_edi_kpp``, shown and read only when no other KPP field exists.
A legal entity with an empty KPP stops the export with a message that says whose
KPP is missing.

Transfer basis (column 8, element ОснПер)
-----------------------------------------
A customer invoice gets three fields for the basis document: name, number and
date. With the Sales app installed they are filled from the sales order behind
the invoice; they can be edited by hand. All three empty means «no basis
document» (БезДокОснПер); partly filled stops the export with a hint.

Line 5, payment documents (element СвПРД)
-----------------------------------------
Filled only for advances: incoming payments reconciled with the invoice and
dated no later than the invoice. The selection is one method,
account.move._edi_upd_advance_payments(), which a printed form can call too, so
that paper and XML do not differ. The number is the payment field «№ платёжного
поручения плательщика»; when it is empty the attribute is left out.

Line 8, government contract identifier (ДопСвФХЖ1/@ИдГосКон)
------------------------------------------------------------
The module has no source for the identifier: a descendant supplies it through
the extension point edi.diadoc.builder._gov_contract_ident(move). The XSD allows
20 to 25 characters; a value outside this range stops the export.
""",
    "version": "16.0.3.7.0",
    "author": "Альфа π (Sergey Pozdnyak)",
    "website": "https://alfapi.ru",
    "maintainer": "tech@alfapi.ru",
    "license": "LGPL-3",
    "category": "Accounting/Localizations/EDI",
    "depends": ["account", "account_edi"],
    "external_dependencies": {"python": ["lxml"]},
    "data": [
        "security/edi_diadoc_groups.xml",
        "security/ir.model.access.csv",
        "data/edi_diadoc_okei_data.xml",
        "wizard/edi_diadoc_export_wizard_views.xml",
        "wizard/edi_diadoc_import_wizard_views.xml",
        "views/res_config_settings_views.xml",
        "views/account_move_views.xml",
        "views/account_payment_views.xml",
        "views/res_partner_views.xml",
        "views/uom_views.xml",
        "views/edi_diadoc_import_rule_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
