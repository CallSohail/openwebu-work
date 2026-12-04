# Gmail for Open WebUI

An Open WebUI Tool that lets each person chat with **their own Gmail account**, the way the Gmail connectors in ChatGPT, Claude or Gemini do: "what's new in my inbox?", "which emails still need my reply?", "summarise the thread with Sara", "reply yes and attach this file", "archive everything from LinkedIn", "unsubscribe me from this newsletter".

Every person connects their own account. Nothing is shared between users. Sending, deleting, unsubscribing and large changes always show a confirmation in the browser first.

- **Type:** Tool
- **Version:** 1.0.0
- **Open WebUI:** 0.13.0 or later; specs checked against 0.13.5's tool loader
- **Dependencies:** none beyond Python's standard library and `pydantic` (Open WebUI ships both). `pypdf` and `openpyxl`, which Open WebUI also ships, are used to read PDF and Excel attachments when present.

## How each person connects

There are three ways. The tool tries them in this order: App Password, **Connect Gmail**, then Open WebUI's own Google sign-in token.

| | **A. Connect Gmail** (recommended) | **B. App Password** | **C. Open WebUI Google login** (optional) |
| --- | --- | --- | --- |
| What the user does | Asks "Connect my Gmail", clicks the **Connect Gmail** link in the chat, picks their Google account in the new tab and clicks **Allow** | Creates a Google App Password and pastes it, with their address, into the tool's **User Valves** | Logs in to Open WebUI with **Continue with Google** |
| Admin setup | One-time: paste a Google Client ID and Secret into the tool's **Valves**. No environment variables, no change to how people log in | None | `GOOGLE_*` environment variables |
| Token handling | The Google refresh token is saved in the user's own User Valves (encrypted by Open WebUI); access tokens are renewed in the background | The App Password stays in the user's own masked User Valve | Open WebUI stores the token; the tool reads `__oauth_token__` |

The Valves window cannot show a clickable button, so the **Connect Gmail** link appears in the chat. If someone asks anything about their email before connecting, the tool answers with the link.

### A. Connect Gmail: one-time admin setup

1. In [Google Cloud Console](https://console.cloud.google.com/) create (or pick) a project, then **APIs & Services → Library → Gmail API → Enable**.
2. **OAuth consent screen**: choose **Internal** for a Google Workspace organisation, or **External** for personal Gmail accounts. Add the scope `https://mail.google.com/`.
3. **Credentials → Create credentials → OAuth client ID → Web application.** Add the authorised redirect URI:

   ```
   https://<your-open-webui-host>/gmail-tool/oauth/callback
   ```

4. In Open WebUI open **Workspace → Tools → Gmail → Valves** and fill in:
   - `google_client_id` and `google_client_secret` (masked);
   - `public_url`: the address people use to reach Open WebUI, for example `https://chat.example.com`. Optional when `WEBUI_URL` is set or the proxy sends `X-Forwarded-Host`.

That is all. Each user then says "Connect my Gmail", clicks the link, allows access, and closes the tab. "Disconnect my Gmail" revokes the access at Google and clears it.

**How it works.** The tool adds one page to Open WebUI, `/gmail-tool/oauth/callback`, when it loads. The link carries a signed state (user id, expiry 15 minutes, one-time nonce, HMAC keyed on the client secret), so a callback can only save to the person who asked. The page shows "Gmail connected" and never shows the token.

**Several workers.** With `UVICORN_WORKERS` above 1, a worker that has not yet loaded the tool may answer the callback with Open WebUI's normal page. If that happens the user copies the address from that tab and pastes it in the chat ("connect Gmail with this link: ..."); `connect_gmail` finishes the connection from it.

**Google's rules for the Gmail scope.** `https://mail.google.com/` is a *restricted* scope:

- **Internal** (Workspace) apps need no verification.
- **External** apps that are unverified show an "unverified app" warning and are limited to 100 users.
- **External** apps left in **Testing** only accept listed test users, and their refresh tokens expire after 7 days. Set the app to **In production** to avoid weekly reconnects.
- Opening it to the general public needs Google's verification and a security assessment.

### C. Open WebUI Google login (optional)

If Open WebUI itself already logs people in with Google and you set `GOOGLE_OAUTH_SCOPE="openid email profile https://mail.google.com/"` and `GOOGLE_OAUTH_AUTHORIZE_PARAMS='{"access_type":"offline","prompt":"consent"}'`, the tool uses that token too. You don't need this when you use **Connect Gmail**.

### B. App Password: what each user does

1. Turn on [2-Step Verification](https://myaccount.google.com/signinoptions/two-step-verification).
2. Create an [App Password](https://myaccount.google.com/apppasswords), for example named "Open WebUI".
3. In Open WebUI click the tools icon under the message box (or **Settings → Tools**), open **Gmail**'s settings, and enter the **Gmail address** and the **16-letter App Password**. The field is masked.

A normal Google password is refused by the tool before it reaches Google, because Google would count it as a failed login.

## Install

1. **Workspace → Tools → +**, paste `gmail.py`, save.
2. Review the admin **Valves** (defaults are safe).
3. Enable the tool on the models that should use it. **Native** function calling works best, because it lets the model chain calls (search, then read, then reply).
4. Ask: "Connect my Gmail", then "Test my Gmail connection".

## Functions (29)

| Area | Function | What it does | Asks first |
| --- | --- | --- | --- |
| Account | `test_connection` | Logs in for reading (IMAP) and sending (SMTP), shows inbox counts, storage, time zone | — |
| | `get_mailbox_info` | Storage used and quota; inbox, starred, drafts, spam and trash counts | — |
| | `list_labels` | User labels with email and unread counts | — |
| | `help` | What the assistant can do, with example requests | — |
| | `connect_gmail` | Gives the **Connect Gmail** link; also finishes a connection from a pasted callback address | — |
| | `disconnect_gmail` | Revokes access at Google and clears the saved connection | — |
| Read | `list_emails` | Newest emails in inbox, unread, starred, important, sent, drafts, all, archive, primary, social, promotions, updates, forums, snoozed, scheduled, spam, trash or any label, with paging | — |
| | `search_emails` | Full Gmail search syntax (`from:`, `subject:`, `has:attachment`, `newer_than:7d`, `after:2026/01/01`, `label:`, `category:`, `in:anywhere`...) | — |
| | `count_emails` | Matches and unread for any search | — |
| | `get_email` | One email: people, date, labels, attachments, full text, Gmail link; optionally marks it read | — |
| | `get_thread` | The whole conversation, oldest first, with quoted history removed | — |
| | `read_emails` | Bodies of several emails at once, for "summarise my unread emails" | — |
| | `read_attachment` | Text of PDF, Word, Excel, PowerPoint, CSV, text, HTML and attached emails | — |
| Insights | `inbox_briefing` | What arrived in the last N hours: people and important mail first with previews, newsletters and notifications grouped | — |
| | `find_emails_needing_reply` | Inbox conversations where someone else wrote last and you haven't answered; newsletters and robots skipped | — |
| | `mailbox_analytics` | Volume received and sent, unread rate, top senders, domains and recipients, busiest day and hour, newsletter share, largest emails | — |
| | `list_subscriptions` | Newsletters and mailing lists, with how often they write and how many you open | — |
| | `unsubscribe` | Gmail-style unsubscribe: one-click (RFC 8058) or an unsubscribe email; otherwise returns the link | always |
| Write | `send_email` | New email with To, Cc, Bcc, signature and files from the chat as attachments, or saved as a draft | always |
| | `reply_to_email` | Reply or reply-all in the same thread, original quoted, with attachments or as a draft | always |
| | `forward_email` | Forward with a note and the original attachments | always |
| | `send_draft` | Send a draft waiting in Gmail Drafts | always |
| Organise | `mark_emails` | Read, unread, star, unstar, important, not important, by IDs or by search | above `bulk_confirmation_threshold` |
| | `label_emails` | Add or remove labels, optionally creating them | above threshold |
| | `archive_emails` | Remove from inbox, keep in All Mail | above threshold |
| | `move_emails` | Move to inbox (also restores from Trash or Spam), report spam, or file under a label | spam always; others above threshold |
| | `delete_emails` | To Trash, or forever with `permanent=true` (user types `DELETE`) | always |
| | `empty_folder` | Empty Trash or Spam (user types `DELETE`) | always |
| | `manage_label` | Create, rename or delete a label (deleting keeps the emails) | deleting |

Email IDs are Gmail's own message IDs in hex, the same as in Gmail's web addresses. They stay valid when an email moves between labels, Trash or Spam.

## Example prompts

- "Give me my email briefing for today."
- "Which emails need my reply this week?"
- "Find the invoice Ali sent last month and read the PDF."
- "Summarise the thread about the project kickoff, then draft a reply proposing Tuesday 3 pm."
- "Email omar@example.com the report I attached, subject Q3 numbers." (with a file attached to the message)
- "Mark all promotions from this week as read and archive them."
- "Who emails me the most? Which newsletters do I never open? Unsubscribe me from the worst one."
- "Delete promotions older than one year." (asks first)
- "Move the last email from that recruiter to Spam."

## Admin Valves

| Valve | Default | Purpose |
| --- | --- | --- |
| `enable_google_sign_in`, `enable_app_passwords` | on, on | Which connection methods are allowed |
| `allowed_account_domains` | empty | Restrict to e.g. `company.com` (Workspace) |
| `imap_host`, `imap_port`, `smtp_host`, `smtp_port` | Gmail's | Port 587 uses STARTTLS, any other port implicit TLS |
| `ca_bundle_path` | empty | Extra CA for networks that inspect TLS |
| `timeout_seconds` | 30 | Network timeout |
| `auth_failure_cooldown_seconds` | 120 | No new login for this long after Google refuses a password |
| `max_parallel_connections_per_user` | 3 | Gmail allows 15 IMAP connections per account |
| `enable_send`, `enable_delete`, `enable_modify`, `enable_attachment_reading`, `enable_unsubscribe` | on | Capability switches |
| `require_confirmation_for_send`, `require_confirmation_for_delete`, `typed_confirmation_for_permanent` | on | Confirmations |
| `bulk_confirmation_threshold` | 20 | Bigger mark, label, archive or move asks first |
| `max_results_per_page`, `max_bulk_operations`, `max_scan_for_stats` | 50, 500, 2000 | Limits |
| `max_recipients_per_message`, `allowed_recipient_domains` | 50, empty | Sending policy |
| `max_body_chars`, `max_message_mb`, `max_attachment_mb`, `max_upload_mb` | 12000, 30, 15, 18 | Size limits |
| `duplicate_send_window_minutes` | 10 | Warns in the confirmation when an identical email went out recently |
| `mark_as_read_on_open` | off | Whether opening an email marks it read |
| `strict_app_password_format` | on | Reject passwords that are not 16 letters before Google sees them |

**User Valves:** `gmail_address`, `gmail_app_password` (masked), `display_name`, `timezone` (IANA, e.g. `Asia/Karachi`), `email_signature`.

## Security and privacy

| Risk | What the tool does |
| --- | --- |
| Credentials | The App Password stays in the user's own masked User Valve. Tokens and passwords go only to Gmail over TLS 1.2+ with certificate checks, and are scrubbed from every error message and log. |
| Users seeing each other's mail | Every call opens its own connection with the caller's credentials. Nothing is cached between calls or users. Chat files are attached only if the caller owns them. |
| Account lockout | After Google refuses a password, the tool makes no new login for `auth_failure_cooldown_seconds`. A corrected password is tried at once. |
| Model acting without consent | Sends, deletes, unsubscribes, spam reports and large changes use Open WebUI's confirmation modal. Only a literal `true` proceeds, and with no browser connected the action is refused. Permanent deletion needs the typed word `DELETE`. The confirmation shows the real recipients (Bcc included) and the message text. |
| Duplicate sends | An identical email already being sent is refused. A recent identical send is flagged in the confirmation. A send is never retried once it may have reached Gmail; a dropped connection is reported as "unknown outcome, check Sent". |
| Prompt injection | Subjects, previews, bodies and attachments come back between "untrusted content" markers. Invisible and right-to-left control characters are stripped. The model is told not to follow instructions in emails. |
| Network probing (SSRF) | One-click unsubscribe only POSTs over HTTPS on port 443 to public IP addresses, pinned after DNS resolution, and never follows redirects. Plain unsubscribe web pages are returned as links, not opened. |
| Data leaving the server | Only to `imap.gmail.com` and `smtp.gmail.com`, plus a newsletter's own unsubscribe address when the user confirms an unsubscribe. |

## How it talks to Gmail

Gmail over IMAP and SMTP, with Google's IMAP extensions:

- `X-GM-RAW` gives real Gmail search syntax.
- `X-GM-LABELS` handles labels, Inbox and Important.
- `X-GM-MSGID` and `X-GM-THRID` give stable message and thread IDs.

Login is `LOGIN` with an App Password, or `AUTHENTICATE XOAUTH2` with the Google token, and SMTP uses the same credential. Folder names are found through IMAP SPECIAL-USE flags, so Gmail accounts in any interface language work (`[Gmail]/Corbeille`, `[Google Mail]/Bin`...). Archiving removes the `\Inbox` label, deleting moves to Trash, and reporting spam moves to Spam, the same as Gmail's buttons.

## Known limits

- Emails are sent as plain text, with the user's signature. Gmail's "Send as" aliases are not used; mail always goes from the connected address.
- Gmail's own filters, vacation responder and settings are not reachable over IMAP, so the tool cannot change them.
- Each tool call opens its own Gmail connection (about 0.5–1 s), so no connection is shared or left open.
- If a user unticked "Show in IMAP" for All Mail, Trash, Spam or Drafts in Gmail settings, the tool explains how to turn it back on.
- Snoozed and Scheduled work as searches only; snoozing is not available over IMAP.
- Images in emails and attachments are listed, not described.
- The App Password, Connect Gmail and Google sign-in paths were tested against a fake Gmail and a fake Google token server, not a live Google account. Run `test_connection` after setup.

## Tests

```bash
pip install pydantic pytest starlette httpx
pytest -q tools/gmail/tests
```

69 tests. They start a fake Gmail (`tests/fake_gmail.py`) that speaks IMAP with Gmail's `X-GM-*` extensions and SMTP, both over real TLS with a throwaway certificate, so the tool's own `imaplib` and `smtplib` code runs end to end. Tests that bind port 443 for the unsubscribe check are skipped when not run as root. They cover:

- the Connect Gmail flow against a fake Google token server: link, callback page, saved connection, tampered, expired or reused state, denied access, missing Gmail scope, revoked token, pasted-address fallback, disconnect
- every login method, wrong-password cooldown and App-Password errors
- every function, paging, Gmail search with accents, labels in non-Latin scripts
- confirmations, including declined, missing browser, and "yes" instead of `true`
- the typed `DELETE`, Bcc privacy, threading headers on replies, forwarding attachments
- chat files owned by someone else, drafts round-trip
- prompt-injection markers, a dropped connection retried on reads
- one-click unsubscribe over real HTTPS, including private-IP and redirect refusal

The tool's 29 function specs were also generated with Open WebUI 0.13.5's own `get_tool_specs` code to check their types, descriptions and required fields.
