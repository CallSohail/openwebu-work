# User Cards Changelog

## [1.1.0] - 2026-12-01

### Changed

- New card design: larger cards, name and email that never overflow, and **Email** and **Copy** buttons (copying falls back to selecting the text where the browser blocks the clipboard).
- Internal `<@U:…>` mention ids are no longer shown.
- The model is told to answer in one short sentence, without repeating names, emails or mention ids.

## [1.0.0] - 2026-12-01

### Added

- Cards for the people returned by the built-in Users tool (`search_users`), and your own card when you ask about yourself.
- A toggle in the chat's **+** menu, light and dark themes, and valves for your own card, the card limit, the role and the model hint.
