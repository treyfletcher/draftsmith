"""draftsmith's error types (R5).

:class:`StageError` is the fail-closed error every stage raises: the session is
left exactly as it was, so the identical request can be retried (R16, R37).

The class is *defined* in :mod:`draftsmith.llm.structured` — the module that
raises it — because the ``llm`` subpackage may not import anything else from
draftsmith (R44), while ``core`` may import ``llm``. It is re-exported here so
``from draftsmith.core.errors import StageError`` is the import path for the
rest of the package, exactly as the spec describes; both paths yield the same
class object, so ``isinstance`` and ``except`` behave identically.

``DeliverableError`` (R28) lands with the deliverables increment.
"""

from __future__ import annotations

from draftsmith.llm.structured import StageError

__all__ = ["StageError"]
