# DaData: company lookup by INN and suggestions by name (Odoo 16)

[DaData](https://dadata.ru) is a Russian data service whose API returns the state
registry record of a company or an individual entrepreneur. The usual lookup key is
the INN, the Russian taxpayer identification number: 10 digits for a legal entity,
12 digits for an individual entrepreneur.

This module is a small library for other addons. It sends the request, turns the
answer into a flat dictionary with a fixed set of keys and converts every failure
into an exception whose text can be shown to the user. It has no views, no menus and
no stored records: the model `alphapi.dadata` is abstract. What to do with the
answer (fill in a partner form, check the company status) is up to the calling
module. Error messages are in Russian.

## What it adds

- Abstract model `alphapi.dadata` with two public methods: `find_party` and
  `suggest_party`.
- In `models/dadata.py`: the function `slim()`, the constants `BAD_STATUSES` and
  `STATUS_LABELS`, the exceptions `DadataError` and `DadataLimit`.
- System parameter `alphapi_dadata.token` for the API key.

## Installation

1. Put the `alphapi_dadata` folder into your addons path.
2. The Python package `requests` is required; Odoo already depends on it.
3. Update the apps list and install the module. The only dependency is `base`.

## Configuration

Put your DaData API key into the system parameter `alphapi_dadata.token`
(Settings → Technical → System Parameters).

- The parameter is created on installation with the value `-`, which means «no
  key»: the value field is required, and the form does not save an empty one.
  A value made of spaces also counts as no key. Without a key every call raises
  `DadataError` and no request is sent.
- The record is loaded with `noupdate="1"`, so a module upgrade does not overwrite
  the key. If the record was deleted by hand, an upgrade does not bring it back:
  create the parameter again with the same key name.
- The key is never written to the log. The log gets only
  `[EXDD] <path> → HTTP <code>` and short failure reasons.

## For developers

```python
from odoo.addons.alphapi_dadata.models.dadata import (
    BAD_STATUSES, DadataError, DadataLimit, slim,
)

try:
    party = self.env["alphapi.dadata"].find_party(inn, kpp=kpp)
except DadataError as exc:
    ...  # str(exc) can be shown to the user as is
if party and party["status"] in BAD_STATUSES:
    ...  # ask a person before going on
```

Every call is one HTTP request with a 10 second timeout: no retries, no pauses, no
cache. Retrying and caching are up to the caller. Only internal users
(`base.group_user`) may call the methods.

### `find_party(inn, kpp=None, branch_type="MAIN", party_type=None)`

A legal entity or an individual entrepreneur by INN (DaData method
`findById/party`). Returns a `slim()` dictionary, or `None` when nothing is found.

- `inn`: exactly 10 or 12 ASCII digits; spaces around are trimmed. Anything else
  raises `DadataError` without a request.
- `kpp`: the tax registration code of a branch. When given, the branch with this
  KPP is looked up and `branch_type` is not sent.
- `branch_type`: sent only without `kpp` and only for a 10-digit INN. The default
  `MAIN` means the head organisation.
- `party_type`: `LEGAL` or `INDIVIDUAL`. Without it DaData searches both.

### `suggest_party(name, count=5, status=None, locations=None, party_type=None)`

Suggestions by name (DaData method `suggest/party`). Returns a list of `slim()`
dictionaries.

- `count` is clamped to 1..20.
- `status`: a status or a list of statuses, for example `["ACTIVE"]`.
- `locations`: a DaData address filter or a list of them, for example
  `[{"region": "Татарстан"}]`.
- An empty name returns `[]` without a request.

Suggestions carry no confidence score: a match by name has to be confirmed by a
person.

### `slim(suggestion)`

Turns one element of `suggestions` from the DaData answer into a flat dictionary.
The set of keys is constant. A value missing in the answer is `None`. Strings are
stripped; an empty string becomes `None`.

| Key | Source in the DaData answer | Type |
|---|---|---|
| `inn` | `data.inn` | str |
| `kpp` | `data.kpp` | str |
| `ogrn` | `data.ogrn` | str |
| `name_short` | `data.name.short` | str |
| `name_short_opf` | `value`, otherwise `data.name.short_with_opf` | str |
| `name_full_opf` | `data.name.full_with_opf` | str |
| `opf_short` | `data.opf.short` | str |
| `type` | `data.type` (`LEGAL` / `INDIVIDUAL`) | str |
| `branch_type` | `data.branch_type` (`MAIN` / `BRANCH`) | str |
| `status` | `data.state.status` | str |
| `status_label` | Russian label from `STATUS_LABELS`; an unknown code is returned as is | str |
| `registration_date` | `data.state.registration_date` (epoch milliseconds, UTC) | `datetime.date` |
| `liquidation_date` | `data.state.liquidation_date` (epoch milliseconds, UTC) | `datetime.date` |
| `address` | `data.address.value` | str |
| `postal_code` | `data.address.data.postal_code` | str |
| `city` | `data.address.data.city`, otherwise `settlement` | str |
| `region` | `data.address.data.region_with_type` | str |
| `okved` | `data.okved` (main activity code) | str |
| `head` | `data.management.name` | str |
| `post` | `data.management.post` (letter case as in the answer) | str |
| `employees` | `data.employee_count` | as in the answer |

Statuses in `STATUS_LABELS`: `ACTIVE` «действующая», `LIQUIDATING` «ликвидируется»,
`LIQUIDATED` «ликвидирована», `BANKRUPT` «банкротство», `REORGANIZING`
«реорганизация». `BAD_STATUSES` holds all of them except `ACTIVE`. The module
itself does not act on the status; the constant is there for the caller.

### Exceptions

| Exception | When |
|---|---|
| `DadataError` (a `UserError`) | The key is not set; HTTP 401 (key rejected); any other HTTP code from 400; timeout; no connection; the answer is not JSON or has an unexpected structure; the INN is not 10 or 12 digits |
| `DadataLimit` (a `DadataError`) | HTTP 402, 403 or 429: the daily quota is used up or the key is blocked |
| `AccessError` | The caller is not an internal user; no request is sent |

`DadataLimit` is a subclass of `DadataError`: catch `DadataError` alone if the
difference does not matter. On `DadataLimit` the helper neither retries nor waits.
Several messages end with a hint that the partner can be created from bank data
instead; it comes from the workflow the module was first written for.

### Mocking in dependent addons

Tests must not call the live API. In a dependent addon, patch the model method:

```python
from unittest.mock import patch

from odoo.addons.alphapi_dadata.models.dadata import DadataLimit

party = {...}  # a dictionary with all keys of the slim() contract

with patch.object(type(self.env["alphapi.dadata"]), "find_party", return_value=party) as fp:
    ...  # the action that calls find_party
fp.assert_called_once()

with patch.object(type(self.env["alphapi.dadata"]), "find_party",
                  side_effect=DadataLimit("limit")):
    ...
```

It is convenient to build `party` with `slim()` from a raw sample answer: the set of
keys then matches the contract.

API reference: https://dadata.ru/api/ (`findById/party`, `suggest/party`). Request
quotas depend on your DaData plan.

## Tests

`tests/test_dadata.py` never calls the live API: `requests.post` inside the helper
is mocked. It covers the URL, request body, `Authorization` header and timeout of
`find_party`; an empty answer; HTTP 401, 402/403/429 and other error codes; timeout,
connection failure and a non-JSON answer; a missing key; an INN that is not 10 or
12 digits; the parameters and count clamping of `suggest_party`; the refusal for a
portal user; the full `slim()` contract on a sample record. All tax IDs in the
tests are synthetic. The suite passes on a clean Odoo 16 Community database.

Run: `--test-enable --test-tags /alphapi_dadata` (the tests are `post_install`).

## License and support

LGPL-3, the same license as Odoo Community. Provided as is.
Questions and bug reports are welcome in the repository Issues.

Author: Alfa Pi, [alfapi.ru](https://alfapi.ru).
