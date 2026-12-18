"""
Lógica de negocio para conversaciones reutilizables entre módulos.
"""
import bleach
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone

from .models import (
    Conversation,
    ConversationParticipant,
    ConversationType,
    Message,
    MessageReadStatus,
)

ALLOWED_TAGS = []
ALLOWED_ATTRIBUTES = {}


def sanitize_message_body(body: str) -> str:
    """Sanitiza el contenido del mensaje contra XSS."""
    cleaned = bleach.clean(body.strip(), tags=ALLOWED_TAGS, attributes=ALLOWED_ATTRIBUTES)
    return cleaned[:5000]


def get_or_create_conversation(
    *,
    organization,
    participants,
    content_object=None,
    conversation_type=ConversationType.GENERAL,
    subject="",
    initiated_by=None,
):
    """
    Obtiene o crea una conversación para un objeto de contexto y participantes.

    Args:
        organization: Organization instance
        participants: iterable de User (mínimo 2)
        content_object: instancia del modelo vinculado (JobOffer, RealEstateOffer, etc.)
        conversation_type: ConversationType value
        subject: título de la conversación
    """
    if len(participants) < 2:
        raise ValueError("Se requieren al menos 2 participantes.")

    content_type = None
    object_id = None
    if content_object is not None:
        content_type = ContentType.objects.get_for_model(content_object)
        object_id = content_object.pk

        lookup = {
            "organization": organization,
            "content_type": content_type,
            "object_id": object_id,
        }
        if initiated_by:
            lookup["initiated_by"] = initiated_by

        existing = Conversation.objects.filter(**lookup).first()
        if existing:
            _ensure_participants(existing, participants)
            return existing, False

    with transaction.atomic():
        conversation = Conversation.objects.create(
            organization=organization,
            subject=subject,
            conversation_type=conversation_type,
            content_type=content_type,
            object_id=object_id,
            initiated_by=initiated_by,
        )
        _ensure_participants(conversation, participants)
        return conversation, True


def _ensure_participants(conversation, participants):
    for user in participants:
        ConversationParticipant.objects.get_or_create(
            conversation=conversation,
            user=user,
        )


def create_job_application_conversation(application):
    """
    Crea conversación automática al postularse a una oferta laboral.
    Participantes: postulante + reclutador que publicó la oferta.
    """
    offer = application.offer
    participants = [application.applicant, offer.posted_by]
    subject = f"Postulación: {offer.title}"

    conversation, created = get_or_create_conversation(
        organization=offer.organization,
        participants=participants,
        content_object=application,
        conversation_type=ConversationType.JOB,
        subject=subject,
        initiated_by=application.applicant,
    )

    if created and application.cover_letter:
        send_message(
            conversation=conversation,
            sender=application.applicant,
            body=application.cover_letter,
        )

    return conversation


DEFAULT_REAL_ESTATE_CONTACT_MESSAGE = (
    "Hola, estoy interesado en esta propiedad. ¿Podríamos agendar una visita?"
)


def real_estate_contact_body(raw: str, offer) -> str:
    """Texto que se persiste: el del usuario, o el predeterminado si llegó vacío."""
    text = (raw or "").strip() or DEFAULT_REAL_ESTATE_CONTACT_MESSAGE
    title = (getattr(offer, "title", "") or "").strip()
    if title and title not in text:
        text = f"{text}\n\nPropiedad: {title}"
    return text


def create_real_estate_conversation(*, offer, interested_user):
    """
    Crea conversación entre interesado y propietario/agente de una propiedad.
    """
    participants = [interested_user, offer.posted_by]
    subject = f"Consulta: {offer.title}"

    conversation, created = get_or_create_conversation(
        organization=offer.organization,
        participants=participants,
        content_object=offer,
        conversation_type=ConversationType.REAL_ESTATE,
        subject=subject,
        initiated_by=interested_user,
    )
    return conversation, created


def send_message(*, conversation, sender, body, system_generated=False):
    """Envía un mensaje y actualiza metadatos de la conversación."""
    if not system_generated:
        body = sanitize_message_body(body)
        if not body:
            raise ValueError("El mensaje no puede estar vacío.")

    is_participant = ConversationParticipant.objects.filter(
        conversation=conversation,
        user=sender,
    ).exists()
    if (
        not is_participant
        and conversation.conversation_type == ConversationType.SUPPORT
        and _is_support_agent(sender)
    ):
        ConversationParticipant.objects.get_or_create(conversation=conversation, user=sender)
        is_participant = True
    if not is_participant and not system_generated:
        raise PermissionError("No eres participante de esta conversación.")

    with transaction.atomic():
        message = Message.objects.create(
            conversation=conversation,
            sender=sender,
            body=body,
        )
        preview = body[:255] if len(body) <= 255 else body[:252] + "..."
        conversation.last_message_at = timezone.now()
        conversation.last_message_preview = preview
        conversation.save(update_fields=["last_message_at", "last_message_preview", "updated_at"])

    if conversation.conversation_type == ConversationType.SUPPORT:
        _ensure_participants(conversation, support_agents())
    if not system_generated:
        _notify_chat_participants(conversation, sender, message, preview)

    return message


_VIEWER_TTL = 15


def _viewer_cache_key(user_id):
    return f"chat-viewer-user:{user_id}"


def touch_conversation_viewer(conversation_id, user_id):
    """Recuerda que este usuario tiene la conversación abierta ahora mismo."""
    from django.core.cache import cache

    cache.set(_viewer_cache_key(user_id), str(conversation_id), _VIEWER_TTL)


def clear_conversation_viewer(conversation_id, user_id):
    from django.core.cache import cache

    key = _viewer_cache_key(user_id)
    if cache.get(key) == str(conversation_id):
        cache.delete(key)


def is_conversation_viewer(conversation_id, user_id):
    from django.core.cache import cache

    return cache.get(_viewer_cache_key(user_id)) == str(conversation_id)


def _notify_chat_participants(conversation, sender, message, preview):
    from notifications.services import notify_chat_message

    participants = conversation.participants.select_related("user").exclude(user=sender)
    support = conversation.conversation_type == ConversationType.SUPPORT
    requester_note = support and sender.id == conversation.initiated_by_id
    for p in participants:
        notify_chat_message(
            recipient=p.user,
            sender=sender,
            conversation_id=conversation.id,
            preview=preview,
            already_read=is_conversation_viewer(conversation.id, p.user_id),
            support_request=requester_note,
            support_reply=support and not requester_note,
        )


def mark_conversation_as_read(conversation, user):
    """Marca el hilo y las notificaciones de esa conversación como leídos."""
    from notifications.services import mark_chat_notifications_read

    now = timezone.now()
    participant = ConversationParticipant.objects.filter(
        conversation=conversation,
        user=user,
    ).first()
    if not participant:
        return

    previous_read = participant.last_read_at
    participant.last_read_at = now
    participant.save(update_fields=["last_read_at", "updated_at"])
    touch_conversation_viewer(conversation.id, user.id)

    unread_messages = conversation.messages.filter(
        is_deleted=False,
        created_at__lte=now,
    ).exclude(sender=user)
    if previous_read:
        unread_messages = unread_messages.filter(created_at__gt=previous_read)

    MessageReadStatus.objects.bulk_create(
        [
            MessageReadStatus(message=msg, user=user, read_at=now)
            for msg in unread_messages
        ],
        ignore_conflicts=True,
    )
    mark_chat_notifications_read(user=user, conversation_id=conversation.id)


class SupportUnavailable(Exception):
    """No se puede abrir el chat de soporte (sin agentes o sin organización)."""


def _is_support_agent(user) -> bool:
    from core.permissions import user_is_module_super_admin

    if not user or not getattr(user, "is_active", True):
        return False
    return user_is_module_super_admin(user)


def support_agents():
    """Superusuarios y Super Admin Nivel 1 o 2. Son quienes atienden soporte."""
    from django.db.models import Q

    from authentication.models import User
    from core.permissions import PLATFORM_SUPER_ADMIN_ROLES

    return list(
        User.objects.filter(is_active=True).filter(
            Q(is_superuser=True)
            | Q(admin_level__in=[User.ADMIN_LEVEL_ROOT, User.ADMIN_LEVEL_DELEGATE])
            | Q(role__in=PLATFORM_SUPER_ADMIN_ROLES)
        )
    )


def open_support_conversation(user, request):
    """
    Reutiliza el hilo de soporte abierto de este usuario, o crea uno nuevo.
    Los participantes son el usuario y los superusuarios / Super Admin Nivel 1 y 2.
    """
    from django.db import IntegrityError, transaction

    from core.permissions import resolve_request_organization
    from organizations.models import Organization

    agents = [agent for agent in support_agents() if agent.pk != user.pk]
    if not agents:
        raise SupportUnavailable("No hay un superusuario disponible para atender soporte.")

    organization = getattr(user, "organization", None) or resolve_request_organization(request)
    if organization is None:
        organization = Organization.objects.filter(is_active=True).order_by("created_at").first()
    if organization is None:
        raise SupportUnavailable("No hay una organización para abrir el chat de soporte.")

    existing = (
        Conversation.objects.filter(
            conversation_type=ConversationType.SUPPORT,
            initiated_by=user,
            is_active=True,
        )
        .order_by("-last_message_at", "-created_at")
        .first()
    )
    participants = [user, *agents]
    if existing:
        _ensure_participants(existing, participants)
        if existing.subject != "Soporte Chéver":
            existing.subject = "Soporte Chéver"
            existing.save(update_fields=["subject", "updated_at"])
        return existing, False

    try:
        with transaction.atomic():
            conversation = Conversation.objects.create(
                organization=organization,
                subject="Soporte Chéver",
                conversation_type=ConversationType.SUPPORT,
                initiated_by=user,
            )
            _ensure_participants(conversation, participants)
            return conversation, True
    except IntegrityError:
        existing = Conversation.objects.get(
            conversation_type=ConversationType.SUPPORT,
            initiated_by=user,
            is_active=True,
        )
        _ensure_participants(existing, participants)
        return existing, False


def get_user_unread_total(user):
    """Total de mensajes no leídos del usuario en todas sus conversaciones."""
    total = 0
    participations = ConversationParticipant.objects.filter(
        user=user,
        conversation__is_active=True,
    ).select_related("conversation")
    for p in participations:
        total += p.unread_count
    return total


def user_can_access_conversation(user, conversation):
    """Verifica si el usuario es participante de la conversación."""
    if user.is_superuser:
        return True
    if (
        conversation.conversation_type == ConversationType.SUPPORT
        and _is_support_agent(user)
    ):
        return True
    return ConversationParticipant.objects.filter(
        conversation=conversation,
        user=user,
    ).exists()
