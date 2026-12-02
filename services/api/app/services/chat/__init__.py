"""Keen chat: conversations with the operator's language model about Keen's
records.

``store`` keeps conversations, their messages and uploads, each person's
daily allowances and the retention of conversations; ``model`` sends a
conversation to the configured chat completions API and reads its answer.
The turns themselves, which call Keen's MCP tools, run in ``app.api.chat``.
"""
