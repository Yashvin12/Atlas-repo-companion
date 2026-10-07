# Python + TypeScript only, rest opaque

MVP `build` supports Python and TypeScript/JavaScript with full symbol and call detail. All other languages are file-level nodes with imports only, explicitly marked Opaque. No cross-language call-chain claims in v1.

**Considered Options**: shallow support for many grammars vs. deep support for two.
**Consequences**: 4-person team ships two grammars well; Opaque marking keeps honesty about coverage.
