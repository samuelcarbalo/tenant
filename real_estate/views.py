import uuid
from django.utils import timezone
from django.db import transaction
from django.db.models import F, Q
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import viewsets, status, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.exceptions import ValidationError

from .models import RealEstateOffer
from .serializers import (
    RealEstateOfferListSerializer,
    RealEstateOfferDetailSerializer,
    RealEstateOfferCreateUpdateSerializer,
)
from core.permissions import resolve_request_organization, user_can_manage_content, user_is_platform_elevated
from .permissions import IsManagerOfOrganization


class RealEstateOfferViewSet(viewsets.ModelViewSet):
    """
    ViewSet para ofertas de bienes raíces.
    """

    queryset = RealEstateOffer.objects.all()
    lookup_field = "pk"
    filter_backends = [
        DjangoFilterBackend,
        filters.SearchFilter,
        filters.OrderingFilter,
    ]
    filterset_fields = [
        "category",
        "property_type",
        "location",
        "is_active",
    ]
    search_fields = ["title", "description", "location", "contact_name"]
    ordering_fields = ["price", "posted_at", "views_count"]

    def get_serializer_class(self):
        if self.action == "list":
            return RealEstateOfferListSerializer
        elif self.action in ["create", "update", "partial_update"]:
            return RealEstateOfferCreateUpdateSerializer
        return RealEstateOfferDetailSerializer

    def get_permissions(self):
        if self.action in ["list", "retrieve"]:
            return [AllowAny()]
        if self.action in ["create", "update", "partial_update", "destroy", "renew"]:
            return [IsAuthenticated(), IsManagerOfOrganization()]
        if self.action == "my_offers":
            return [IsAuthenticated()]
        return super().get_permissions()

    def _apply_organization_filter(self, queryset):
        """
        `organization` acepta slug o UUID.
        No pasa por DjangoFilter: el FK espera solo el id y un slug devolvía 400.
        """
        org_param = (self.request.query_params.get("organization") or "").strip()
        if not org_param:
            return queryset
        org_filter = Q(organization__slug=org_param)
        try:
            uuid.UUID(org_param)
        except ValueError:
            pass
        else:
            org_filter |= Q(organization_id=org_param)
        return queryset.filter(org_filter)

    def _public_visibility(self, *, include_expired=False):
        """Catálogo público: activas, aprobadas y vigentes (salvo show_expired)."""
        filters = {
            "is_active": True,
            "moderation_status": "approved",
        }
        if not include_expired:
            filters["expires_at__gt"] = timezone.now()
        return filters

    def get_queryset(self):
        """
        Filtrar ofertas por organización, estado y vigencia.

        El catálogo público nunca incluye rechazadas, pendientes ni inactivas.
        El autor y un admin de plataforma sí pueden ver, editar, borrar y
        renovar las suyas aunque estén expiradas u ocultas por moderación.
        """
        user = self.request.user
        authenticated = bool(getattr(user, "is_authenticated", False))
        queryset = RealEstateOffer.objects.select_related("organization", "posted_by")
        queryset = self._apply_organization_filter(queryset)

        if self.action in ("update", "partial_update", "destroy", "renew"):
            if not authenticated:
                return queryset.none()
            if user_is_platform_elevated(user):
                return queryset
            return queryset.filter(posted_by=user)

        include_expired = (
            self.request.query_params.get("show_expired", "false").lower() == "true"
        )
        my_offers = self.request.query_params.get("my_offers", "false").lower() == "true"
        can_see_own = authenticated and (
            getattr(user, "role", None) in ("manager", "admin")
            or user_is_platform_elevated(user)
        )

        if self.action == "retrieve" and authenticated:
            public_qs = queryset.filter(
                **self._public_visibility(include_expired=include_expired)
            )
            if user_is_platform_elevated(user):
                return queryset
            return (public_qs | queryset.filter(posted_by=user)).distinct()

        if my_offers and can_see_own:
            return queryset.filter(posted_by=user)

        return queryset.filter(**self._public_visibility(include_expired=include_expired))

    def perform_create(self, serializer):
        """
        Lógica atómica para crear ofertas descontando 5 créditos.
        """
        user = self.request.user
        from authentication.models import User

        org = resolve_request_organization(self.request)
        if not org:
            raise ValidationError(
                {"detail": "No se pudo resolver la organización (cabecera X-Tenant)."}
            )

        with transaction.atomic():
            # Bloquear la fila del usuario para evitar condiciones de carrera (Race Condition)
            fresh_user = User.objects.select_for_update().get(id=user.id)
            from authentication.credits import charge_credits

            user.credits = charge_credits(
                fresh_user,
                5,
                f"Créditos insuficientes. Cuesta 5 créditos publicar y tienes {fresh_user.credits}.",
            )

            # Guardar el registro de bienes raíces
            serializer.save(
                organization=org,
                posted_by=user,
            )

    def retrieve(self, request, *args, **kwargs):
        """
        Incremento atómico de vistas al ver los detalles.
        """
        instance = self.get_object()
        RealEstateOffer.objects.filter(pk=instance.pk).update(
            views_count=F("views_count") + 1
        )
        return super().retrieve(request, *args, **kwargs)

    @action(detail=False, methods=["get"], permission_classes=[IsAuthenticated])
    def my_offers(self, request):
        """Listar propiedades publicadas por el manager autenticado."""
        if not user_can_manage_content(request.user):
            return Response(
                {"error": "Solo managers o administradores pueden ver sus publicaciones."},
                status=status.HTTP_403_FORBIDDEN,
            )
        queryset = (
            RealEstateOffer.objects.filter(posted_by=request.user)
            .select_related("organization", "posted_by")
            .order_by("-posted_at")
        )
        page = self.paginate_queryset(queryset)
        serializer = self.get_serializer(page or queryset, many=True)
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)

    @action(detail=True, methods=["post"], permission_classes=[IsAuthenticated, IsManagerOfOrganization])
    def renew(self, request, pk=None):
        """
        Renovar la publicación de bienes raíces por 30 días más.
        """
        offer = self.get_object()
        user = request.user
        if not user_can_manage_content(user):
            return Response(
                {"error": "No tienes permiso para renovar esta oferta."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not user_is_platform_elevated(user) and user.organization != offer.organization:
            return Response(
                {"error": "No tienes permiso para renovar esta oferta."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Solo renovar si ya expiró o le quedan 5 días o menos.
        if not offer.is_expired and offer.days_remaining > 5:
            return Response(
                {"error": "La oferta aún está vigente por más de 5 días."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        offer.renew(days=30)
        return Response(
            {
                "success": True,
                "message": "Publicación renovada por 30 días.",
                "new_expiration": offer.expires_at,
            }
        )
