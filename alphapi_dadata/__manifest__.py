# -*- coding: utf-8 -*-
{
    "name": "DaData Company Lookup",
    "summary": "Developer helper for the DaData API: Russian company lookup "
               "by tax ID (INN) and suggestions by name",
    "description": """
DaData Company Lookup
=====================

DaData (dadata.ru) is a Russian data service. Its API returns the state registry
record of a company or an individual entrepreneur by INN, the Russian taxpayer
identification number. This module is a small library for other addons: it has
no views, no menus and no stored records.

Model ``alphapi.dadata`` (AbstractModel):

- ``find_party(inn, kpp=None, branch_type="MAIN", party_type=None)``: a legal
  entity or an individual entrepreneur by INN (``findById/party``). Returns a
  flat dictionary built by ``slim()``, or ``None`` when nothing is found.
- ``suggest_party(name, count=5, status=None, locations=None, party_type=None)``:
  suggestions by name (``suggest/party``), a list of ``slim()`` dictionaries.

Configuration
-------------
The API key is stored in the system parameter ``alphapi_dadata.token``
(Settings → Technical → System Parameters). It is never kept in the module
files. While the key is not set, every call raises ``DadataError`` and no
request is sent.

Errors
------
``DadataError`` (a ``UserError``): no key, key rejected, network failure,
timeout, unexpected answer. ``DadataLimit`` (a ``DadataError``): HTTP 402, 403
or 429, the daily quota is used up or the key is blocked. One call is one HTTP
request: no retries, no pauses, no cache. Only internal users
(``base.group_user``) may call the methods; anyone else gets ``AccessError``.

The keys of the ``slim()`` dictionary and the way to mock the helper in the
tests of dependent addons are described in README.md.
""",
    "version": "16.0.1.0.0",
    "author": "Альфа π (Sergey Pozdnyak)",
    "website": "https://alfapi.ru",
    "maintainer": "tech@alfapi.ru",
    "license": "LGPL-3",
    "category": "Tools",
    "depends": ["base"],
    "external_dependencies": {"python": ["requests"]},
    "data": [
        "data/config_params.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
