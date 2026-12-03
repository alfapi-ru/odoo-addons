# -*- coding: utf-8 -*-
# Copyright 2026 Альфа π (Sergey Pozdnyak) <tech@alfapi.ru>
{
    'name': 'Mail Delivery Retry',
    'summary': 'Retries an email after a temporary SMTP refusal, limits the batch '
               'per mail queue run, runs the mail queue every minute',
    'description': """
Mail Delivery Retry
===================

Why
---
Outgoing mail often goes through an external relay with a per-minute limit.
When a burst leaves in one queue run (for example, an event reminder to a
hundred attendees), the relay answers with a temporary refusal such as
450 "too much mail". Odoo 16 leaves such an email in "Delivery Failed" for
good: the queue processor takes only "Outgoing" emails and never comes back
to a failed one. When the SMTP session breaks, some emails are left with the
text "Error without exception..." - the same refusal that the core did not get
to process. The recipient never receives the email and nobody is told.

What it does
------------
1. Retry after a temporary refusal. An email refused with a 4xx code, a broken
   connection, a timeout or an unreachable server goes back to the queue with
   a send date taken from the delay ladder (2, 5, 15, 30, 60 minutes, then
   every 120) until 24 hours have passed since the first refusal. After that
   the email stays in "Delivery Failed" and a warning is logged. Permanent
   refusals (5xx, missing or invalid address) are left alone. While the email
   waits for a retry, the red envelope in the chatter is cleared; after a
   successful send the core marks it "Sent" as usual. Orphaned emails
   ("Error without exception...") are picked up on every queue run.
2. Queue pace. A scheduled queue run sends no more than one batch (40 emails
   by default), the rest goes in the following runs. Emails without a send
   date go first, then by send date. On installation the mail queue scheduled
   action is switched to every minute and the event mail scheduler to every
   5 minutes, so that a reminder leaves on time and not an hour later.

What it does not do
-------------------
* It does not limit explicit sending: send() and process_email_queue(ids=...)
  work as in the core.
* It does not touch mass mailing traces (mailing.trace): the core marks the
  result itself after a successful send.
* It does not enable disabled scheduled actions, it only changes their
  interval.
* It does not retry emails with a permanent refusal and does not interfere
  with the "Retry" button: a manual retry starts the count over.

Settings
--------
Settings > Technical > Parameters > System Parameters, keys
alphapi_mail_delivery.*: enabled, queue_batch, retry_steps, give_up_hours.
An invalid value does not break sending: the default is used and a warning
is logged.

The module is not tied to a particular database. See README.md for details
and limitations.
""",
    'version': '16.0.1.0.0',
    'author': 'Альфа π (Sergey Pozdnyak)',
    'maintainer': 'tech@alfapi.ru',
    'website': 'https://alfapi.ru',
    'license': 'LGPL-3',
    'category': 'Discuss',
    # event — ради планировщика писем событий (event.event_mail_scheduler),
    # которому post_init_hook меняет период; модели event не наследуются.
    'depends': ['mail', 'event'],
    'post_init_hook': 'post_init_hook',
    'data': [
        'data/ir_config_parameter.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
}
