# Online Bank Statements: Tochka Bank (Odoo 16)

Tochka («Точка») is a Russian bank for businesses. Its customers can use the bank's
Open Banking API: with a JWT key issued in the online bank, a program lists the
accounts the key can see and requests an account statement. «Online Bank Statements»
is a framework from the Odoo Community Association (OCA), module
`account_statement_import_online`: it pulls bank statements into a bank journal on a
schedule or on demand, splits the requested period into statements, cuts off
duplicates, and leaves the talking to a particular bank to provider modules.

This module is such a provider for Tochka. Statement lines of a Tochka account arrive
in the Odoo bank journal without exporting a file from the online bank. On top of
that, for its own providers the module changes two things in the framework: the
schedule is a list of hours of the day, and a scheduled pull picks up what a failed
run has missed.

The module posts and reconciles nothing: it only brings statement lines. The field
labels, hints and error messages are in Russian.

## How it talks to the bank

Base address: `https://enter.tochka.com/uapi/open-banking/v1.0`. Every request
carries the header `Authorization: Bearer <JWT key>`. One period takes three steps:

1. `GET /accounts`: which accounts the key can see. The journal's account must be
   among them; if it is not, the error lists the accounts that are available.
2. `POST /statements`: order a statement for the period. The bank answers with a
   statement identifier.
3. `GET /accounts/{accountId}/statements/{statementId}`: fetch the statement. While
   the bank reports `Created` or `Processing`, the module asks again: up to
   20 attempts, 3 seconds apart. Any other status except `Ready` stops the pull with
   an error.

The bank identifies an account as `<account number>/<BIC>`. The module builds this
from the journal's bank account:

| Bank account number of the journal | Result |
|---|---|
| already contains `/` | used as is |
| 29 digits (the 20-digit account number and the 9-digit BIC glued together) | split into number and BIC |
| anything else | the digits of the number, then the BIC of the bank set on the bank account; if no bank is set, the BIC of Tochka, `044525104` |

If the bank lists the same account number with another BIC, and only once, the
bank's variant is used.

A bank operation becomes a statement line like this:

| Statement line | Bank field |
|---|---|
| Date | `documentProcessDate` |
| Amount | `Amount.amount` (`amountNat` if absent); `Debit` is negative, `Credit` is positive |
| Label (`payment_ref`) | `#<documentNumber>: <counterparty name> \| <description>`: the name is cut to 50 characters, the description to 200, the whole label to 300 |
| Partner name | `CreditorParty.name` for a debit, `DebtorParty.name` for a credit, cut to 100 characters |
| Account number | `CreditorAccount.identification` or `DebtorAccount.identification` |
| Transaction type | `transactionTypeCode` |
| Import ID | `transactionId`, or `paymentId` if there is none |
| Raw data | the whole operation as JSON |

The bank returns operations from newest to oldest; the lines are sorted by date in
ascending order. `startDateBalance` and `endDateBalance` become the opening and
closing balances of the statement, but only when the bank returned exactly the period
that was requested. Otherwise the balances are left to the framework.

The upper bound of a period is exclusive in the framework and inclusive at the bank;
the module converts it. The end of a period is cut at today, and a period that lies
entirely in the future is not requested at all.

## How it differs from the framework

Both changes apply only to providers with the service `tochka`. Providers of other
services keep the framework behaviour.

### Schedule by hours of the day

The framework repeats a pull every N minutes, hours, days or weeks: after each run it
adds one interval to «Next scheduled pull». This module takes the next run from a
list of hours instead:

- The field «Часы запуска» (`tochka_run_hours`) holds hours of the day, `9,12,15,18,21`
  by default. After a run, «Next scheduled pull» is set to the nearest listed hour
  that is strictly later than the previous value.
- The hours are counted in the time zone of the provider (field «Timezone»). If it is
  empty, the time zone of the current user is taken, then the time zone of the
  company's partner, then UTC.
- Any characters except digits work as separators, repeated hours are merged, and
  values outside 0–23 are dropped with a warning in the server log.
- If the field is empty or holds no valid hour, the framework interval is used as
  before.
- When runs have been missed (the server was down), «Next scheduled pull» is moved to
  the last listed hour that has already passed, so the schedule continues from the
  current moment.
- The schedule column in the list of providers shows the hours («Ежедневно в 09:00,
  12:00, …») instead of the interval.

The framework's scheduled action «Pull Online Bank Statements» runs once an hour, so
a pull starts within the hour that follows a listed hour.

### Backfill after a failed run

When a scheduled pull fails, the framework logs the error, posts a message on the
provider and moves on. It still shifts «Last successful pull» forward, and the next
run starts from that mark, so the missed period is never requested again.

For a scheduled pull this module takes the start of the period from the data instead:

- the earlier of two moments is used: the start the framework asks for, and the date
  of the last statement line in the journal minus «Запас перекрытия, дней»
  (`tochka_overlap_days`, 2 by default);
- the start does not go further back than «Предельная глубина догрузки, дней»
  (`tochka_max_backfill_days`, 30 by default) counted from now; `0` removes the limit;
- the framework then rounds the start down to the beginning of the day, week or month,
  as it always does;
- if the journal has no statement lines yet, the framework period is used unchanged.

Days pulled again create no duplicates: the framework skips lines whose import ID is
already in the database. A manual pull is not affected by these fields: the period is
the one the user has entered.

## What it adds

| Where | What | Purpose |
|---|---|---|
| `online.bank.statement.provider` | selection value `tochka`, «Точка (Tochka)», in the list of services | Makes the provider available on a bank journal |
| `online.bank.statement.provider` | field `tochka_run_hours` (text, default `9,12,15,18,21`) | Hours of the day at which the scheduled pull runs |
| `online.bank.statement.provider` | field `tochka_overlap_days` (integer, default `2`) | How many days before the last loaded line a scheduled pull starts |
| `online.bank.statement.provider` | field `tochka_max_backfill_days` (integer, default `30`) | How far back one scheduled pull may go; `0` means no limit |
| Provider form | group «Точка», shown when the service is `tochka` | The three fields above and two framework fields: `password` labelled «JWT-ключ» and `certificate_chain` labelled «Корневой сертификат» |

The module adds no models, menus, access rights, scheduled actions or system
parameters. The request timeout (60 seconds), the polling limits and the cut lengths
are constants in the code.

## Installation

1. Put the OCA module `account_statement_import_online` (branch 16.0) into your addons
   path. It lives in the OCA repository
   [bank-statement-import](https://github.com/OCA/bank-statement-import) and depends on
   `account_statement_import_base` from the same repository, which in turn depends on
   `account_statement_base` (its manifest points to the OCA repository
   [account-reconcile](https://github.com/OCA/account-reconcile)).
2. Put the `alphapi_account_statement_import_online_tochka` folder into your addons path.
3. Update the apps list and install the module.

The Python package `requests` is required; Odoo already depends on it. The Odoo server
needs outgoing HTTPS access to `enter.tochka.com`.

## Configuration

1. **Get a JWT key.** It is issued in the Tochka online bank: «Настройки → Интеграции →
   Сгенерировать JWT-ключ». The key needs the permissions to read accounts and
   statements (`ReadAccounts`, `ReadStatements`).
2. **Set the bank account on the journal.** Open the bank journal and fill in its bank
   account with the account number at Tochka. The BIC is added by the module, see the
   table above.
3. **Create the provider.** On the journal choose the bank feed «Online (OCA)» and the
   provider «Точка (Tochka)», or go to Invoicing → Configuration → Online Bank
   Statement Providers and create one for the journal. The framework requires the
   user to belong to the group «Show Full Accounting Features».
4. **Fill in the group «Точка» on the provider form:**
   - «JWT-ключ»: the key from step 1. It is stored in the provider's `password`
     field, not in the code and not in a system parameter;
   - «Корневой сертификат» (optional): trusted root certificates in PEM format. The
     bank's certificate is issued by a Russian certificate authority («Russian Trusted
     Sub CA» of the Ministry of Digital Development) that a typical Linux server does
     not trust. Either install the root certificate on the server and leave the field
     empty, or paste the PEM text here: the module writes it to a temporary file for
     the time of the requests and deletes the file afterwards;
   - «Часы запуска», «Запас перекрытия, дней», «Предельная глубина догрузки, дней»:
     see above. The defaults work without changes.
5. **Set the framework fields:** «Timezone» (the hours of the schedule are counted in
   it) and «Transactions interval to obtain» (day, week or month). The framework
   orders one statement from the bank per such interval.

## How to check that it works

1. Open the provider and press «Pull Online Bank Statement», enter a period in the
   past and confirm. The journal gets statements with lines for that period. Pull the
   same period again: no new lines appear.
2. In the list of providers the schedule column shows «Ежедневно в 09:00, 12:00, …»,
   and «Next scheduled pull» on the provider form holds the nearest listed hour.
3. An error of a manual pull is shown on the screen right away. The text says what
   happened and what to do: a rejected key, an account the key cannot see, a
   certificate that cannot be verified, a statement that was not ready in time. An
   error of a scheduled pull is posted by the framework in the chatter of the provider.
4. The server log has lines that start with «Точка:»: the ordered statement, the
   number of operations received, a shifted or limited start of the period. The
   module does not write the JWT key to the log or to error messages.

## Limitations

- **One account per provider.** The framework allows one provider per journal, and a
  journal has one bank account. A second account needs a second journal and provider.
- **No currency conversion.** The amount is taken as the bank gives it. If the
  currency of the operation differs from the currency of the journal, the amount is
  transferred unchanged and a warning is written to the server log.
- **Duplicates are recognised by the import ID only.** A line that got into the
  journal another way (a file import, manual entry) has another import ID or none, so
  the same operation loaded both ways appears twice.
- **The start of a scheduled period looks at any statement line of the journal**, not
  only at lines loaded by this module.
- **Backfill is limited.** After a downtime longer than the limit, the rest has to be
  loaded with a manual pull. A backfill over many days with the interval «Day» means
  one order per day.
- **A statement that is not ready within about a minute** stops the pull with an
  error; the pull has to be repeated. The module does not retry by itself, and on an
  HTTP 429 answer it reports the error without reading `Retry-After`.
- **The tax identifiers of the counterparty** (`inn`, `kpp`) are kept in the raw data
  of the line only; the partner is matched by the framework by account number.
- **The JWT key is stored as plain text** in the `password` field of the provider.
  Restrict access to the provider model accordingly.
- **Russian interface.** Labels, hints and error messages are written in Russian in
  the source; there are no translation files.
- Further notes in Russian are in `readme/` and `docs/`.

## Tests

`tests/test_tochka_provider.py` holds 52 tests: the mapping of operations to statement
lines, the sign of the amount, the label format and its limits, balances, the account
identifier, duplicate cut-off on a second pull, bank errors (401, 403, 404, 429, 5xx,
certificate, timeout, a statement that never gets ready), the temporary certificate
file, period bounds, the schedule by hours (time zones, midnight, invalid input, the
fallback to the interval) and the start of the period for a scheduled pull.

No test uses the network: `requests.request` is mocked, and the bank answers are
synthetic. The suite passes on a clean Odoo 16 Community database with the OCA
modules: `tests/common.py` creates the suspense account and the rouble journal the
tests need, and only when they are missing.

```
odoo -d <database> -i alphapi_account_statement_import_online_tochka --test-enable \
    --test-tags /alphapi_account_statement_import_online_tochka --stop-after-init
```

When the OCA dependency is installed in the same run, its test package is imported
too, and it needs the Python package `odoo-test-helper`.

## License and support

AGPL-3, because the module extends the OCA module `account_statement_import_online`,
which is licensed under AGPL-3. Provided as is. Questions and bug reports are welcome
in the repository Issues.

Author: Alfa Pi, [alfapi.ru](https://alfapi.ru).
