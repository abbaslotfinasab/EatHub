from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import path

from mcp_oauth_server.client_lifecycle import (
    activate_client,
    disable_client,
    retire_client,
)
from mcp_oauth_server.models import (
    OAuthClient,
    OAuthClientAuditEvent,
    OAuthSigningKey,
    OAuthSigningKeyAuditEvent,
    OAuthSigningKeyRotationAuditEvent,
)
from mcp_oauth_server.signing_key_lifecycle import (
    reencrypt_signing_keys_for_root_rotation,
)
from mcp_oauth_server.signing_key_verification import verify_signing_key_ring


class RootKeyOperationForm(forms.Form):
    operation = forms.ChoiceField(
        choices=(("verify", "Read-only verification"), ("rotate", "Re-encrypt key ring")),
    )
    source_root_key_version = forms.IntegerField(min_value=1, required=False)
    target_root_key_version = forms.IntegerField(min_value=1, required=False)
    confirmation = forms.CharField(max_length=32)

    def clean(self):
        cleaned = super().clean()
        operation = cleaned.get("operation")
        expected = "VERIFY SIGNING KEYS" if operation == "verify" else "ROTATE SIGNING KEYS"
        if cleaned.get("confirmation") != expected:
            self.add_error("confirmation", "Enter the exact confirmation phrase for this operation.")
        if operation == "rotate":
            source = cleaned.get("source_root_key_version")
            target = cleaned.get("target_root_key_version")
            if source is not None and target is not None and source == target:
                self.add_error("target_root_key_version", "Source and target versions must differ.")
            if source is None:
                self.add_error("source_root_key_version", "A source version is required for rotation.")
            if target is None:
                self.add_error("target_root_key_version", "A target version is required for rotation.")
        return cleaned


class OAuthClientAuditEventInline(admin.TabularInline):
    model = OAuthClientAuditEvent
    extra = 0
    can_delete = False
    readonly_fields = ("actor", "action", "from_status", "to_status", "details", "created_at")


@admin.register(OAuthClient)
class OAuthClientAdmin(admin.ModelAdmin):
    list_display = ("display_name", "client_id", "environment", "status", "owner", "updated_at")
    list_filter = ("status", "environment")
    search_fields = ("display_name", "client_id", "owner__email")
    readonly_fields = (
        "client_id", "owner", "business", "environment", "status", "redirect_uris",
        "resource_audiences", "allowed_scopes", "require_consent", "dot_application",
        "created_by", "updated_by", "disabled_reason", "retired_at", "version",
        "created_at", "updated_at",
    )
    inlines = (OAuthClientAuditEventInline,)
    actions = ("activate_pending_clients", "disable_active_clients", "retire_inactive_clients")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return super().has_view_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False

    def has_manage_oauth_clients_permission(self, request):
        return request.user.has_perm("mcp_oauth_server.manage_oauth_clients")

    @admin.action(description="Activate selected pending OAuth clients", permissions=["manage_oauth_clients"])
    def activate_pending_clients(self, request, queryset):
        for client in queryset.filter(status=OAuthClient.Status.PENDING):
            activate_client(actor=request.user, client_id=client.client_id)
        self.message_user(request, "Pending OAuth clients activated through the lifecycle service.", messages.SUCCESS)

    @admin.action(description="Disable selected active OAuth clients", permissions=["manage_oauth_clients"])
    def disable_active_clients(self, request, queryset):
        for client in queryset.filter(status=OAuthClient.Status.ACTIVE):
            disable_client(
                actor=request.user,
                client_id=client.client_id,
                reason=f"Disabled by {request.user.get_username()} via Django admin.",
            )
        self.message_user(request, "Active OAuth clients disabled through the lifecycle service.", messages.SUCCESS)

    @admin.action(description="Retire selected pending or disabled OAuth clients", permissions=["manage_oauth_clients"])
    def retire_inactive_clients(self, request, queryset):
        eligible = queryset.filter(status__in=(OAuthClient.Status.PENDING, OAuthClient.Status.DISABLED))
        for client in eligible:
            retire_client(actor=request.user, client_id=client.client_id)
        self.message_user(request, "Eligible OAuth clients retired through the lifecycle service.", messages.SUCCESS)


@admin.register(OAuthClientAuditEvent)
class OAuthClientAuditEventAdmin(admin.ModelAdmin):
    list_display = ("client", "action", "actor", "created_at")
    list_filter = ("action", "created_at")
    search_fields = ("client__client_id", "client__display_name", "actor__email")
    readonly_fields = ("client", "actor", "action", "from_status", "to_status", "details", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return super().has_view_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OAuthSigningKey)
class OAuthSigningKeyAdmin(admin.ModelAdmin):
    change_list_template = "admin/mcp_oauth_server/oauthsigningkey/change_list.html"
    list_display = ("key_id", "algorithm", "status", "root_key_version", "encryption_key_version", "created_at")
    list_filter = ("status", "root_key_version", "encryption_key_version")
    readonly_fields = (
        "key_id", "algorithm", "public_jwk",
        "encryption_key_version", "root_key_version", "status", "created_by",
        "activated_by", "retired_by", "created_at", "updated_at",
        "activated_at", "retired_at", "revoked_at", "verify_until",
    )

    def has_add_permission(self, request):
        return False

    def has_module_permission(self, request):
        return request.user.has_perm("mcp_oauth_server.manage_oauth_signing_keys")

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm("mcp_oauth_server.manage_oauth_signing_keys")

    def has_change_permission(self, request, obj=None):
        return self.has_view_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False

    def get_urls(self):
        custom = [
            path(
                "root-key-operations/",
                self.admin_site.admin_view(self.root_key_operations),
                name="mcp_oauth_server_oauthsigningkey_root_key_operations",
            )
        ]
        return custom + super().get_urls()

    def root_key_operations(self, request):
        if not request.user.has_perm("mcp_oauth_server.manage_oauth_signing_keys"):
            raise PermissionDenied
        form = RootKeyOperationForm(request.POST or None)
        result = None
        if request.method == "POST" and form.is_valid():
            values = form.cleaned_data
            try:
                if values["operation"] == "verify":
                    result = verify_signing_key_ring(actor=request.user)
                else:
                    result = reencrypt_signing_keys_for_root_rotation(
                        actor=request.user,
                        source_root_key_version=values["source_root_key_version"],
                        target_root_key_version=values["target_root_key_version"],
                    )
            except Exception:
                # Do not expose cryptographic, database, or secret-resolution details.
                self.message_user(
                    request,
                    "The signing-key operation failed. Verify database and runtime state before attempting another operation.",
                    level=messages.ERROR,
                )
                # A failed rotation is atomic, but still use PRG to avoid
                # accidental repeated attempts on browser refresh.
                return redirect("admin:mcp_oauth_server_oauthsigningkey_root_key_operations")
            else:
                summary = ", ".join(f"{key}={value}" for key, value in result.items())
                self.message_user(
                    request,
                    f"Signing-key operation completed: {summary}",
                    level=messages.SUCCESS,
                )
                # Post/Redirect/Get prevents browser refresh from replaying a rotation POST.
                return redirect("admin:mcp_oauth_server_oauthsigningkey_root_key_operations")
        return render(
            request,
            "admin/mcp_oauth_server/oauthsigningkey/root_key_operations.html",
            {"title": "OAuth signing-key operations", "form": form},
        )


@admin.register(OAuthSigningKeyAuditEvent)
class OAuthSigningKeyAuditEventAdmin(admin.ModelAdmin):
    list_display = ("key", "action", "actor", "created_at")
    list_filter = ("action", "created_at")
    readonly_fields = ("key", "actor", "action", "details", "created_at")

    def has_add_permission(self, request):
        return False

    def has_module_permission(self, request):
        return request.user.has_perm("mcp_oauth_server.manage_oauth_signing_keys")

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm("mcp_oauth_server.manage_oauth_signing_keys")

    def has_change_permission(self, request, obj=None):
        return self.has_view_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OAuthSigningKeyRotationAuditEvent)
class OAuthSigningKeyRotationAuditEventAdmin(admin.ModelAdmin):
    list_display = ("action", "source_root_key_version", "target_root_key_version", "changed_key_count", "actor", "created_at")
    list_filter = ("action", "created_at")
    readonly_fields = ("action", "source_root_key_version", "target_root_key_version", "changed_key_count", "actor", "created_at")

    def has_add_permission(self, request):
        return False

    def has_module_permission(self, request):
        return request.user.has_perm("mcp_oauth_server.manage_oauth_signing_keys")

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm("mcp_oauth_server.manage_oauth_signing_keys")

    def has_change_permission(self, request, obj=None):
        return self.has_view_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False
