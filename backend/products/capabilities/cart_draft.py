"""Customer cart draft capabilities, guarded by trusted TableSession context."""
from capabilities.registry import CapabilityDefinition, CapabilityRegistry
from capabilities.types import (
    ActorType, Availability, CapabilityError, ConfirmationMode, Effect,
    GuestWriteMode, IdempotencyMode, Risk, TenantMode,
)
from products.application.cart_draft import (
    CartContextUnavailable, CartDraftNotFound, CartDraftRevisionConflict, CartItemsInvalid,
    CartMenuItemUnavailable, CartDraftItemInput, CreateCartDraft, UpdateCartDraft,
)
from products.infrastructure.django.cart_draft_repository import DjangoCartDraftRepository


CREATE_INPUT_SCHEMA = {"$schema":"https://json-schema.org/draft/2020-12/schema","type":"object","additionalProperties":False,"properties":{}}
UPDATE_INPUT_SCHEMA = {
    "$schema":"https://json-schema.org/draft/2020-12/schema","type":"object","additionalProperties":False,
    "required":["draft_ref","expected_revision","items"],
    "properties":{
        "draft_ref":{"type":"string","format":"uuid"},
        "expected_revision":{"type":"integer","minimum":1},
        "items":{"type":"array","maxItems":50,"items":{
            "type":"object","additionalProperties":False,"required":["menu_item_id","quantity"],
            "properties":{"menu_item_id":{"type":"integer","minimum":1},"quantity":{"type":"integer","minimum":1,"maximum":99}}
        }}
    }
}
OUTPUT_SCHEMA = {
    "$schema":"https://json-schema.org/draft/2020-12/schema","type":"object","additionalProperties":False,
    "required":["draft_ref","revision","status","expires_at","items"],
    "properties":{
        "draft_ref":{"type":"string","format":"uuid"},"revision":{"type":"integer","minimum":1},
        "status":{"const":"DRAFT"},"expires_at":{"type":"string","format":"date-time"},
        "items":{"type":"array","maxItems":50,"items":{
            "type":"object","additionalProperties":False,"required":["menu_item_id","name","quantity"],
            "properties":{"menu_item_id":{"type":"integer","minimum":1},"name":{"type":"string","minLength":1,"maxLength":120},"quantity":{"type":"integer","minimum":1,"maximum":99}}
        }}
    }
}


def _tenant_ids(context):
    business_id, session_id = context.tenant.business_id, context.tenant.table_session_id
    if (not isinstance(business_id,str) or not business_id.isascii() or not business_id.isdecimal() or int(business_id)<1
        or not isinstance(session_id,str) or not session_id.isascii() or not session_id.isdecimal() or int(session_id)<1):
        raise CapabilityError("TENANT_CONTEXT_INVALID","A valid table session is required.")
    return int(business_id), int(session_id)


def _output(result):
    return {"draft_ref":result.draft_ref,"revision":result.revision,"status":result.state,
            "expires_at":result.expires_at.isoformat(),
            "items":[{"menu_item_id":i.menu_item_id,"name":i.name,"quantity":i.quantity} for i in result.items]}


def _map_error(error):
    if isinstance(error,CartContextUnavailable): return CapabilityError("TENANT_CONTEXT_INVALID","A valid table session is required.")
    if isinstance(error,CartDraftNotFound): return CapabilityError("DRAFT_NOT_FOUND","The cart draft is unavailable.")
    if isinstance(error,CartDraftRevisionConflict): return CapabilityError("DRAFT_REVISION_CONFLICT","The cart changed; refresh it before updating.")
    if isinstance(error,CartMenuItemUnavailable): return CapabilityError("MENU_ITEM_UNAVAILABLE","One or more selected menu items are unavailable.")
    if isinstance(error,CartItemsInvalid): return CapabilityError("VALIDATION_ERROR",str(error))
    return CapabilityError("INTERNAL_ERROR","The cart could not be updated.",retryable=True)


def _definition(*,capability_id,summary,description,input_schema,handler):
    return CapabilityDefinition(
        capability_id=capability_id,version="1.0.0",summary=summary,description=description,
        input_schema=input_schema,output_schema=OUTPUT_SCHEMA,handler=handler,
        allowed_actor_types=frozenset({ActorType.ANONYMOUS_CUSTOMER,ActorType.CUSTOMER}),
        tenant_mode=TenantMode.TABLE_SESSION,effect=Effect.WRITE,risk=Risk.MEDIUM,
        confirmation=ConfirmationMode.NONE,idempotency=IdempotencyMode.REQUIRED,
        allowed_disclosure_purposes=frozenset({"customer_cart_management"}),
        rate_limit_class="guest_cart_write",availability=Availability.IMPLEMENTED,
        guest_write_mode=GuestWriteMode.DATABASE_ONLY,
    )


def build_cart_create_draft_capability(*,repository=None):
    repo=repository or DjangoCartDraftRepository()
    def handler(_payload,context):
        business_id,session_id=_tenant_ids(context)
        try: return _output(CreateCartDraft(repo).execute(business_id=business_id,table_session_id=session_id))
        except (CartContextUnavailable,CartDraftNotFound,CartDraftRevisionConflict,CartMenuItemUnavailable,CartItemsInvalid) as error:
            raise _map_error(error) from error
    return _definition(capability_id="cart.create_draft",summary="Create or retrieve the current table-session cart draft",
        description="Creates one empty cart draft for the verified table session, or returns its existing draft.",
        input_schema=CREATE_INPUT_SCHEMA,handler=handler)


def build_cart_update_capability(*,repository=None):
    repo=repository or DjangoCartDraftRepository()
    def handler(payload,context):
        business_id,session_id=_tenant_ids(context)
        items=tuple(CartDraftItemInput(menu_item_id=i["menu_item_id"],quantity=i["quantity"]) for i in payload["items"])
        try:
            return _output(UpdateCartDraft(repo).execute(business_id=business_id,table_session_id=session_id,
                draft_ref=payload["draft_ref"],expected_revision=payload["expected_revision"],items=items))
        except (CartContextUnavailable,CartDraftNotFound,CartDraftRevisionConflict,CartMenuItemUnavailable,CartItemsInvalid) as error:
            raise _map_error(error) from error
    return _definition(capability_id="cart.update",summary="Replace the items in the current table-session cart draft",
        description="Updates a draft owned by the verified table session using available same-business menu items and an expected revision.",
        input_schema=UPDATE_INPUT_SCHEMA,handler=handler)


def build_customer_table_session_capability_registry(*,menu_repository=None,cart_repository=None):
    from products.capabilities.menu_search import build_guest_menu_search_capability
    registry=CapabilityRegistry()
    registry.register(build_guest_menu_search_capability(repository=menu_repository))
    registry.register(build_cart_create_draft_capability(repository=cart_repository))
    registry.register(build_cart_update_capability(repository=cart_repository))
    return registry
