from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.utils import timezone
from rest_framework import viewsets, status, filters
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core.permissions import IsOrganizationMember
from authentication.models import User

from .models import Conversation, ConversationParticipant, ConversationType, Message
from .permissions import IsConversationParticipant, IsMessageSender
from .serializers import (
    ConversationListSerializer,
    ConversationDetailSerializer,
    ConversationCreateSerializer,
    MessageSerializer,
    MessageCreateSerializer,
    MessageUpdateSerializer,
)
from core.permissions import user_is_module_super_admin

from .services import (
    SupportUnavailable,
    create_real_estate_conversation,
    get_or_create_conversation,
    get_user_unread_total,
    mark_conversation_as_read,
    open_support_conversation,
    real_estate_contact_body,
    send_message,
    user_can_access_conversation,
)


class ConversationViewSet(viewsets.ModelViewSet):
    """
    API de conversaciones.

    GET    /messaging/conversations/           — listar conversaciones del usuario
    POST   /messaging/conversations/           — crear conversación
    GET    /messaging/conversations/{id}/      — detalle
    GET    /messaging/conversations/{id}/messages/ — mensajes paginados
    POST   /messaging/conversations/{id}/send/   — enviar mensaje
    POST   /messaging/conversations/{id}/mark_read/ — marcar como leído
    GET    /messaging/conversations/unread_count/ — total no leídos
    POST   /messaging/conversations/start_real_estate/ — iniciar chat inmobiliario
    """

    permission_classes = [IsAuthenticated, IsOrganizationMember]
    lookup_field = "pk"
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        user = self.request.user
        participant_conv_ids = ConversationParticipant.objects.filter(
            user=user,
        ).values_list("conversation_id", flat=True)

        visibility = Q(id__in=participant_conv_ids)
        if user_is_module_super_admin(user):
            visibility |= Q(conversation_type=ConversationType.SUPPORT)
        return (
            Conversation.objects.filter(visibility, is_active=True)
            .select_related("content_type", "organization", "initiated_by")
            .prefetch_related("participants__user")
        )

    def get_object(self):
        conversation = super().get_object()
        if (
            conversation.conversation_type == ConversationType.SUPPORT
            and user_is_module_super_admin(self.request.user)
        ):
            ConversationParticipant.objects.get_or_create(
                conversation=conversation,
                user=self.request.user,
            )
        return conversation

    def get_serializer_class(self):
        if self.action == "retrieve":
            return ConversationDetailSerializer
        if self.action == "create":
            return ConversationCreateSerializer
        return ConversationListSerializer

    def get_permissions(self):
        if self.action in ["retrieve", "messages", "send", "mark_read"]:
            return [IsAuthenticated(), IsOrganizationMember(), IsConversationParticipant()]
        return [IsAuthenticated(), IsOrganizationMember()]

    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        conv_type = request.query_params.get("type")
        if conv_type:
            queryset = queryset.filter(conversation_type=conv_type)

        page = self.paginate_queryset(queryset)
        serializer = self.get_serializer(page or queryset, many=True)
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)

    def create(self, request, *args, **kwargs):
        serializer = ConversationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        participant_ids = set(data["participant_ids"])
        participant_ids.add(request.user.id)
        participants = list(
            User.objects.filter(
                id__in=participant_ids,
                organization=request.user.organization,
            )
        )
        if len(participants) < 2:
            return Response(
                {"error": "Se requieren al menos 2 participantes válidos."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        content_object = None
        if data.get("content_type_model") and data.get("object_id"):
            ct = ContentType.objects.get(model=data["content_type_model"].lower())
            model_class = ct.model_class()
            content_object = model_class.objects.get(pk=data["object_id"])

        conversation, created = get_or_create_conversation(
            organization=request.user.organization,
            participants=participants,
            content_object=content_object,
            conversation_type=data.get("conversation_type", "general"),
            subject=data.get("subject", ""),
            initiated_by=request.user,
        )

        initial_message = data.get("initial_message", "").strip()
        if initial_message and created:
            send_message(
                conversation=conversation,
                sender=request.user,
                body=initial_message,
            )

        out = ConversationDetailSerializer(conversation, context={"request": request})
        return Response(
            out.data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @action(detail=True, methods=["get"])
    def messages(self, request, pk=None):
        """Obtener mensajes de una conversación (paginados, más recientes primero)."""
        conversation = self.get_object()
        mark_conversation_as_read(conversation, request.user)
        queryset = conversation.messages.filter(is_deleted=False).select_related("sender")

        before = request.query_params.get("before")
        if before:
            queryset = queryset.filter(created_at__lt=before)

        after_id = (request.query_params.get("after_id") or "").strip()
        after = (request.query_params.get("after") or "").strip()
        if after_id or after:
            if after_id:
                anchor_time = (
                    queryset.filter(pk=after_id).values_list("created_at", flat=True).first()
                )
                queryset = (
                    queryset.filter(created_at__gt=anchor_time) if anchor_time else queryset.none()
                )
            else:
                queryset = queryset.filter(created_at__gt=after)
            messages = list(queryset.order_by("created_at")[:100])
            serializer = MessageSerializer(messages, many=True, context={"request": request})
            return Response(
                {
                    "links": {"next": None, "previous": None},
                    "count": len(messages),
                    "total_pages": 1,
                    "current_page": 1,
                    "results": serializer.data,
                }
            )

        # Página más reciente, devuelta en orden cronológico (antiguo → reciente).
        page = self.paginate_queryset(queryset.order_by("-created_at"))
        if page is not None:
            messages = list(reversed(list(page)))
            serializer = MessageSerializer(messages, many=True, context={"request": request})
            return self.get_paginated_response(serializer.data)

        messages = list(queryset.order_by("created_at")[:20])
        serializer = MessageSerializer(messages, many=True, context={"request": request})
        return Response(serializer.data)

    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        """Enviar un mensaje a la conversación."""
        conversation = self.get_object()
        serializer = MessageCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            message = send_message(
                conversation=conversation,
                sender=request.user,
                body=serializer.validated_data["body"],
            )
        except (PermissionError, ValueError) as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        out = MessageSerializer(message, context={"request": request})
        return Response(out.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def mark_read(self, request, pk=None):
        """Marcar conversación como leída."""
        conversation = self.get_object()
        mark_conversation_as_read(conversation, request.user)
        return Response({"success": True, "read_at": timezone.now().isoformat()})

    @action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request):
        """Contador total de mensajes no leídos."""
        total = get_user_unread_total(request.user)
        return Response({"unread_count": total})

    @action(detail=False, methods=["post"], url_path="start-real-estate")
    def start_real_estate(self, request):
        """Iniciar conversación sobre una propiedad inmobiliaria."""
        from real_estate.models import RealEstateOffer

        offer_id = request.data.get("offer_id")
        initial_message = str(request.data.get("initial_message") or "")

        if not offer_id:
            return Response({"error": "offer_id es requerido."}, status=status.HTTP_400_BAD_REQUEST)

        # El catálogo es público: cualquier usuario autenticado puede escribir
        # al anunciante de una publicación visible, aunque su org no coincida.
        offer = (
            RealEstateOffer.objects.filter(
                pk=offer_id,
                is_active=True,
                moderation_status="approved",
                expires_at__gt=timezone.now(),
            )
            .select_related("posted_by", "organization")
            .first()
        )
        if offer is None:
            return Response({"error": "Propiedad no encontrada."}, status=status.HTTP_404_NOT_FOUND)

        if offer.posted_by_id == request.user.id:
            return Response(
                {"error": "No puedes contactarte contigo mismo."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        conversation, created = create_real_estate_conversation(
            offer=offer,
            interested_user=request.user,
        )

        try:
            send_message(
                conversation=conversation,
                sender=request.user,
                body=real_estate_contact_body(initial_message, offer),
            )
        except (PermissionError, ValueError) as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        out = ConversationDetailSerializer(conversation, context={"request": request})
        return Response(
            out.data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @action(detail=False, methods=["get"], url_path="by-application/(?P<application_id>[0-9a-f-]+)")
    def by_application(self, request, application_id=None):
        """Obtener conversación vinculada a una postulación laboral."""
        from jobs.models import JobApplication

        try:
            application = JobApplication.objects.select_related("offer").get(pk=application_id)
        except JobApplication.DoesNotExist:
            return Response({"error": "Postulación no encontrada."}, status=status.HTTP_404_NOT_FOUND)

        is_applicant = application.applicant_id == request.user.id
        is_recruiter = (
            request.user.role == "manager"
            and application.offer.posted_by_id == request.user.id
        )
        if not is_applicant and not is_recruiter and not request.user.is_superuser:
            return Response({"error": "Sin permiso."}, status=status.HTTP_403_FORBIDDEN)

        ct = ContentType.objects.get_for_model(application)
        conversation = Conversation.objects.filter(
            content_type=ct,
            object_id=application.id,
        ).first()

        if not conversation:
            return Response({"error": "Conversación no encontrada."}, status=status.HTTP_404_NOT_FOUND)

        out = ConversationDetailSerializer(conversation, context={"request": request})
        return Response(out.data)


class MessageViewSet(viewsets.GenericViewSet):
    """Operaciones sobre mensajes individuales (editar/eliminar)."""

    permission_classes = [IsAuthenticated, IsOrganizationMember]
    queryset = Message.objects.filter(is_deleted=False).select_related("sender", "conversation")
    serializer_class = MessageSerializer
    lookup_field = "pk"

    def get_permissions(self):
        if self.action in ["update", "partial_update", "destroy"]:
            return [IsAuthenticated(), IsOrganizationMember(), IsMessageSender()]
        return super().get_permissions()

    def partial_update(self, request, pk=None):
        message = self.get_object()
        if not user_can_access_conversation(request.user, message.conversation):
            return Response({"error": "Sin permiso."}, status=status.HTTP_403_FORBIDDEN)

        serializer = MessageUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        from .services import sanitize_message_body

        try:
            message.body = sanitize_message_body(serializer.validated_data["body"])
            message.is_edited = True
            message.edited_at = timezone.now()
            message.save(update_fields=["body", "is_edited", "edited_at", "updated_at"])
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        out = MessageSerializer(message, context={"request": request})
        return Response(out.data)

    def destroy(self, request, pk=None):
        message = self.get_object()
        if not user_can_access_conversation(request.user, message.conversation):
            return Response({"error": "Sin permiso."}, status=status.HTTP_403_FORBIDDEN)

        message.is_deleted = True
        message.save(update_fields=["is_deleted", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def open_support(request):
    """Abre o reutiliza el chat de soporte del usuario autenticado."""
    try:
        conversation, created = open_support_conversation(request.user, request)
    except SupportUnavailable as exc:
        return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    out = ConversationDetailSerializer(conversation, context={"request": request})
    return Response(out.data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)
