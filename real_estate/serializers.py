import math
import random
from decimal import Decimal

from rest_framework import serializers

from .models import RealEstateOffer

DEFAULT_PRIVACY_RADIUS = 400
MIN_PRIVACY_RADIUS = 200
MAX_PRIVACY_RADIUS = 800
MAX_GALLERY_IMAGES = 5


def _image_src(obj):
    return obj.public_image_url or None


def _normalize_image_url(value) -> str:
    if value is None:
        return ""
    url = str(value).strip()
    if not url:
        return ""
    if not (url.startswith("http://") or url.startswith("https://")):
        raise serializers.ValidationError(
            "Cada imagen debe ser una URL http(s) válida."
        )
    return url


def _normalize_gallery(urls) -> list[str]:
    cleaned: list[str] = []
    for item in urls or []:
        url = _normalize_image_url(item)
        if url and url not in cleaned:
            cleaned.append(url)
        if len(cleaned) > MAX_GALLERY_IMAGES:
            raise serializers.ValidationError(
                f"Máximo {MAX_GALLERY_IMAGES} imágenes por publicación."
            )
    return cleaned


def _offset_coordinates(lat: float, lng: float, radius_m: int) -> tuple[float, float]:
    """Desplaza el punto dentro de ~50% del radio para no centrar el círculo en la puerta."""
    if radius_m <= 0:
        return lat, lng
    # ~111_320 m por grado de latitud
    max_offset_m = max(40.0, radius_m * 0.45)
    distance_m = random.uniform(max_offset_m * 0.35, max_offset_m)
    bearing = random.uniform(0, 2 * math.pi)
    dlat = (distance_m * math.cos(bearing)) / 111_320.0
    cos_lat = math.cos(math.radians(lat)) or 1e-6
    dlng = (distance_m * math.sin(bearing)) / (111_320.0 * cos_lat)
    return lat + dlat, lng + dlng


def _as_decimal_coord(value) -> Decimal | None:
    if value is None or value == "":
        return None
    return Decimal(str(round(float(value), 6)))


class RealEstateOfferListSerializer(serializers.ModelSerializer):
    """
    Serializer para listado de ofertas de bienes raíces (campos esenciales públicos).
    """

    days_remaining = serializers.IntegerField(read_only=True)
    is_expired = serializers.BooleanField(read_only=True)
    posted_by_name = serializers.CharField(source="posted_by.full_name", read_only=True)
    posted_by = serializers.UUIDField(source="posted_by_id", read_only=True)
    image = serializers.SerializerMethodField()
    images = serializers.SerializerMethodField()

    class Meta:
        model = RealEstateOffer
        fields = [
            "id",
            "title",
            "price",
            "currency",
            "image",
            "images",
            "location",
            "latitude",
            "longitude",
            "is_approximate_location",
            "privacy_radius_meters",
            "category",
            "property_type",
            "posted_at",
            "expires_at",
            "days_remaining",
            "is_expired",
            "is_active",
            "is_featured",
            "posted_by_name",
            "posted_by",
            "views_count",
        ]

    def get_image(self, obj):
        return _image_src(obj)

    def get_images(self, obj):
        return obj.gallery_urls


class RealEstateOfferDetailSerializer(serializers.ModelSerializer):
    """
    Serializer para detalle completo de una propiedad de bienes raíces.
    """

    days_remaining = serializers.IntegerField(read_only=True)
    is_expired = serializers.BooleanField(read_only=True)
    posted_by_name = serializers.CharField(source="posted_by.full_name", read_only=True)
    organization_name = serializers.CharField(source="organization.name", read_only=True)
    image = serializers.SerializerMethodField()
    images = serializers.SerializerMethodField()

    class Meta:
        model = RealEstateOffer
        fields = "__all__"

    def get_image(self, obj):
        return _image_src(obj)

    def get_images(self, obj):
        return obj.gallery_urls


class RealEstateOfferCreateUpdateSerializer(serializers.ModelSerializer):
    """
    Serializer para crear o actualizar una oferta de bienes raíces (solo managers).
    `images` acepta hasta 5 URLs HTTPS. `image` (legacy) se mapea a la portada.
    """

    image = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=500,
    )
    images = serializers.ListField(
        child=serializers.CharField(allow_blank=False, max_length=500),
        required=False,
        allow_empty=True,
    )
    latitude = serializers.FloatField(required=False, allow_null=True)
    longitude = serializers.FloatField(required=False, allow_null=True)
    is_approximate_location = serializers.BooleanField(required=False, default=True)
    privacy_radius_meters = serializers.IntegerField(
        required=False,
        min_value=MIN_PRIVACY_RADIUS,
        max_value=MAX_PRIVACY_RADIUS,
        default=DEFAULT_PRIVACY_RADIUS,
    )

    class Meta:
        model = RealEstateOffer
        fields = [
            "id",
            "title",
            "description",
            "price",
            "currency",
            "image",
            "images",
            "location",
            "latitude",
            "longitude",
            "is_approximate_location",
            "privacy_radius_meters",
            "category",
            "property_type",
            "contact_name",
            "contact_phone",
            "contact_email",
            "is_featured",
        ]
        read_only_fields = ["id"]

    def validate_price(self, value):
        if value is not None and value <= 0:
            raise serializers.ValidationError("El precio debe ser mayor a cero.")
        return value

    def validate_image(self, value):
        return _normalize_image_url(value)

    def validate_images(self, value):
        return _normalize_gallery(value)

    def validate(self, attrs):
        if "latitude" in attrs or "longitude" in attrs:
            lat = attrs.get("latitude")
            lng = attrs.get("longitude")
            if (lat is None) != (lng is None):
                raise serializers.ValidationError(
                    {"latitude": "Debes enviar latitude y longitude juntos."}
                )
            if lat is not None:
                if not (-90 <= float(lat) <= 90):
                    raise serializers.ValidationError({"latitude": "Latitud inválida."})
                if not (-180 <= float(lng) <= 180):
                    raise serializers.ValidationError({"longitude": "Longitud inválida."})

        # Compat: si solo llega `image`, construir galería de 1 elemento.
        if "images" not in attrs and "image" in attrs:
            cover = attrs.get("image") or ""
            attrs["images"] = [cover] if cover else []
        elif "images" in attrs and attrs["images"] and "image" not in attrs:
            attrs["image"] = attrs["images"][0]
        elif "images" in attrs and "image" in attrs:
            cover = attrs.get("image") or ""
            gallery = list(attrs["images"])
            if cover:
                gallery = [cover] + [u for u in gallery if u != cover]
                if len(gallery) > MAX_GALLERY_IMAGES:
                    gallery = gallery[:MAX_GALLERY_IMAGES]
                attrs["images"] = gallery
        return attrs

    def _apply_location_privacy(self, validated_data, *, updating=False, instance=None):
        approximate = validated_data.get(
            "is_approximate_location",
            getattr(instance, "is_approximate_location", True) if instance else True,
        )
        radius = validated_data.get(
            "privacy_radius_meters",
            getattr(instance, "privacy_radius_meters", DEFAULT_PRIVACY_RADIUS)
            if instance
            else DEFAULT_PRIVACY_RADIUS,
        ) or DEFAULT_PRIVACY_RADIUS
        validated_data["privacy_radius_meters"] = int(radius)
        validated_data["is_approximate_location"] = bool(approximate)

        if "latitude" not in validated_data and "longitude" not in validated_data:
            return validated_data

        lat = validated_data.get("latitude")
        lng = validated_data.get("longitude")
        if lat is None or lng is None:
            validated_data["latitude"] = None
            validated_data["longitude"] = None
            return validated_data

        lat_f, lng_f = float(lat), float(lng)
        coords_changed = True
        if updating and instance is not None:
            prev_lat = getattr(instance, "latitude", None)
            prev_lng = getattr(instance, "longitude", None)
            if prev_lat is not None and prev_lng is not None:
                coords_changed = abs(float(prev_lat) - lat_f) > 1e-6 or abs(
                    float(prev_lng) - lng_f
                ) > 1e-6
        # Solo desplazar al crear o si el usuario movió el punto; evita saltos en cada save.
        if approximate and coords_changed:
            lat_f, lng_f = _offset_coordinates(lat_f, lng_f, int(radius))
        validated_data["latitude"] = _as_decimal_coord(lat_f)
        validated_data["longitude"] = _as_decimal_coord(lng_f)
        return validated_data

    def _apply_gallery(self, validated_data):
        """Sincroniza images + image_url (portada = índice 0)."""
        images = validated_data.pop("images", None)
        validated_data.pop("image", None)
        if images is None:
            return validated_data
        gallery = _normalize_gallery(images)
        validated_data["images"] = gallery
        validated_data["image_url"] = gallery[0] if gallery else ""
        return validated_data

    def create(self, validated_data):
        validated_data = self._apply_gallery(validated_data)
        if "images" not in validated_data:
            validated_data["images"] = []
            validated_data["image_url"] = ""
        validated_data = self._apply_location_privacy(validated_data)
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data = self._apply_gallery(validated_data)
        validated_data = self._apply_location_privacy(
            validated_data, updating=True, instance=instance
        )
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        gallery = instance.gallery_urls
        data["images"] = gallery
        data["image"] = gallery[0] if gallery else None
        return data
