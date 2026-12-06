"""Adaptador Reserva → contexto 'schedule-like' para reutilizar la lógica de
conversiones de funnels (que opera sobre el modelo Schedule).

conquer-calendar no tiene Schedule: la `Reserva` es el equivalente. El tracking
y la PII enriquecida vienen del `Lead` enlazado (resuelto por journey_id/email)
y de la `Prellamada` asociada a la reserva.
"""
from types import SimpleNamespace
from django.utils.text import slugify
from calendario.event_types.models import EventType

from calendario.leads.services.utils import (
    SCHOOL_SLUG_TO_CODE, FUNNEL_REGION_MAP, get_region_from_lead,
)


def find_lead_for_reserva(reserva, prellamada=None, school_code=None):
    """Encuentra el Lead más reciente por journey_id (de la prellamada) o por email."""
    from calendario.leads.models import Lead
    leads = Lead.objects.all()
    if school_code:
        aliases = [slug for slug, code in SCHOOL_SLUG_TO_CODE.items() if code == school_code]
        leads = leads.filter(school__in=aliases)

    journey_id = ''
    if prellamada and isinstance(prellamada.tracking, dict):
        journey_id = prellamada.tracking.get('journey_id') or ''

    if journey_id:
        lead = leads.filter(journey_id=journey_id).order_by('-created').first()
        if lead:
            return lead

    email = reserva.email_invitado
    if email:
        return leads.filter(email=email).order_by('-created').first()

    return None


def _school_code_from_escuela(escuela):
    if not escuela:
        return None
    return SCHOOL_SLUG_TO_CODE.get(str(escuela).lower().strip())


def _escuela_del_evento(event_type):
    academia = {
        EventType.AcademiaLms.BLOCKS: 'conquer-blocks',
        EventType.AcademiaLms.LANGUAGES: 'conquer-languages',
        EventType.AcademiaLms.FINANCE: 'conquer-finance',
    }.get(event_type.academia_lms_id)
    if academia:
        return academia
    # Los eventos comerciales históricos no tienen academia LMS. Su enlace
    # público incluye la marca completa, p.ej. /e/conquer-blocks-latam/.
    for texto in (event_type.slug_equipo, event_type.nombre):
        slug = f'-{slugify(texto or "")}-'
        marcas = {code: marca for marca, code in SCHOOL_SLUG_TO_CODE.items()
                  if f'-{marca}-' in slug}
        if len(marcas) == 1:
            return next(iter(marcas.values()))
    return ''


def build_schedule_ctx(reserva, *, para_meta=False):
    """Construye un SimpleNamespace con los atributos que esperan los servicios
    de conversión (portados de funnels/apps/schedules/services)."""
    prellamada = getattr(reserva, 'prellamada', None)
    funnel = prellamada.funnel if prellamada else None
    escuela = funnel.escuela if funnel else ''
    if para_meta and not escuela and reserva.event_type_id:
        escuela = _escuela_del_evento(reserva.event_type)
    filtro = _school_code_from_escuela(escuela) if para_meta else None
    lead = find_lead_for_reserva(reserva, prellamada, filtro)
    escuela = escuela or (lead.school if lead else '')
    region_code = (funnel.region if funnel else '') or ''

    school_code = _school_code_from_escuela(escuela)
    if not school_code and lead:
        school_code = _school_code_from_escuela(lead.school)

    # Región: del lead si existe; si no, del campo region de la prellamada/funnel.
    if lead:
        region = get_region_from_lead(lead)
    else:
        region = FUNNEL_REGION_MAP.get(region_code.lower(), 'LATAM')

    tracking = prellamada.tracking if (prellamada and isinstance(prellamada.tracking, dict)) else {}

    host_email = getattr(getattr(reserva, 'host', None), 'email', '') or ''
    closer = host_email.split('@')[0] if host_email else ''

    s = SimpleNamespace()
    s.pk = reserva.pk
    s.lead = lead
    s.school_code = school_code
    # Slug largo de la escuela ('conquer-ai', 'conquer-blocks'...): el código de
    # dos letras no distingue Conquer AI de Blocks y el nombre que se anuncia sí.
    s.escuela = (escuela or '')
    s.region = region

    s.lead_email = reserva.email_invitado or ''
    s.lead_name = reserva.nombre_invitado or ''
    s.lead_phone_number = reserva.telefono_invitado or ''
    s.lead_country = (lead.lead_country or lead.country_name) if lead else ''

    s.call_register = reserva.fecha_creacion
    s.call_datetime = reserva.inicio_utc
    s.created = reserva.fecha_creacion

    # Preferimos el snapshot guardado en la propia reserva; fallback al Lead y al
    # tracking de la Prellamada (reservas viejas creadas antes del snapshot).
    s.event_id = reserva.event_id or (lead.event_id if lead else None) or tracking.get('event_id') or ''
    s.journey_id = reserva.journey_id or (lead.journey_id if lead else None) or tracking.get('journey_id') or ''
    s.page_url = (lead.page_url if lead else '') or ''

    # pre_email del setter que generó el link directo de preagendamiento
    # (snapshot en la propia reserva; ver RESERVA_TRACKING_FIELDS). Se manda al
    # CRM como campo separado (setter_pre_email en push_schedule), no como
    # parte de utm_term — esa era una limitación de Calendly que aquí no aplica.
    s.setter = reserva.setter or ''
    s.closer = closer
    s.closer_from_make = closer
    s.meet_join_url = reserva.google_meet_url or ''
    s.google_calendar_event_id = reserva.google_event_id or ''
    s.timezone_string = reserva.timezone_invitado or ''
    s.confirmation = None  # Reserva no tiene estados de confirmación de setter

    s.form = (funnel.key if funnel else '') or ''
    s.specialisation = ''
    s.lead_scoring_score = prellamada.score if prellamada else None
    # None (no ''): así el payload lo omite y el CRM lo copia del PreSchedule
    # al vincular (sync_schedule_with_preschedule), igual que las q1..q6.
    s.lead_scoring_text = None
    s.event = reserva.event_type.nombre if reserva.event_type_id else ''

    # Respuestas q1..q6: no hay mapeo fijo en conquer-calendar (CRM está disabled).
    for i in range(1, 7):
        setattr(s, f'q{i}_answer', None)

    # UTMs: snapshot de la reserva si lo tiene; si no, del lead; si no, del
    # tracking de la prellamada (para reservas viejas o sin Lead emparejado).
    for f in ('utm_source', 'utm_campaign', 'utm_medium', 'utm_term', 'utm_content',
              'utm_idcampaign', 'utm_adsetid', 'utm_adid'):
        val = getattr(reserva, f, None) or (getattr(lead, f, None) if lead else None) or tracking.get(f)
        setattr(s, f, val)
    s.utm_vsl = None
    s.utm_nuturing = None
    s.utm_form_length = None
    s.utm_form_variant = (
        getattr(reserva, 'utm_form_variant', None)
        or (getattr(lead, 'utm_form_variant', None) if lead else None)
        or tracking.get('utm_form_variant')
    )

    return s
