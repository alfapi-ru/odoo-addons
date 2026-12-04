# Contact Career Chain: one card per workplace (Odoo 16)

Keeps a separate contact card for every workplace of a person and links these
cards into a career chain. A person changed jobs: a new card is created, the
previous one stays as it was and is archived, and each of them leads to all the
others.

## The problem

In standard Odoo 16 a person is tied to the company they work for by one field of
the contact card, `parent_id`; the job position is the `function` field of the same
card. When the person moves to another company, there are two ways:

- Edit the card in place. The previous company and position are overwritten, and
  every past document that refers to the card now shows the new workplace.
- Archive the card and create a new one by hand. The history is kept, but nothing
  links the two cards: they are plain duplicates of one person.

## What the module does

Every card of one person stores the same root card in `career_root_id`; the root
card stores itself:

```
Ivan Ivanov (Company A, 2020–2022)  career_root_id → Ivan Ivanov (Company A) ←┐
Ivan Ivanov (Company B, 2022–2024)  career_root_id → Ivan Ivanov (Company A)   │
Ivan Ivanov (Company C, 2024– )     career_root_id → Ivan Ivanov (Company A) ──┘
                                      (the root card refers to itself)
```

- **«Сменить место работы»** in the Action menu of a contact copies the card, makes
  the copy the current card of the chain and archives the previous card with the
  end date and the «Уволен» tag.
- **«Карьера»**, a smart button on the contact form, opens all cards of the chain,
  the archived ones included.
- **«Связать как карьеру (смена работы)»**, a wizard, links cards that already
  exist: one of them stays active, the others are archived. Nothing is created,
  merged or deleted.
- **Duplicate.** The module overrides `res.partner.copy_data` and adds
  `facsimile_internal=False` to the copy defaults when the model has such a field.
  A binary field of that name exists in a third-party Odoo build, where it is
  readable by administrators only; standard `copy_data` reads every copied field,
  so Duplicate failed there with an access error for every other user. With the
  value given in advance the field is not read. In standard Odoo there is no such
  field and the override changes nothing.

Field labels, messages and help texts are in Russian.

## What it adds

| Where | What | Purpose |
|---|---|---|
| Contact (`res.partner`) | `career_root_id`, many2one to `res.partner`, indexed, not copied | The root card of the chain. Empty on a card that is in no chain |
| Contact | `employment_date_start`, `employment_date_end`, dates, not copied | «Начало работы» and «Окончание работы» at this workplace |
| Contact | `career_count`, computed, not stored | Number of cards in the chain, archived included; 0 outside a chain |
| Contact form | Smart button «Карьера» with the number of cards, visible when the card is in a chain | Opens the list of all cards of the chain |
| Contact form | «Начало работы» and «Окончание работы» after the Website field, hidden on company cards | Employment dates |
| Action menu of contacts, form and list | Server action «Сменить место работы» | Creates the next card of the chain |
| Server actions | «Связать как карьеру (смена работы)…», not bound to any menu | Opens the wizard for the selected contacts |
| `alphapi.career.merge.wizard` | Transient model and its form | The wizard: cards of one person, the current card, the transition date |
| Access rights | Full access to the wizard model for Internal Users (`base.group_user`) | Any employee can open the wizard |
| System parameter | `alphapi_partner_career.fired_category_id`, created on first use | Id of the contact tag put on archived cards |
| `res.partner` | Override of `copy_data` | See «Duplicate» above |

There are no new menus and no new groups.

## Installation

1. Put the `alphapi_partner_career` folder into your addons path.
2. Update the apps list and install the module. Dependencies: `base`,
   `contacts`. No extra Python packages.

Installation does not change existing contacts.

## Configuration

1. **The tag, automatic.** The id of the contact tag put on archived cards is kept
   in the system parameter `alphapi_partner_career.fired_category_id`. On first
   use, when the parameter is missing, is not a number or points to a tag that
   does not exist, the module looks for a tag named exactly «Уволен» (an archived
   one is used as it is, not restored); if there is none, it creates it. The id is
   written into the parameter. To use your own tag, note its id (it is in the
   address of the tag form), open Settings → Technical → Parameters → System
   Parameters in developer mode and put the id into the parameter. No manual step
   is needed otherwise.
2. **The wizard in the Action menu, optional.** The wizard has no entry point after
   installation. In developer mode open Settings → Technical → Actions → Server
   Actions, find «Связать как карьеру (смена работы)…» and press Create Contextual
   Action: the item appears in the Action menu of contacts. An upgrade of the
   module removes the binding again.
3. **Rights.** The module adds no groups. A user needs the standard right to
   create and edit contacts (Contact Creation, `base.group_partner_manager`).

## Usage

### A person changed jobs

1. Open the card of the person, or tick one line in the list of contacts, and
   choose Action → «Сменить место работы».
2. The module copies the card and opens the copy. The copy is active, belongs to
   the same chain and has today in «Начало работы». The rest is copied the way
   standard Duplicate does it: company, position, email and tags are the same, the
   name gets the standard « (copy)» suffix. The «Уволен» tag is not copied.
3. In the opened card correct the name and enter the new company and position.
4. The previous card is archived. «Окончание работы» is set to today unless it was
   already filled in, the «Уволен» tag is added, the company and position stay as
   they were. Documents that refer to this card still refer to it.

The action works with exactly one card. With several lines selected it refuses.

### See the career

Press «Карьера» on any card of the chain, an archived one too. The list shows all
cards of the person.

### Link cards that already exist

For a person who already has several cards from different workplaces.

1. Tick the cards in the list of contacts and choose Action → «Связать как карьеру
   (смена работы)…» (see Configuration, step 2).
2. «Карточки одного человека» holds the selected cards. Choose «Актуальная
   карточка», the card of the present workplace. «Дата перехода» is today; change
   it if needed.
3. Press «Связать как карьеру». The list of the chain opens.

What is written:

- the root is the card that was created first; every card gets it in
  `career_root_id`;
- the current card stays active or is returned from the archive, the «Уволен» tag
  is removed from it, and an empty «Начало работы» gets the transition date;
- all other cards are archived and get the «Уволен» tag; a card that was active
  until now gets the transition date in an empty «Окончание работы»; the dates of
  cards that were already archived are not touched.

If one of the selected cards already belongs to a chain, the whole chain is taken.
Cards of two chains selected together make one chain.

The wizard does not merge anything: no card is deleted, and documents stay on the
cards they refer to. For real duplicates, one person at one workplace, use the
standard merge of contacts.

### Duplicate a card

Standard Duplicate does not copy `career_root_id` and the employment dates: the
copy of a chain card is a separate card outside the chain.

## For developers

Other modules can rely on these names and signatures of `res.partner`:

- `career_root_id`, `employment_date_start`, `employment_date_end`,
  `career_count`: the fields. A module that does not depend on this one can test
  for it with `"career_root_id" in partner._fields`.
- `_career_full_set()`: the recordset itself plus every card of the chains its
  records belong to, archived included. The result carries the context
  `active_test=False`.
- `_career_link_existing(current, transition_date=None)`: links the full set of
  the recordset into one chain as described for the wizard and returns the root
  card. Raises `UserError` when the full set has fewer than two cards or `current`
  is not in it. The archiving write is made in an environment without
  `active_test=False`.
- `action_partner_change_job()`: for one record; returns the window action of the
  new card. Raises `UserError` for an empty recordset or several records.
- `action_open_career()`: the window action of the chain list.
- `_career_fired_category_id()` (`@api.model`): the id of the «Уволен» tag, found
  or created as described in Configuration; works through `sudo()`.
- The system parameter `alphapi_partner_career.fired_category_id`: the id of the
  tag; it is filled in by `_career_fired_category_id()` when empty or invalid.

The chain is flat: a card stores the root, not the previous card, and the order of
workplaces is given by the dates. A chain is found by the value of
`career_root_id`, so the root card must refer to itself. The actions of the module
always write it that way.

## Limits

- `career_root_id` has no constraint. A manual write can leave two active cards in
  a chain, a root that does not refer to itself (its chain is then not found from
  the root) or cards that refer to each other. Running `_career_link_existing` on
  all the cards brings the chain back to one root and one active card.
- Archiving or restoring a card with the standard buttons is not tracked: the tag
  and the dates are not changed.
- «Сменить место работы» does not check the kind of the card. It also runs on a
  company card and on an archived card.
- The root is chosen by creation date. For cards with the same creation date, for
  example created by one import, the choice between them is not defined.
- The dates are not validated against each other.
- The override of `copy_data` applies to every contact, companies included.
- No translations are shipped; the interface texts are Russian.

## Tests

- `tests/test_change_job.py`: «Сменить место работы»: what is copied to the new
  card and what stays on the previous one, kept dates, the root over three
  workplaces, the «Уволен» tag, refusal for several cards, the Action menu entry.
- `tests/test_chain.py`: the counter and `_career_full_set` from every card,
  the «Карьера» button, manual archiving and restoring of a card.
- `tests/test_link_existing.py`: `_career_link_existing`: the root, the single
  active card, dates only into empty fields, a whole chain pulled by one card, two
  chains merged, cards that refer to each other, the refusals.
- `tests/test_merge_wizard.py`: the wizard through `odoo.tests.Form` from opening
  to confirmation, archived cards, the refusals.
- `tests/test_duplicate.py`: standard Duplicate with the module installed; the
  branch for a database that has the third-party field is chosen inside the test.
- `tests/test_smoke_ui.py`: the contact form is opened and saved through
  `odoo.tests.Form`, then the whole path of a user from a new card to a linked
  chain.
- `tests/test_fired_category.py`: the «Уволен» tag: parameter missing, pointing
  to a missing tag or holding garbage; an existing or archived tag is reused;
  the method works for a user without rights on parameters.

Everything is done by an ordinary internal user with the Contact Creation group,
not by the administrator. The tests create their own contacts, tag and parameter
value and do not rely on demo data.

Run: `--test-enable --test-tags /alphapi_partner_career` (the tests are
`post_install`).

## License and support

LGPL-3, the same license as Odoo Community. Provided as is.
Questions and bug reports are welcome in the repository Issues.

Author: Alfa Pi, [alfapi.ru](https://alfapi.ru).
