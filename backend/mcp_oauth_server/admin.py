from django.contrib import admin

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

    def has_add_permission(self, request):
        # Provisioning must go through the transactional lifecycle service.
        return False

    def has_change_permission(self, request, obj=None):
        # Lifecycle mutations are service-only; admin is an audit/read surface.
        return super().has_view_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False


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
