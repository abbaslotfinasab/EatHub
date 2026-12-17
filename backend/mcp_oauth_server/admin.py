from django.contrib import admin, messages

from mcp_oauth_server.client_lifecycle import (
    activate_client,
    disable_client,
    retire_client,
)
from mcp_oauth_server.models import OAuthClient, OAuthClientAuditEvent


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
        # Provisioning must go through the transactional lifecycle service.
        return False

    def has_change_permission(self, request, obj=None):
        # Lifecycle mutations are service-only; admin is an audit/read surface.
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
