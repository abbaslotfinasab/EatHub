"""Django adapter from the MCP guest resolver to TableContext services.

This is production runtime adapter: the caller must first validate the signed OAuth
principal mode and session binding. Imports are lazy so the provider-neutral
MCP contract suite does not require Django merely to import this adapter.
"""
class DjangoTableSessionLookup:
    def resolve(self, *, table_session_id: str):
        from table_context.services import TableContextInvalid, resolve_table_session_id

        try:
            return resolve_table_session_id(table_session_id)
        except TableContextInvalid:
            return None
