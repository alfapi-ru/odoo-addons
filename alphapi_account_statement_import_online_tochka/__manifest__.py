# Copyright 2026 Альфа π (Sergey Pozdnyak)
# License AGPL-3.
{
    "name": "Online Bank Statements: Tochka Bank",
    "summary": (
        "Tochka Bank (Russia) provider for the OCA Online Bank Statements "
        "framework: pulls at fixed hours of the day and backfills what a failed "
        "run missed"
    ),
    "description": """
Online Bank Statements: Tochka Bank
===================================

Tochka is a Russian bank for small and medium businesses. It gives its
customers an Open Banking API: with a JWT key issued in the online bank, a
program can list the accounts and request an account statement. This module
adds Tochka as a provider to the OCA "Online Bank Statements" framework
(module account_statement_import_online): statement lines of a Tochka account
arrive in the bank journal on a schedule or on demand, without exporting a
file from the online bank.

What it does
------------
* Registers the service "tochka" in the list of online statement providers.
* For each period the framework asks for, orders a statement from the bank,
  waits until it is ready and turns the bank operations into statement lines:
  date, signed amount, label, counterparty name and account, document type,
  raw data.
* Passes the opening and closing balances of the period to the framework.
* Sets the bank's operation identifier as the import ID, so a period pulled
  twice does not duplicate lines.

What it changes in the framework
--------------------------------
Both changes apply to providers of the service "tochka" only.

* Schedule by hours of the day. The framework can only pull every N minutes,
  hours, days or weeks. Here the pulls are set as a list of hours (9, 12, 15,
  18 and 21 by default) in the provider's time zone. With the list empty the
  framework interval is used again.
* Backfill after a failed run. The framework moves the "last successful pull"
  mark forward even when a scheduled pull has failed, so the missed period is
  never requested again. For a scheduled pull the module starts the period
  from the date of the last statement line in the journal minus an overlap
  (2 days by default), but not further back than a limit (30 days by default).

What it adds
------------
Three fields on the provider: run hours, overlap in days, maximum backfill
depth in days. The JWT key is stored in the provider's "password" field and an
optional PEM bundle of trusted root certificates in "certificate_chain".

The user interface and the error messages are in Russian. See README.md for
installation, configuration and limitations.
""",
    "version": "16.0.1.1.0",
    "category": "Accounting",
    "author": "Альфа π (Sergey Pozdnyak)",
    "maintainer": "tech@alfapi.ru",
    "website": "https://alfapi.ru",
    # Модуль — производная работа от AGPL-3 каркаса account_statement_import_online,
    # поэтому лицензия наследуется от него.
    "license": "AGPL-3",
    "depends": [
        "account_statement_import_online",
    ],
    "data": [
        "views/online_bank_statement_provider.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
