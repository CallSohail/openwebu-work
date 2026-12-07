# Knowledge Visuals Changelog

All notable changes to the Knowledge Visuals Filter Function are documented here.
This project follows [Semantic Versioning](https://semver.org/).

Released as `knowledge-visuals-v<version>`. See [RELEASING.md](../../../RELEASING.md) for the release process.

## [1.0.0] - 2026-12-07

### Added

- Visual answers for models that use Legacy function calling, with no switch to Native mode. The model ends its answer with a small JSON block. The filter hides it while the answer streams and renders it as escaped, theme-aware HTML. It then saves it as a `render_visualization` call, so Open WebUI's own sandboxed Visualization frame draws it, and it is still there after a reload.
- Nine kinds of visual, chosen from the content: interactive step-by-step guides, checklists that can be ticked, timelines, flowcharts (SVG, with a text version), charts (Chart.js, with a data table fallback), comparison cards, key figures, cards and tables.
- Visuals keep citation markers and name their sources with Open WebUI's own numbering. The RAG pipeline, citation chips, streaming and the model's settings are untouched.
- Skips greetings, small talk, "text only" requests and background tasks. Labels in nine languages, including right-to-left Arabic. Light and dark themes, narrow screens and reduced motion are supported.
- Falls back to plain text on a missing visual, broken JSON or an unknown type. Earlier visuals are removed from the history sent to the model.
- Valves: `visuals`, `legacy_only`, `require_knowledge`, `types`, `max_visuals`, `placement`, `interactive`, `follow_ups`, `show_status`, `skip_phrases`, `extra_instructions`. User valves let each person turn visuals off or choose `auto` or `always`.
- 74 unit tests and 35 browser checks on Open WebUI 0.13.4 with a real knowledge base. Also tried with Qwen2.5 3B and 1.5B.
