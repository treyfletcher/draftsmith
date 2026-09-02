"""draftsmith's error types (R5).

:class:`StageError` is the fail-closed error every stage raises: the session is
left exactly as it was, so the identical request can be retried (R16, R37).

The class is *defined* in :mod:`draftsmith.llm.structured` — the module that
raises it — because the ``llm`` subpackage may not import anything else from
draftsmith (R44), while ``core`` may import ``llm``. It is re-exported here so
``from draftsmith.core.errors import StageError`` is the import path for the
rest of the package, exactly as the spec describes; both paths yield the same
class object, so ``isinstance`` and ``except`` behave identically.

``DeliverableError`` (R28) is defined here, the home the Modularity notes give
it: unlike ``StageError`` there is no cycle, because ``deliverables`` may
import ``core`` while ``core`` never imports ``deliverables``.
"""

from __future__ import annotations

from draftsmith.llm.structured import StageError

__all__ = ["DeliverableError", "StageError"]


class DeliverableError(Exception):
    """A deliverable could not be rendered safely, so nothing was emitted (R28).

    Raised when the Terraform skeleton would otherwise emit an identifier that
    does not match ``^[a-z][a-z0-9_]{0,62}$`` — unreachable by construction of
    the R28 slug pipeline, enforced anyway so a future template change cannot
    smuggle engine-derived text into HCL. The message is a single line and
    never echoes the offending free text.
    """
