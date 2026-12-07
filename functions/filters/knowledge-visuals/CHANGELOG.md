# Knowledge Visuals Changelog

All notable changes to the Knowledge Visuals Filter Function are documented here.
This project follows [Semantic Versioning](https://semver.org/).

Released as `knowledge-visuals-v<version>`. See [RELEASING.md](../../../RELEASING.md) for the release process.

## [3.0.0] - 2026-12-07

### Changed

- The model now calls Open WebUI's real built-in `render_visualization` tool natively, while staying on Legacy function calling. Legacy retrieval still puts the knowledge-base documents in the prompt. The filter adds Open WebUI's own tool, built with Open WebUI's own helpers, to the request, and Open WebUI's native tool loop runs it and draws the visual. The tag format, the stream hiding and the outlet are gone; the filter is about 120 lines.
- Needs a model that supports tool calling.

## [2.0.0] - 2026-12-07

### Changed

- The model wrote HTML in a `<render_visualization>` tag, and the filter turned it into a built-in call.

## [1.0.0] - 2026-12-07

### Added

- First version: the model wrote a JSON description and the filter rendered it with its own templates.
