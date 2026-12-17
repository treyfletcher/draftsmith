"""The four structured LLM stages and their prompt templates.

``stages`` imports only ``core.models``, ``llm``, and ``stages`` (R44): a stage
turns session state into a :class:`~draftsmith.llm.structured.RequestParts` and
names its output model; running the call and committing the result is the
engine's job.
"""
