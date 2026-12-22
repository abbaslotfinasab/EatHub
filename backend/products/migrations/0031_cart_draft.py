import uuid
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("products","0030_order_payment_event"),("table_context","0001_initial")]
    operations = [
        migrations.CreateModel(name="CartDraft",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("created_at",models.DateTimeField(auto_now_add=True)),("updated_at",models.DateTimeField(auto_now=True)),
            ("public_id",models.UUIDField(default=uuid.uuid4,editable=False,unique=True)),
            ("revision",models.PositiveIntegerField(default=1)),
            ("state",models.CharField(choices=[("draft","Draft")],default="draft",max_length=16)),
            ("expires_at",models.DateTimeField()),
            ("business",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name="cart_drafts",to="accounts.business")),
            ("table_session",models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,related_name="cart_draft",to="table_context.tablesession")),
        ],options={"db_table":"products_cart_draft"}),
        migrations.AddConstraint(model_name="cartdraft",constraint=models.CheckConstraint(condition=models.Q(revision__gte=1),name="cart_draft_revision_ck")),
        migrations.AddIndex(model_name="cartdraft",index=models.Index(fields=["business","state","expires_at"],name="cart_draft_bus_state_ix")),
        migrations.CreateModel(name="CartDraftItem",fields=[
            ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
            ("created_at",models.DateTimeField(auto_now_add=True)),("updated_at",models.DateTimeField(auto_now=True)),
            ("quantity",models.PositiveSmallIntegerField()),
            ("draft",models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name="items",to="products.cartdraft")),
            ("menu_item",models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name="cart_draft_items",to="products.menuitem")),
        ],options={"db_table":"products_cart_draft_item"}),
        migrations.AddConstraint(model_name="cartdraftitem",constraint=models.UniqueConstraint(fields=("draft","menu_item"),name="cart_item_draft_menu_uq")),
        migrations.AddConstraint(model_name="cartdraftitem",constraint=models.CheckConstraint(condition=models.Q(quantity__gte=1,quantity__lte=99),name="cart_item_qty_range_ck")),
        migrations.AddIndex(model_name="cartdraftitem",index=models.Index(fields=["draft","menu_item"],name="cart_item_draft_menu_ix")),
    ]
