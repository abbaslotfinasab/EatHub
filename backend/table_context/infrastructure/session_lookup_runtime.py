"""Django composition for trusted active TableSession lookup."""
from table_context.application.session_lookup import ResolveActiveTableSession
from table_context.infrastructure.repositories import DjangoClock  # type: ignore[attr-defined]
from table_context.infrastructure.session_lookup import DjangoActiveTableSessionReader


def build_resolve_active_table_session() -> ResolveActiveTableSession:
    # Import the canonical clock lazily to keep this composition module small.
    from table_context.infrastructure.runtime import DjangoClock

    return ResolveActiveTableSession(
        sessions=DjangoActiveTableSessionReader(),
        clock=DjangoClock(),
    )
