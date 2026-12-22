"""Django persistence adapter for session-owned cart drafts."""
from uuid import UUID
from django.db import transaction
from django.utils import timezone
from products.application.cart_draft import (
    CartContextUnavailable, CartDraftItemInput, CartDraftItemRead, CartDraftNotFound,
    CartDraftRead, CartDraftRevisionConflict, CartMenuItemUnavailable,
)
from products.models import CartDraft, CartDraftItem, MenuItem
from table_context.models import TableSession


class DjangoCartDraftRepository:
    @staticmethod
    def _to_read(draft: CartDraft) -> CartDraftRead:
        rows = draft.items.select_related("menu_item").order_by("menu_item_id")
        return CartDraftRead(
            draft_ref=str(draft.public_id), revision=draft.revision, state=draft.state.upper(),
            expires_at=draft.expires_at,
            items=tuple(CartDraftItemRead(row.menu_item_id, row.menu_item.name, row.quantity) for row in rows),
        )

    def create_or_get(self, *, business_id: int, table_session_id: int) -> CartDraftRead:
        now = timezone.now()
        with transaction.atomic():
            session = (
                TableSession.objects.select_for_update(of=("self",))
                .select_related("qr_credential__table")
                .filter(
                    pk=table_session_id, revoked_at__isnull=True, expires_at__gt=now,
                    session_token_digest__isnull=False, session_key_version__isnull=False,
                    token_issued_at__isnull=False, qr_credential__revoked_at__isnull=True,
                    qr_credential__table__business_id=business_id,
                    qr_credential__table__is_active=True,
                    qr_credential__table__business__is_active=True,
                ).first()
            )
            if session is None: raise CartContextUnavailable
            draft, _created = CartDraft.objects.get_or_create(
                table_session_id=session.pk,
                defaults={"business_id": business_id, "expires_at": session.expires_at},
            )
            draft = CartDraft.objects.select_for_update().get(pk=draft.pk)
            if draft.business_id != business_id or draft.state != CartDraft.State.DRAFT or draft.expires_at <= now:
                raise CartDraftNotFound
            return self._to_read(draft)

    def replace_items(self, *, business_id: int, table_session_id: int, draft_ref: UUID,
                      expected_revision: int, items: tuple[CartDraftItemInput, ...]) -> CartDraftRead:
        now = timezone.now()
        with transaction.atomic():
            draft = CartDraft.objects.select_for_update().filter(
                public_id=draft_ref, business_id=business_id, table_session_id=table_session_id,
                state=CartDraft.State.DRAFT, expires_at__gt=now,
            ).first()
            if draft is None: raise CartDraftNotFound
            if draft.revision != expected_revision: raise CartDraftRevisionConflict
            item_ids = [item.menu_item_id for item in items]
            menu_items = list(
                MenuItem.objects.select_related("menu").select_for_update(of=("self", "menu"))
                .filter(pk__in=item_ids, business_id=business_id, menu__business_id=business_id,
                        menu__is_active=True, is_available=True).order_by("pk")
            )
            if len(menu_items) != len(item_ids): raise CartMenuItemUnavailable
            draft.items.all().delete()
            CartDraftItem.objects.bulk_create([
                CartDraftItem(draft=draft, menu_item_id=item.menu_item_id, quantity=item.quantity)
                for item in items
            ])
            draft.revision += 1
            draft.save(update_fields=("revision", "updated_at"))
            return self._to_read(draft)
