"""Canonical application services for a mutable, session-owned cart draft."""
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID


class CartContextUnavailable(Exception): pass
class CartDraftNotFound(Exception): pass
class CartDraftRevisionConflict(Exception): pass
class CartMenuItemUnavailable(Exception): pass
class CartItemsInvalid(Exception): pass


@dataclass(frozen=True)
class CartDraftItemInput:
    menu_item_id: int
    quantity: int


@dataclass(frozen=True)
class CartDraftItemRead:
    menu_item_id: int
    name: str
    quantity: int


@dataclass(frozen=True)
class CartDraftRead:
    draft_ref: str
    revision: int
    state: str
    expires_at: datetime
    items: tuple[CartDraftItemRead, ...]


class CartDraftRepository(Protocol):
    def create_or_get(self, *, business_id: int, table_session_id: int) -> CartDraftRead: ...
    def replace_items(self, *, business_id: int, table_session_id: int, draft_ref: UUID,
                      expected_revision: int, items: tuple[CartDraftItemInput, ...]) -> CartDraftRead: ...


class CreateCartDraft:
    def __init__(self, repository: CartDraftRepository): self._repository = repository

    def execute(self, *, business_id: int, table_session_id: int) -> CartDraftRead:
        return self._repository.create_or_get(business_id=business_id, table_session_id=table_session_id)


class UpdateCartDraft:
    MAX_ITEMS = 50
    MAX_QUANTITY = 99

    def __init__(self, repository: CartDraftRepository): self._repository = repository

    def execute(self, *, business_id: int, table_session_id: int, draft_ref: str,
                expected_revision: int, items: tuple[CartDraftItemInput, ...]) -> CartDraftRead:
        try:
            parsed_ref = UUID(draft_ref)
        except (TypeError, ValueError, AttributeError) as error:
            raise CartDraftNotFound from error
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 1:
            raise CartItemsInvalid("A positive expected revision is required.")
        if not isinstance(items, tuple) or len(items) > self.MAX_ITEMS:
            raise CartItemsInvalid("A cart can contain at most 50 items.")
        seen: set[int] = set()
        for item in items:
            if (isinstance(item.menu_item_id, bool) or not isinstance(item.menu_item_id, int)
                or item.menu_item_id < 1 or isinstance(item.quantity, bool)
                or not isinstance(item.quantity, int) or not 1 <= item.quantity <= self.MAX_QUANTITY
                or item.menu_item_id in seen):
                raise CartItemsInvalid("Menu item IDs must be unique and quantities must be between 1 and 99.")
            seen.add(item.menu_item_id)
        return self._repository.replace_items(
            business_id=business_id, table_session_id=table_session_id, draft_ref=parsed_ref,
            expected_revision=expected_revision, items=items,
        )
