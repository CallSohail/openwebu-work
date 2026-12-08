# Knowledge Bridge Changelog

All notable changes to the Knowledge Bridge Filter Function are documented here.
This project follows [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-08

### Added

- First release. With Native function calling, a model's attached knowledge is searched before it answers, as in Legacy mode: passages in the prompt, sources under the answer, the same "searching knowledge" status. The model keeps every Native tool, including the built-in Visualization.
- The knowledge search tools are hidden once the knowledge was searched (`hide_knowledge_tools`).
- Administrators see a reminder when the model's File Context capability is off (`warn_admins`).
