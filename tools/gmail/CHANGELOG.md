# Gmail Changelog

All notable changes to the Gmail Tool are documented here.
This project follows [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-04

First release.

### Added

- **Connect Gmail**: each person clicks a link in the chat, allows access in a Google tab, and is connected. The admin only pastes a Google Client ID and Secret into the tool's Valves; no environment variables and no change to Open WebUI's login. The refresh token is kept in the user's own encrypted User Valves.
- Also accepted: a Google App Password in the User Valves, or the token from Open WebUI's own Google login (`__oauth_token__`).
- 29 functions:
  - Reading: `list_emails`, `search_emails` (Gmail syntax via `X-GM-RAW`), `count_emails`, `get_email`, `get_thread`, `read_emails`, `read_attachment` (PDF, Word, Excel, PowerPoint, CSV, text, HTML, attached emails).
  - Insights: `inbox_briefing`, `find_emails_needing_reply`, `mailbox_analytics`, `list_subscriptions`, `unsubscribe`.
  - Writing: `send_email` (Cc, Bcc, signature, chat files as attachments, drafts), `reply_to_email` (threaded, reply-all), `forward_email` (with attachments), `send_draft`.
  - Organising: `mark_emails`, `label_emails`, `archive_emails`, `move_emails` (inbox, spam, label, restore), `delete_emails` (Trash or permanent), `empty_folder`, `manage_label`.
  - Account: `connect_gmail`, `disconnect_gmail`, `test_connection`, `get_mailbox_info`, `list_labels`, `help`.
- Admin valves for capability switches, confirmations, limits, recipient and account domain allow-lists.
- 69 tests against a fake Gmail IMAP and SMTP server and a fake Google token server, over TLS.

### Security

- Connect links carry a signed, one-time state that expires after 15 minutes; the callback page sends no-store, no-referrer and a strict CSP.
- Confirmation modal for sends, deletes, spam reports, unsubscribes and bulk changes. Only a literal `true` proceeds, and permanent deletion needs the typed word `DELETE`.
- Login cooldown after a refused password, duplicate-send guard, no retry of sends.
- Email content wrapped in untrusted-content markers; bidi and zero-width characters stripped.
- One-click unsubscribe limited to public HTTPS addresses, pinned IP, no redirects.

### Compatibility

- Open WebUI: 0.13.0 or later; function specs checked with 0.13.5's tool loader.
