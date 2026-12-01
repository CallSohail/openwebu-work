# User Cards Changelog

## [2.0.0] - 2026-12-01

### Added

- **Message** button: opens a direct message with the person in Channels, through Open WebUI's own direct-message code.
- **Message** links under the answer for when the card can't open them.
- Activity (green dot, "Active now", "Active 2 h ago"), custom status, bio, groups, local time, uploaded avatar, Admin badge.
- Valves for each of these.

### Changed

- The cards follow Open WebUI's light, dark or OLED theme and switch live with it; without same-origin access they follow the system theme.
- **Email** and **Message** open through the page, because Open WebUI's embed frame can't open tabs or apps by itself. **Email** copies the address when the mail app can't be opened.
- **Copy** is an icon button, so the other buttons have room.
- The Channels check reads Open WebUI 0.13's config store, where the setting now lives.

## [1.1.0] - 2026-12-01

### Changed

- New card design: larger cards, name and email that never overflow, and **Email** and **Copy** buttons (copying falls back to selecting the text where the browser blocks the clipboard).
- Internal `<@U:…>` mention ids are no longer shown.
- The model is told to answer in one short sentence, without repeating names, emails or mention ids.

## [1.0.0] - 2026-12-01

### Added

- Cards for the people returned by the built-in Users tool (`search_users`), and your own card when you ask about yourself.
- A toggle in the chat's **+** menu, light and dark themes, and valves for your own card, the card limit, the role and the model hint.
