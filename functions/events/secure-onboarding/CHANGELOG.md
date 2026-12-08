# Secure Dynamic Onboarding Changelog

All notable changes to the Secure Dynamic Onboarding Event Function are documented here.
This project follows [Semantic Versioning](https://semver.org/).

Released as `secure-onboarding-v<version>`. See [RELEASING.md](../../../RELEASING.md) for the release process.

## [9.3.1] - 2026-12-08

### Fixed

- **Open WebUI 0.14.0.** Welcome chats are created and refreshed again on sign-up and sign-in. 0.14.0 renamed the events `auth.signup` and `auth.login` to `auth.signed_up` and `auth.logged_in`; both the new and the old names are handled, so older Open WebUI versions keep working.

## [9.3.0] - 2026-09-25

### Added

- Automatic background synchronization of every existing guide after Valve changes, controlled by `sync_existing_guides_on_valve_change`.
- A compact language dropdown that shows every embedded locale by its native name and keeps the user’s selection.

### Fixed

- Repair common double-decoded UTF-8 text such as `DÃ©marrer`, `IntÃ©grations`, `Â·` and `sâ€™applique` before rendering.
- Serialize the final Rich UI as ASCII-safe HTML and JavaScript escapes so transport layers cannot corrupt French, Spanish, Catalan, arrows, punctuation or emoji.
- Make `show_language_switch` changes reach all existing guides after a Valve save.

### Changed

- Template revision increased to 12 so existing users receive the corrected renderer at refresh or login.
- Valve synchronization updates existing chats in place and never recreates missing or deleted guides.

### Compatibility

- Verified against Open WebUI 0.11.4.
- Existing role filtering, CSP, security behavior and onboarding content are unchanged.

## [9.2.2] - 2026-09-25

### Fixed

- Deliver the onboarding guide immediately when a pending account is approved through Open WebUI's `user.role_updated` event.
- Ignore role updates that keep an account pending, while retaining first-login delivery as a fallback.

### Changed

- Added the `create_on_approval` Valve, enabled by default.
- Approval delivery assigns the configured default group before building the permission-aware guide, matching new-user delivery.

### Compatibility

- Verified against Open WebUI 0.11.4.
- The onboarding HTML, CSS, JavaScript, translations, and visual design are unchanged.

## [9.2.1] - 2026-09-22

### Added

- Complete Spanish and Catalan onboarding catalogs contributed by [delfireinoso](https://github.com/delfireinoso) through issues [#11](https://github.com/CallSohail/openwebu-work/issues/11) and [#12](https://github.com/CallSohail/openwebu-work/issues/12).
- Automatic `es` and `ca` selection from the matching Open WebUI interface locale, plus ES and CA buttons in the in-guide language selector.

### Fixed

- Repaired the submitted JSON delimiter, catalog IDs, Catalan locale code, and a small set of obvious translation typos before embedding the catalogs.

### Compatibility

- Open WebUI 0.11.3 or newer.
- Existing English and French behavior is unchanged.

## [9.2.0] - 2026-09-21

### Added

- Contributor-ready English and French JSON catalogs with stable message IDs.
- A deterministic `sync_locales.py` workflow that validates catalogs and embeds additional languages into the self-contained Open WebUI Function.
- Dynamic language buttons and automatic exact/base locale matching from `user.settings.ui.language`.
- CI checks for stale, incomplete, malformed, or incorrectly named locale catalogs.
- Tests that compare regular-user and administrator rendering boundaries.

### Security

- Administrator-only tutorial definitions are removed from regular-user HTML before delivery instead of being hidden only by client-side conditions.
- Administrator-only translated strings are excluded from regular-user localization payloads.

### Changed

- The guide is now prepared for community languages without requiring translators to edit application logic.
- Template revision increased to 10 so existing guides refresh in place.

## [9.1.0] - 2026-09-18

First version published in this repository.

### Fixed

- Redis commands reconnect and retry once when an idle socket is dropped, instead of falling back to process-local locking on the first `BrokenPipeError`.
- A dropped connection is logged as a single INFO line instead of a full traceback.

### Changed

- Connections are opened with `health_check_interval=30` when the running Open WebUI build supports it.

### Compatibility

- Open WebUI 0.11.3 or newer.
- Function type: Event (`Event` class).

## [9.0.0]

### Added

- Delivery controls: `create_on_signup`, `create_on_first_login`, `skip_pending_users`, `include_admins`, `deploy_to_all_users`, `deployment_revision`, `recreate_deleted_guides`.
- Background deployment in batches, resumable and idempotent per revision.
- Content versioning with `guide_revision`, in-place updates, and a one-time "guide updated" banner with optional release notes.
- One on/off valve per section (33 switches), plus the Features tab, language switch and example buttons.
- Welcome chat options: emoji, title templates, pinning, per-user interface language.

### Changed

- All valves and their descriptions are in English.
- Features are resolved server-side from the instance switch AND the user permission; an unreadable permission source hides the feature instead of allowing it.

## [8.0.0]

### Added

- Cover page with key facts and a clickable table of contents.
- Chapters for the user menu, Calendar, Automations, built-in tools and administration.

### Changed

- Font set to Arial with a system fallback.

## [7.0.0]

### Added

- Interactive mocks of the real chat screens: + menu with sub-lists, Integrations, model selector, response actions, feedback forms, sidebar, Notes, folders and channels.
- "Features" tab listing every capability available to the account, each with a pop-up tutorial.

---

Releases 7.0.0 through 9.0.0 predate this repository, so they carry no publication date.
