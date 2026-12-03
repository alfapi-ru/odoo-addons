# Mail Delivery Retry: temporary SMTP refusals and queue pace (Odoo 16)

Makes Odoo 16 Community retry an email that the mail server refused temporarily,
and limits how many emails one mail queue run sends. Standard sending code is not
replaced: the module extends three methods of `mail.mail` through `super()`
(`_postprocess_sent_message`, `process_email_queue`, `mark_outgoing`).

## The problem

What standard Odoo 16 does with an outgoing email when the SMTP server does not
accept it:

- The email goes to «Delivery Failed» (`state = 'exception'`). The queue processor
  `mail.mail.process_email_queue` takes only emails in «Outgoing», so it never comes
  back to a failed one. Unless somebody opens the technical list of emails and
  presses «Retry», the recipient does not get the message.
- A temporary refusal is not told from a permanent one. For any SMTP answer the
  core sets the failure type `unknown`; the server reply code (450 «try later»
  versus 550 «no such address») is only present in the text of `failure_reason`.
- When the SMTP session breaks in the middle of sending, the exception leaves
  `_send` before the failure is processed. The email stays in «Delivery Failed»
  with the placeholder text «Error without exception…».
- One queue run sends everything that is due. A relay with a per-minute limit
  answers a burst (for example, an event reminder to a hundred attendees) with
  `450 too much mail`, and every refused email ends up as described above.

## What the module does

**Retry after a temporary refusal.** After the core has processed a failure, the
module looks at the failure type and the reason text and decides whether the
refusal is temporary:

| Sign | Decision |
|---|---|
| Failure type `mail_smtp` (could not connect to the server) | temporary |
| Failure type `mail_email_invalid`, `mail_email_missing`, `mail_bl`, `mail_optout`, `mail_dup` | permanent |
| Reply code 421, 450, 451, 452 or an enhanced status code 4.x.x in the text | temporary |
| Reply code 500–559 or an enhanced status code 5.x.x in the text | permanent, even if the text says «try again» |
| No code, but the text mentions throttling, greylisting, a closed, refused or reset connection, a timeout, an unreachable host or a DNS failure, or it is the core placeholder «Error without exception…» | temporary |
| Anything else | not retried |

A temporarily refused email is put back to «Outgoing» with a send date taken from
the delay ladder: 2, 5, 15, 30, 60 minutes, then every 120 minutes. When 24 hours
have passed since the first refusal, the module stops: the email stays in
«Delivery Failed» and a warning with the last reason is written to the server log.
Permanent refusals are left exactly as the core left them.

While an email waits for a retry:

- the last refusal text stays in `failure_reason`, so the reason is visible;
- its email notifications are switched from «exception» back to «ready» and the
  update is sent to the bus, so the red envelope in the chatter is cleared. After
  a successful send the core marks them «Sent» as usual.

If the email has several partner recipients and some of them were served before
the refusal, those partners are removed from the email, so the retry does not send
them a duplicate. If every partner was already served and the email has no
`email_to` address, the email is marked «Sent».

**Orphaned emails.** On every scheduled queue run the module also searches
«Delivery Failed» for emails whose reason reads as temporary but which were never
put back to the queue: typically the SMTP session broke and the core left only the
placeholder text. The email must have been written more than a minute ago (a
fresher one may be in the hands of another worker) and not earlier than the
give-up window. Such emails go on the same ladder.

**Queue pace.** A scheduled queue run sends no more than one batch (40 emails by
default); the rest waits for the next runs. Emails without a send date go first,
in creation order, then emails with a send date, earliest first. On installation
the module changes the interval of two standard scheduled actions:

| Scheduled action | New interval |
|---|---|
| Mail queue, `mail.ir_cron_mail_scheduler_action` | every minute |
| Event mail scheduler, `event.event_mail_scheduler` | every 5 minutes |

A disabled scheduled action stays disabled: only the interval changes.

**Manual retry.** The standard «Retry» button starts over: the retry counter, the
first-refusal date and the send date set by the module are cleared, and the email
leaves with the next queue run.

## What it adds

| Where | What | Purpose |
|---|---|---|
| `mail.mail` | field `alphapi_retry_count` (integer, read-only) | How many times the email went back to the queue after a temporary refusal |
| `mail.mail` | field `alphapi_retry_since` (date and time, read-only) | First temporary refusal; the give-up window is counted from it |
| `mail_mail` table | partial index `mail_mail_alphapi_exception_write_date_idx` on `write_date` for `state = 'exception'` | Keeps the every-minute search for orphaned emails cheap |
| System parameters | four keys `alphapi_mail_delivery.*` | Settings, see below |

The module adds no views, menus, access rights or scheduled actions. The two
fields are not shown on the email form; their labels and the log messages are in
Russian.

## Installation

1. Put the `alphapi_mail_delivery` folder into your addons path.
2. Update the apps list and install the module.
   Dependencies: `mail` and `event`. `event` is required only because the
   installation hook changes the interval of the event mail scheduler; no event
   models are extended.

The intervals of the scheduled actions are changed once, by the installation hook.
If a scheduled action is running at that very moment, its interval is left as it
was and a warning is logged; set it by hand in Settings → Technical → Automation →
Scheduled Actions. A module upgrade does not run the hook again.

## Configuration

Settings → Technical → Parameters → System Parameters:

| Key | Default | Meaning |
|---|---|---|
| `alphapi_mail_delivery.enabled` | `1` | Main switch. `0`, `false`, `off`, `no` or `нет` turn off both the retry and the batch limit; the queue then works as in the core |
| `alphapi_mail_delivery.queue_batch` | `40` | Maximum number of emails per scheduled queue run. An integer, 1 or more |
| `alphapi_mail_delivery.retry_steps` | `2,5,15,30,60,120` | Delay ladder in minutes. Attempt N waits for step N; after the last step it repeats. Separators: comma, semicolon or space |
| `alphapi_mail_delivery.give_up_hours` | `24` | Hours since the first temporary refusal after which retries stop. An integer, 1 or more |

The parameters are created on installation and are not reset by a module upgrade.
A missing, empty or invalid value never stops sending: the default is used, and for
an invalid value a warning is written to the log.

Choose the batch below your relay's limit, leaving room for emails that are sent
immediately and bypass the queue. The default of 40 was chosen for a relay limit
of 60 emails per minute.

## How to check that it works

1. After installation open Settings → Technical → Automation → Scheduled Actions:
   the mail queue action runs every minute and the event mail scheduler every
   5 minutes. The four parameters are present in System Parameters.
2. When the mail server refuses an email temporarily, the email appears in
   Settings → Technical → Email → Emails as «Outgoing» with a send date a few
   minutes ahead instead of «Delivery Failed»; the failure reason keeps the last
   server answer.
3. The server log gets one line per retried email (email id, subject, attempt
   number, delay, reason), one line when a queue run sends only part of the due
   emails, and a warning when the module gives up on an email.
4. The test suite reproduces all of this without a mail server, see below.

## Limitations and side effects

- **The decision is made from the text of the refusal.** Reply codes are
  recognised in any language of the message; the wording is matched in English.
  The core placeholder of an orphaned email is recognised in English and Russian
  only: with another language of the user who runs the scheduled action, such
  emails are not picked up.
- **Duplicates are possible in two cases.** The core reports successful delivery
  per partner only. If an email was delivered to the address in `email_to` and
  then a partner recipient was refused, the retry sends to `email_to` again. An
  orphaned email is retried as a whole: the core does not say whom it reached
  before the session broke.
- **An orphan is recognised by the reason text alone.** An email that keeps the
  placeholder text for another reason is treated the same way and retried until
  the give-up window ends. For the same reason, on the first queue run after
  installation, emails that failed with a temporary refusal during the last
  24 hours are put back to the queue and sent again.
- **The batch limit covers scheduled queue runs only.** `send()` and
  `process_email_queue(ids=…)` are not limited, so code that sends emails directly
  or immediately can still exceed a relay limit.
- **The batch limit caps the throughput of the queue**: with the default settings
  it is 40 emails per minute. A large queue takes proportionally longer to leave.
- **Scheduled actions are changed globally and are not restored.** The module has
  no uninstall hook: after uninstallation the intervals and the database index
  stay as they are. Turning the main switch off does not change the intervals
  back either.
- Mass mailing traces (`mailing.trace`) are not touched: the core marks the result
  itself after a successful send.
- After the give-up window the email stays in «Delivery Failed»; the only signal
  is the warning in the server log.

## Tests

`tests/` holds 36 tests:

- `test_policy.py`: the classifier on refusal texts (temporary and permanent
  codes, wording, failure types, an IP address in the text) and the delay ladder;
- `test_retry.py`: return to the queue after a 450, the ladder and a successful
  send, partial delivery to several partners, a failed connection, a permanent
  refusal, giving up after the window, the main switch, orphaned emails, manual
  retry, broken and missing settings;
- `test_queue.py`: the batch limit, the order of sending, future send dates,
  explicit ids and direct `send()` without a limit;
- `test_smoke.py`: parameters, fields and the changed intervals after installation,
  and the main effect in one case.

The mail layer is mocked entirely: no test connects to a mail server. The suite
passes on a clean Odoo 16 Community database:

```
odoo -d <database> -i alphapi_mail_delivery --test-enable \
    --test-tags /alphapi_mail_delivery --stop-after-init
```

## License and support

LGPL-3, the same license as Odoo Community. Provided as is.
Questions and bug reports are welcome in the repository Issues.

Author: Alfa Pi, [alfapi.ru](https://alfapi.ru).
