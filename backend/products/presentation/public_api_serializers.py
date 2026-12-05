from rest_framework import serializers


class StrictQuerySerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if hasattr(data, "keys"):
            unknown = set(data.keys()) - set(self.fields.keys())
            if unknown:
                raise serializers.ValidationError({
                    key: "Unknown or unsupported query parameter."
                    for key in sorted(unknown)
                })
        return super().to_internal_value(data)


class PublicRestaurantQuerySerializer(StrictQuerySerializer):
    q = serializers.CharField(required=False, allow_blank=False, max_length=120, trim_whitespace=True)
    page = serializers.IntegerField(required=False, min_value=1, default=1)
    page_size = serializers.IntegerField(required=False, min_value=1, max_value=100, default=20)


class PublicMenuItemQuerySerializer(StrictQuerySerializer):
    q = serializers.CharField(required=False, allow_blank=False, max_length=160, trim_whitespace=True)
    category = serializers.CharField(required=False, allow_blank=False, max_length=120, trim_whitespace=True)
    page = serializers.IntegerField(required=False, min_value=1, default=1)
    page_size = serializers.IntegerField(required=False, min_value=1, max_value=100, default=20)


class PublicRestaurantOutputSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    slug = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True, allow_null=True)
    logo = serializers.CharField(read_only=True, allow_null=True)
    address = serializers.CharField(read_only=True, allow_null=True)


class PublicMenuItemOutputSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    menu_id = serializers.IntegerField(read_only=True)
    menu_name = serializers.CharField(read_only=True)
    category = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True, allow_null=True)
    price = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    image_url = serializers.CharField(read_only=True, allow_null=True)
    is_available = serializers.BooleanField(read_only=True)
