# Russian phone format with the real area code length (Odoo 16)

In Russia an area code is 3, 4 or 5 digits long, and the subscriber number takes
the rest of the ten national digits: `+7 (495) 000-00-00`, `+7 (3435) 12-34-56`,
`+7 (34350) 1-23-45`. The `phonenumbers` library, which Odoo uses to format
numbers, groups every Russian number as 3-3-2-2 (`+7 343 501-23-45`) and does not
show where the code ends.

This module formats contact phone numbers as `+7 (code) number`, taking the code
from its own directory of area codes, keeps this format in the contact form and
normalizes the numbers already stored in the database through a wizard with a
preview, selective apply and rollback.

Field labels, messages and help texts are in Russian.

## What the module does

**Format.** `phone.area.code.format_ru(raw, region=None)` takes any string and
returns `(status, value, rule)`:

| Status | When | Value |
|---|---|---|
| `ok` | The number is valid | The formatted number |
| `unknown_code` | A valid Russian number whose code is not in the directory | `+7` and the ten digits; the wizard skips the field, the form falls back to the standard formatting |
| `invalid` | Not a valid number (wrong length, unknown prefix, no digits) | The input unchanged |
| `multi` | A comma, a semicolon, a slash or two `+` signs: several numbers in one field | The input unchanged |
| `letters` | Letters other than an extension mark | The input unchanged |
| `empty` | Nothing but spaces | An empty string |

How a number is read:

1. An extension at the end («доб. 123», «добавочный 123», «вн. 123», «доп. 123»,
   `ext 123`, `x123`, with or without brackets, up to 6 digits) is cut off and put
   back after formatting as «доб. 123».
2. The rest is parsed by `phonenumbers` in up to three attempts; the first one that
   gives a valid number wins and is returned as `rule`:
   `explicit_plus` (the string starts with `+`, the country code is in the number),
   `card_country` (parsed in the country passed as `region`, if it is not Russia),
   `ru_default` (parsed as a Russian number). So `8 (495) 000-00-00`,
   `7 495 000-00-00` and `(495) 000-00-00` all give `+7 (495) 000-00-00`.
   The country is never guessed from the digits of a number that has no `+`.
3. A Russian number is split by the directory: the longest active code that the
   ten national digits start with (5 digits, then 4, then 3). The subscriber part
   is grouped as `123-45-67`, `12-34-56` or `1-23-45`.
4. A number of any other country, including Kazakhstan, which shares `+7` with
   Russia, gets the INTERNATIONAL format of `phonenumbers` (`+375 17 000-00-00`).

A number that is already in the module's format comes back unchanged.

**Contact form.** The standard onchange of «Телефон» and «Мобильный» calls
`res.partner._phone_format(..., force_format='INTERNATIONAL')`. The module extends
this method: when `format_ru` answers `ok`, its value is used; in every other case,
and when the formatter fails, the standard Odoo formatting is applied. The region
for a number without a country code is the country of the contact, then the country
of the company. Calls with `E164` (the default) go to the core unchanged.

**Bulk normalization.** A wizard calculates what would change in «Телефон» and
«Мобильный» of the chosen contacts or of all contacts, without writing. The result
is a run in the log with one line per field to change: the old value, the new
value and the rule that parsed it. The user unticks the lines that must not be
written and applies the rest; an applied run can be rolled back. The whole
database is calculated in the background by a scheduled action, in batches of
500 contacts; applying more than 1000 lines also goes to the background, 200 lines
per batch.

## What it adds

| Where | What | Purpose |
|---|---|---|
| `phone.area.code` | Model «Телефонный код города/региона (РФ)»: `code` (unique), `code_len` and `subscriber_len` (computed, stored), `kind` («Городской», «Мобильный», «Служебный»), `country_id` (Russia by default), `region_id` (a state of Russia), `region`, `city`, `active` | The directory of area codes and the formatting engine (`format_ru`) |
| `phone.format.run` | Model «Журнал нормализации телефонов»: scope, status, counters, dates, a note, the lines; `line_count` and `line_apply_count` are computed | One normalization run |
| `phone.format.run.line` | Model: contact, field (`phone` or `mobile`), «Было», «Станет», «Правило», «Применить», «Применено» | One proposed change |
| `phone.normalize.wizard` | Transient model: «Охват», «Контакты», «Включая архивные» | Starts a run |
| `res.partner` | Override of `_phone_format`; methods `_phone_region` and `action_normalize_phones`. No new fields | Format in the form; entry to the wizard |
| Menu | Contacts → Configuration → «Нормализация телефонов»: «Справочник кодов», «Запустить нормализацию», «Журнал нормализации» | |
| Contact list | Item «Нормализовать телефоны (РФ)» in the Action menu (a server action, Settings group) | Opens the wizard for the selected contacts |
| Scheduled action | «Нормализация телефонов — фоновый прогон», every 10 minutes, calls `phone.format.run._cron_process()` | Moves background runs forward; with an empty queue it does nothing |
| Data | `data/codes_ru.json`: 2213 codes (108 of three digits, 123 of four, 1982 of five) | Loaded into the directory by the installation hook |

Access rights:

| Model | Internal users | Contact Creation (`base.group_partner_manager`) | Settings (`base.group_system`) |
|---|---|---|---|
| `phone.area.code` | read | read, write, create | full |
| `phone.format.run`, `phone.format.run.line`, `phone.normalize.wizard` | none | none | full |

## Installation

1. Put the `alphapi_phone_format` folder into your addons path.
2. Update the apps list and install the module. Dependencies: `base`, `contacts`,
   `phone_validation`; the Python package `phonenumbers`.

On installation the hook creates the codes from `data/codes_ru.json` that are not
in the directory yet. Contacts are not touched. A module upgrade does not run the
hook again, so codes edited or archived in the interface stay as they are.

## Configuration

One system parameter, `alphapi_phone_format.blocking_modules` (Settings →
Technical → Parameters → System Parameters). It holds technical names of modules,
separated by commas, that must not be installed while numbers are applied: for
example a third-party module that overrides `res.partner.write` and removes
followers, so a bulk write would lose data. Spaces around names and empty items are
ignored, case does not matter (names are lowercased). If any listed module is
installed, «Применить отмеченные» is refused with a message that names the module
and the parameter. Not set (the default) means the protection is off. What else can
be changed:

- **The directory**, in «Справочник кодов»: add a missing code, archive a wrong
  one. A code is used when it is active and 3, 4 or 5 digits long; the type,
  country, region and city are for reference and do not affect formatting.
- **The scheduled action**: it has to stay active, the module starts it at once
  through a trigger when a background run is created.

## Usage

Typing a number:

1. Open a contact and type a number into «Телефон» or «Мобильный», for example
   `8 3435 12-34-56`. On leaving the field it becomes `+7 (3435) 12-34-56`.
   The same happens when the country of the contact is changed.

Normalizing existing contacts:

1. In the contact list select the contacts and choose Action →
   «Нормализовать телефоны (РФ)», or open Contacts → Configuration →
   «Нормализация телефонов» → «Запустить нормализацию».
2. In the wizard choose «Охват»: «Выделенные контакты» (the field «Контакты» is
   filled from the selection) or «Вся база контактов». «Включая архивные» is on by
   default. Press «Проверить». Nothing is written to contacts at this step.
3. The run opens. For «Выделенные контакты» it is already calculated (status
   «Рассчитано — ожидает применения»). For «Вся база контактов» the status is
   «Идёт расчёт»: the scheduled action does the work, reopen the run from
   «Журнал нормализации» to see the progress.
4. Read the counters: «Обработано контактов», «Полей к изменению», «Уже в верном
   формате», and the skipped fields by reason: «Неизвестный код города»,
   «Невалидные», «Несколько номеров в поле», «С буквами», «Ошибки формата».
5. In «Предлагаемые изменения» compare «Было» and «Станет» and switch off
   «Применить» in the lines that must stay as they are. The column «Правило»
   shows how the number was read: «Код страны в номере», «Страна карточки» or
   «Россия по умолчанию».
6. Press «Применить отмеченные» and confirm. The lines get «Применено», the
   status becomes «Применено». Lines left unticked can be ticked and applied
   later with the same button.
7. To undo, press «Отменить (вернуть как было)». A field goes back to «Было»
   only if it still holds the value written by the run; fields edited after
   applying are left alone and counted in the note of the run.

## Limitations

- **Only the form and the wizard format numbers.** `create()` and `write()` are
  not extended: a number that comes through an import, the API or other code is
  stored as it came until the wizard is run. Only `phone` and `mobile` of
  `res.partner` are handled; other models are not touched.
- **The directory is static data.** It is loaded once, on installation. New or
  changed codes have to be entered by hand. The fields «Регион» and «Город
  (справочно)» are not filled by the module: they are empty after installation.
- **The longest code wins.** A number of a four-digit code whose subscriber part
  starts with the digit that continues it to an existing five-digit code is split
  by the five-digit one: `+7 (3435) 00-00-00` becomes `+7 (34350) 0-00-00`.
- **Numbers of other countries are reformatted too**, to the international format
  of `phonenumbers`, and appear among the proposed changes; the introduction text
  of the wizard says they are skipped. The counter «Иностранные» is never filled.
  The directory also holds a few codes of Kazakhstan; they are not used, because
  such numbers never reach the directory.
- **A number without a country code on a contact without a country** is read by
  the wizard as a Russian number only; if it is not valid as one, it is left
  untouched. The form also tries the country of the company.
- **Archived contacts selected in the list are dropped** by the wizard. «Включая
  архивные» has an effect for «Вся база контактов» only.
- **Applying needs the right to edit contacts.** The wizard and the log are open
  to the Settings group, but the numbers are written with the rights of the user.
  Before anything is written, «Применить отмеченные» checks the write right on
  `res.partner`; without it (for example Contact Creation is missing) the user gets
  an explanatory error, nothing is changed and the run stays as it was. The
  background applying of a large run is done by the scheduled action under its own
  user (the superuser by default) and does not repeat the check.
- **A run can be applied in part.** Numbers are written in batches and each batch
  is committed. If a later batch fails (for example another module rejects a
  write), the earlier batches stay written, the run stays in «applying», and the
  scheduled action later continues it under its own user.
- **Applying is refused when a module from the parameter
  `alphapi_phone_format.blocking_modules` is installed** (see Configuration).
  The check is `phone.format.run._messaging_module_active`; the installed modules
  of the list are returned by `_blocking_modules_installed`.
- **The menu is under Contacts → Configuration**, which standard Odoo shows to
  the Settings group only. A user with Contact Creation alone can edit the
  directory by access rights but has no menu item leading to it.
- **Background work and applying commit batch by batch.** If a run stops halfway,
  what was applied stays applied; use the rollback. Applying switches off field
  tracking, so no chatter message is created per contact; the rollback writes
  with tracking on.
- No translations are shipped; the interface texts are Russian.

## Tests

`tests/` holds the module tests (`test_guard.py` covers the blocking-modules
parameter and the check of the write right):

- `test_guard.py`: the list of blocking modules (not set, installed, not
  installed, spaces, empty items, case) and the refusal to apply for a user
  without the write right on contacts;
- `test_area_code.py`: the data files, loading the directory by the installation
  hook (all codes, no duplicates on a second call, missing codes restored), the
  computed lengths, the unique code, the longest match and its cache after a
  code is added, archived or deleted;
- `test_format.py`: mobile numbers, area codes of 3, 4 and 5 digits, the leading
  8 and 7, extensions, a number that is already formatted, invalid input, letters,
  several numbers in one field, an unknown code, numbers of other countries and
  the three parsing rules;
- `test_partner.py`: the onchange of «Телефон» and «Мобильный», the `E164` path
  left to the core, the fallback when the formatter fails, values written
  through the ORM, the entry to the wizard from the contact list;
- `test_run.py`: the wizard, the preview that writes nothing, the counters and
  the lines of the log, applying in full, in part and in batches, the rollback,
  archived contacts, the scheduled action with an empty and a non-empty queue,
  background calculation and applying, a failed run;
- `test_smoke.py`: the same paths through `odoo.tests.Form` as internal users
  who are not administrators: the contact form, the list, form and search view
  of the directory, the wizard from the contact list to apply and rollback, the
  log, the menus and the access rights of each group.

All phone numbers in the tests are fictional: the subscriber part is zeros or
consecutive digits. The tests replace the transaction commit, so nothing is left
in the database. The suite passes on a clean Odoo 16 Community database:

```
odoo -d <database> -i alphapi_phone_format --test-enable \
    --test-tags /alphapi_phone_format --stop-after-init
```

## Data sources and third-party licenses

The directory `data/codes_ru.json` (Russian area codes) was compiled from the table
of Russian codes of the open source project
[phony](https://github.com/floere/phony) (MIT License, © Florian Hanke), taken
through the Ruby library [russian_phone](https://github.com/glebtv/russian_phone)
(MIT License, © Gleb Tv). The license texts are in `data/LICENSE.phony` and
`data/LICENSE.russian_phone`.

The directory is loaded once, by the installation hook, and is edited by hand
afterwards: there is no update from the source.

## License and support

LGPL-3, the same license as Odoo Community. Provided as is.
Questions and bug reports are welcome in the repository Issues.

Author: Alfa Pi, [alfapi.ru](https://alfapi.ru).
