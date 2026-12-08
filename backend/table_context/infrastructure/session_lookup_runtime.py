"""Django composition for trusted active TableSession lookup."""
from table_context.application.session_lookup import ResolveActiveTableSession
from table_context.infrastructure.session_lookup import DjangoActiveTableSessionReader


def build_resolve_active_table_session() -> ResolveActiveTableSession:
    from table_context.infrastructure.runtime import DjangoClock

    return ResolveActiveTableSession(
        sessions=DjangoActiveTableSessionReader(),
        clock=DjangoClock(),
    )
