# bounces

`isik.django.bounces`: an email a mail server refused, as one type wherever it's learned - an SMTP reply while
sending (the [email channel](apps/notifications/channels.md#email) and `record_email()`), or a report a mail server
sends after ([mail reports](apps/inbound/README.md#mail-reports), read by an adapter such as Stalwart's). A report's
bounce is `reported`: it's of an email the server took, and maybe of another app's through the same server - tell
whether it's of one you sent before counting it.

```python
from django.dispatch import receiver

from isik.django.bounces import email_bounced

@receiver(email_bounced)
def note(sender, bounce, **kwargs):
    if bounce.against_address:
        BadAddress.objects.get_or_create(address=bounce.address.lower())
```

## `Bounce`

One recipient's email a server refused:

| field | |
|---|---|
| `address` | the recipient |
| `stage` | a `BounceStage`: `MAIL_FROM` (our sender), `RCPT_TO` (the recipient), `DATA` (the message) |
| `code` | the SMTP reply code, 550; None where the refusal gave none |
| `enhanced` | the enhanced status (RFC 3463), "5.1.1"; None where the reply gave none |
| `text` | the reply's text |
| `permanent` | a 5xx: sending it again gets the same answer |
| `when` | when it was refused, aware |
| `sender` | our address it was sent from; None where it isn't known |
| `hostname` | the server refusing it; None where it isn't known |

- **`against_address`** - whether it says the address is bad: a permanent refusal of the recipient. A refusal of
  our sender, or of the message after `DATA`, is usually our server's or our message's - it ends a delivery and
  never counts against the address. `enhanced` tells the rest apart: `5.1.1` no such mailbox, `5.2.2` a full one.
- **`as_data()`** - it as JSON values: what a delivery's attempt keeps of it.

## `email_bounced`

A signal sent with `bounce=` for each email refused - by the email channel (sender `EmailChannel`),
`record_email()` (sender `record_email`) and an adapter (sender its handler) - inside the transaction recording
it, so what a receiver writes commits with it, and a receiver raising rolls the record back: the email channel's
attempt is then tried again, an inbound event handled again, and `record_email()`'s record is lost and logged.

## Reading a refusal

- **`smtp_bounces(error, address, when)`** - the bounces an `smtplib` error holds: one per recipient
  `SMTPRecipientsRefused` names, and `address` alone for `SMTPSenderRefused` (with its sender) or `SMTPDataError`.
  Empty for an error that's no refusal - a dropped connection, a timeout.
- **`is_permanent(code)`** - a 5xx.
- **`enhanced_status(text)`** - the enhanced status `text` starts with, or None.
