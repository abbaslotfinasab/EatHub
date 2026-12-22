from datetime import timedelta
from decimal import Decimal
from django.test import TestCase
from django.utils import timezone
from accounts.models import Business
from capabilities.django_composition import build_django_capability_dispatcher
from capabilities.types import ActorContext,ActorType,ExecutionContext,TenantContext,CapabilityError
from products.capabilities.cart_draft import build_customer_table_session_capability_registry
from products.models import CartDraft,CartDraftItem,Menu,MenuItem
from table_context.models import Table,TableQrCredential,TableSession


class AllowRateLimiter:
    def check(self,**_kwargs): return None


class CartDraftCapabilityTests(TestCase):
    def setUp(self):
        self.business=Business.objects.create(name="Cart Business")
        self.other_business=Business.objects.create(name="Other Cart Business")
        self.menu=Menu.objects.create(business=self.business,name="Lunch",category="Food",is_active=True)
        self.other_menu=Menu.objects.create(business=self.other_business,name="Other",category="Food",is_active=True)
        self.soup=MenuItem.objects.create(business=self.business,menu=self.menu,name="Soup",price=Decimal("8.50"),is_available=True)
        self.burger=MenuItem.objects.create(business=self.business,menu=self.menu,name="Burger",price=Decimal("12.00"),is_available=True)
        self.foreign=MenuItem.objects.create(business=self.other_business,menu=self.other_menu,name="Foreign",price=Decimal("5.00"),is_available=True)
        self.unavailable=MenuItem.objects.create(business=self.business,menu=self.menu,name="Sold out",price=Decimal("4.00"),is_available=False)
        self.table=Table.objects.create(business=self.business,label="A-1")
        self.credential=TableQrCredential.objects.create(table=self.table,token_digest="a"*64,key_version="v1",issued_at=timezone.now())
        self.session=TableSession.objects.create(qr_credential=self.credential,session_token_digest="b"*64,session_key_version="v1",token_issued_at=timezone.now(),expires_at=timezone.now()+timedelta(minutes=60))
        self.other_table=Table.objects.create(business=self.other_business,label="B-1")
        self.other_credential=TableQrCredential.objects.create(table=self.other_table,token_digest="c"*64,key_version="v1",issued_at=timezone.now())
        self.other_session=TableSession.objects.create(qr_credential=self.other_credential,session_token_digest="d"*64,session_key_version="v1",token_issued_at=timezone.now(),expires_at=timezone.now()+timedelta(minutes=60))
        self.dispatcher=build_django_capability_dispatcher(registry=build_customer_table_session_capability_registry(),rate_limiter=AllowRateLimiter())

    def context(self,request_id,key,*,business=None,session=None,actor_type=ActorType.ANONYMOUS_CUSTOMER):
        business=business or self.business; session=session or self.session
        actor_id=f"table-session:{session.pk}" if actor_type==ActorType.ANONYMOUS_CUSTOMER else "customer:trusted-123"
        return ExecutionContext(actor=ActorContext(actor_type=actor_type,actor_id=actor_id),
            tenant=TenantContext(business_id=str(business.pk),table_session_id=str(session.pk)),
            channel="mcp",disclosure_purpose="customer_cart_management",request_id=request_id,
            correlation_id=request_id,idempotency_key=key)

    def create_draft(self,suffix="1",actor_type=ActorType.ANONYMOUS_CUSTOMER):
        return self.dispatcher.invoke(capability_id="cart.create_draft",version="1.0.0",input_data={},
            context=self.context(f"create-{suffix}",f"create-key-{suffix}",actor_type=actor_type))

    def update(self,draft_ref,revision,items,request_id,key,actor_type=ActorType.ANONYMOUS_CUSTOMER):
        return self.dispatcher.invoke(capability_id="cart.update",version="1.0.0",
            input_data={"draft_ref":draft_ref,"expected_revision":revision,"items":items},
            context=self.context(request_id,key,actor_type=actor_type))

    def test_create_returns_one_session_owned_empty_draft(self):
        first=self.create_draft(); second=self.create_draft("2")
        self.assertEqual(first.data["draft_ref"],second.data["draft_ref"])
        self.assertEqual(first.data["revision"],1); self.assertEqual(first.data["status"],"DRAFT")
        self.assertEqual(first.data["items"],[])
        self.assertEqual(CartDraft.objects.filter(table_session=self.session).count(),1)

    def test_update_replaces_items_and_increments_revision(self):
        created=self.create_draft()
        updated=self.update(created.data["draft_ref"],1,[{"menu_item_id":self.soup.pk,"quantity":2},{"menu_item_id":self.burger.pk,"quantity":1}],"update-1","update-key-1")
        self.assertEqual(updated.data["revision"],2)
        # Repository output is intentionally deterministic by menu_item_id.
        self.assertEqual([(r["menu_item_id"],r["quantity"]) for r in updated.data["items"]],[(self.soup.pk,2),(self.burger.pk,1)])
        self.assertEqual(CartDraftItem.objects.filter(draft__public_id=created.data["draft_ref"]).count(),2)

    def test_idempotent_update_replay_does_not_increment_twice(self):
        created=self.create_draft("replay"); items=[{"menu_item_id":self.soup.pk,"quantity":2}]
        first=self.update(created.data["draft_ref"],1,items,"replay-1","same-key")
        replay=self.update(created.data["draft_ref"],1,items,"replay-2","same-key")
        self.assertEqual(first.data,replay.data)
        self.assertEqual(CartDraft.objects.get(public_id=created.data["draft_ref"]).revision,2)

    def test_stale_revision_is_rejected(self):
        created=self.create_draft("stale")
        self.update(created.data["draft_ref"],1,[{"menu_item_id":self.soup.pk,"quantity":1}],"first","first-key")
        with self.assertRaises(CapabilityError) as raised:
            self.update(created.data["draft_ref"],1,[{"menu_item_id":self.burger.pk,"quantity":1}],"stale","stale-key")
        self.assertEqual(raised.exception.code,"DRAFT_REVISION_CONFLICT")

    def test_cross_session_foreign_and_unavailable_items_are_rejected(self):
        created=self.create_draft("scope")
        with self.assertRaises(CapabilityError) as raised:
            self.dispatcher.invoke(capability_id="cart.update",version="1.0.0",
                input_data={"draft_ref":created.data["draft_ref"],"expected_revision":1,"items":[{"menu_item_id":self.soup.pk,"quantity":1}]},
                context=self.context("wrong-session","wrong-key",business=self.other_business,session=self.other_session))
        self.assertEqual(raised.exception.code,"DRAFT_NOT_FOUND")
        for item in (self.foreign,self.unavailable):
            with self.assertRaises(CapabilityError) as raised:
                self.update(created.data["draft_ref"],1,[{"menu_item_id":item.pk,"quantity":1}],f"bad-{item.pk}",f"bad-key-{item.pk}")
            self.assertEqual(raised.exception.code,"MENU_ITEM_UNAVAILABLE")
        self.assertEqual(CartDraft.objects.get(public_id=created.data["draft_ref"]).revision,1)
        self.assertFalse(CartDraftItem.objects.filter(draft__public_id=created.data["draft_ref"]).exists())

    def test_linked_customer_actor_can_update_server_bound_session(self):
        created=self.create_draft("customer")
        result=self.update(created.data["draft_ref"],1,[{"menu_item_id":self.soup.pk,"quantity":1}],
            "customer-update","customer-key",ActorType.CUSTOMER)
        self.assertEqual(result.data["revision"],2)

    def test_update_can_clear_cart_and_rejects_duplicate_ids_or_large_quantity(self):
        created=self.create_draft("validation")
        self.update(created.data["draft_ref"],1,[{"menu_item_id":self.soup.pk,"quantity":1}],"add","add-key")
        cleared=self.update(created.data["draft_ref"],2,[],"clear","clear-key")
        self.assertEqual(cleared.data["items"],[]); self.assertEqual(cleared.data["revision"],3)
        for items in ([{"menu_item_id":self.soup.pk,"quantity":1},{"menu_item_id":self.soup.pk,"quantity":2}],
                      [{"menu_item_id":self.soup.pk,"quantity":100}]):
            with self.assertRaises(CapabilityError):
                self.update(created.data["draft_ref"],3,items,f"invalid-{len(items)}-{items[0]['quantity']}",f"invalid-key-{len(items)}-{items[0]['quantity']}")
        self.assertEqual(CartDraft.objects.get(public_id=created.data["draft_ref"]).revision,3)
