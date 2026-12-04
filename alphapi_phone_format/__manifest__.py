# -*- coding: utf-8 -*-
# Copyright 2026 Sergey Pozdnyak (Альфа π)
# License LGPL-3.
{
    "name": "Russian Phone Format and Area Code Directory",
    "summary": "Formats contact phone numbers as +7 (code) number, "
               "with the real length of the Russian area code",
    "description": """
Russian Phone Format and Area Code Directory
============================================

Why
---
A Russian area code is 3, 4 or 5 digits long; the subscriber number takes the
rest of the ten national digits. The phonenumbers library, which Odoo uses to
format numbers, groups every Russian number as 3-3-2-2 and does not show
where the area code ends.

What it does
------------
* Formats a Russian number as "+7 (code) number". The code is the longest
  match in the directory of area codes that the module ships and that can be
  edited in the interface.
* Keeps this format in the contact form: the standard onchange of the Phone
  and Mobile fields calls res.partner._phone_format, and the module extends
  it for the INTERNATIONAL format. E164 calls go to the core unchanged.
* A number without a country code is parsed in the country of the contact and
  then as a Russian one. Numbers of other countries get the international
  format of the phonenumbers library.
* Normalizes existing contacts in bulk. A wizard calculates the proposed
  changes without writing anything, the user unticks the lines that must not
  be written and applies the rest. An applied run can be rolled back. The
  whole database is processed in the background by a scheduled action.

What it does not do
-------------------
* It does not change a number written through the ORM, an import or the API:
  only the form and the wizard format numbers.
* It does not format a field that holds several numbers, letters, an invalid
  number or a Russian number whose code is not in the directory: the wizard
  skips it, the form leaves it to the standard formatting.
* It does not guess the country of a number that has no country code.

See README.md for details and limitations.
""",
    "version": "16.0.6.2.0",
    "author": "Альфа π (Sergey Pozdnyak)",
    "website": "https://alfapi.ru",
    "maintainer": "tech@alfapi.ru",
    "license": "LGPL-3",
    "category": "Contacts",
    "depends": ["base", "contacts", "phone_validation"],
    "external_dependencies": {"python": ["phonenumbers"]},
    "data": [
        "security/ir.model.access.csv",
        "views/phone_area_code_views.xml",
        "views/phone_format_run_views.xml",
        "wizard/phone_normalize_wizard_views.xml",
        "views/menus.xml",
        "data/ir_cron.xml",
        "data/actions.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
    "auto_install": False,
}
