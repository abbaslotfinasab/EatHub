from django.core.files.storage import default_storage
from rest_framework import serializers

from accounts.models import Business
from accounts.currency import validate_iso_4217_currency


class BusinessCreateSerializer(serializers.ModelSerializer):
    default_currency = serializers.CharField(required=True, validators=[validate_iso_4217_currency])
    logo = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    class Meta:
        model = Business
        fields = ["name", "number", "address", "logo", "default_currency"]

    def validate_logo(self, value):
        if value in (None, ""):
            return value
        if not value.startswith(f"uploads/businesses/logos/{self.context['request'].user.pk}/") or ".." in value.split("/"):
            raise serializers.ValidationError("مسیر لوگوی کسب‌وکار معتبر نیست.")
        if not default_storage.exists(value):
            raise serializers.ValidationError("لوگوی آپلودشده پیدا نشد.")
        return value


class BusinessSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    slug = serializers.CharField()
    logo = serializers.SerializerMethodField()
    number = serializers.CharField(allow_blank=True, allow_null=True)
    address = serializers.CharField(allow_blank=True)
    default_currency = serializers.CharField(allow_null=True, allow_blank=True)

    def get_logo(self, obj):
        logo_url = getattr(obj, "logo_url", None)
        if logo_url is None:
            logo = getattr(obj, "logo", None)
            logo_url = logo.url if logo else None
        request = self.context.get("request")
        if logo_url and request is not None:
            return request.build_absolute_uri(logo_url)
        return logo_url


class BusinessProfileUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(required=False, max_length=255)
    number = serializers.CharField(required=False, allow_blank=True, max_length=20)
    address = serializers.CharField(required=False, allow_blank=True)
    default_currency = serializers.CharField(required=False, validators=[validate_iso_4217_currency])
    logo = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    def validate_logo(self, value):
        if value in (None, ""):
            return None
        user_id = self.context["request"].user.pk
        if not value.startswith(f"uploads/businesses/logos/{user_id}/") or ".." in value.split("/"):
            raise serializers.ValidationError("مسیر لوگوی کسب‌وکار معتبر نیست.")
        if not default_storage.exists(value):
            raise serializers.ValidationError("لوگوی آپلودشده پیدا نشد.")
        return value


class BusinessInventorySettingsSerializer(serializers.Serializer):
    inventory_enabled = serializers.BooleanField(required=False)
