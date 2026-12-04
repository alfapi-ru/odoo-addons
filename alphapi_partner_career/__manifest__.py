# -*- coding: utf-8 -*-
{
    "name": "Contact Career Chain",
    "summary": "One contact card per workplace: the cards of a person who changed "
               "jobs are linked into a career chain",
    "description": """
Contact Career Chain
====================

When a person changes jobs, standard Odoo leaves two ways. The contact card is
edited in place, and every past document that refers to it now shows the new
company and job position. Or a second card is created by hand, and nothing
links it to the first one.

The module keeps one card per workplace and links all cards of one person into
a career chain.

* Fields on the contact: the root card of the chain (``career_root_id``), the
  employment start and end dates, and a computed number of cards in the chain.
* Action «Сменить место работы» in the Action menu of contacts: copies the
  card, makes the copy the current card with today as the start date, archives
  the previous card with the end date and the «Уволен» tag, and opens the new
  card so that the new company and position can be entered.
* Smart button «Карьера» on the contact form: all cards of the chain, the
  archived ones included.
* Wizard «Связать как карьеру (смена работы)» and the method
  ``res.partner._career_link_existing``: link cards that already exist into one
  chain, keep one of them active and archive the others. Nothing is created,
  merged or deleted.
* Override of ``copy_data`` on ``res.partner``: adds ``facsimile_internal=False``
  to the copy defaults when the model has such a field. A binary field of that
  name exists in a third-party Odoo build and is readable by administrators only,
  which made Duplicate fail there for every other user.

The id of the «Уволен» tag is read from the system parameter
``alphapi_partner_career.fired_category_id``. If the parameter is not set or
points to a missing tag, the module finds the tag «Уволен» or creates it and
stores its id in the parameter.

Field labels, messages and help texts are in Russian.
""",
    "version": "16.0.2.2.0",
    "author": "Альфа π (Sergey Pozdnyak)",
    "website": "https://alfapi.ru",
    "maintainer": "tech@alfapi.ru",
    "license": "LGPL-3",
    "category": "Contacts",
    "depends": [
        "base",
        "contacts",
    ],
    "data": [
        "security/ir.model.access.csv",
        "data/partner_career_actions.xml",
        "views/res_partner_career_views.xml",
        "wizard/career_merge_wizard_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
