# Knowledge Visuals Changelog

All notable changes to the Knowledge Visuals Filter Function are documented here.
This project follows [Semantic Versioning](https://semver.org/).

Released as `knowledge-visuals-v<version>`. See [RELEASING.md](../../../RELEASING.md) for the release process.

## [2.0.0] - 2026-12-07

### Changed

- Rewritten to use only Open WebUI's built-in visualization. The model gets Open WebUI's own `render_visualization` instructions and writes its HTML in a `<render_visualization>` tag. The filter hides the tag, checks it with Open WebUI's own validator and saves it as a built-in call. The filter's own renderer, nine visual templates, styles, icons and translations are gone, and the file shrank from about 1,800 to under 400 lines.
- Valves reduced to `enabled`, `legacy_only` and `show_status`.

## [1.0.0] - 2026-12-07

### Added

- First version: the model wrote a JSON description and the filter rendered it with its own templates.
