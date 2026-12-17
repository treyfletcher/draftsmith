"""The localhost web app: session store, JSON API, and the static chat page.

``web`` may import every other draftsmith subpackage and nothing imports it
(R44), so this is the only layer that knows about HTTP, and the only place the
engine, the pricing snapshot, the stage provider and the deliverables are wired
together.

v1 is a **localhost-only demo**: no authentication, no authorization, no rate
limiting, no TLS. Bind loopback only (:func:`draftsmith.web.app.serve` refuses
anything else) and never expose the port beyond ``127.0.0.1``.
"""
