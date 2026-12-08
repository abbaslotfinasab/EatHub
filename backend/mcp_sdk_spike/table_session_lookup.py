"""Django adapter from the MCP guest resolver to TableContext services.

This is composition-only: the caller must first validate the signed OAuth
principal mode and session binding. The adapter exposes no ORM model or secret.
"""
from table_context.services import TableContextInvalid, resolve_table_session_id


class DjangoTableSessionLookup:
    def resolve(self, *, table_session_id: str):
        try:
            return resolve_table_session_id(table_session_id)
        except TableContextInvalid:
            return None
