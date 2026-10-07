# Pinned tree-sitter stack in Python

Implementation uses Python tree-sitter bindings with prebuilt language pack grammars. Grammar SHAs are pinned in the Dockerfile and lockfile; bumps are explicit reviewed changes.

**Considered Options**: floating grammar installs vs. pinned grammars.
**Consequences**: kills "works on my grammar" drift at the cost of manual bump chores.
