"""Provider-agnostic LLM layer: contract, structured calling, offline fixture.

This subpackage imports nothing else from draftsmith (R44) — only the standard
library and pydantic — so every provider adapter and every consumer depends on
the same dependency-free contract.
"""
