"""Celery tasks de conversiones del lado 'schedule' (sobre Reserva).

Equivalente a funnels/apps/schedules/tasks.py, adaptado a conquer-calendar:
la Reserva es el evento agendado (no hay Calendly ni webhook), así que las
tareas se despachan directamente al crear la reserva. El tracking/PII viene del
Lead enlazado (resuelto en build_schedule_ctx).
"""
import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone
from calendario.funnels.consentimiento import CONVERSION_SIN_COOKIES
from calendario.funnels import gpc

logger = logging.getLogger(__name__)

RETRY_POLICY = dict(
    bind=True,
    max_retries=3,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=300,
    default_retry_delay=30,
    acks_late=True,
)


# ---------------------------------------------------------------------------
# Ad platform / CRM tasks para Reserva
# ---------------------------------------------------------------------------

@shared_task(**RETRY_POLICY)
def process_schedule_meta_capi(self, reserva_id):
    from .models import Reserva
    from .conversions.services import meta_capi

    reserva = Reserva.objects.get(pk=reserva_id)
    if (reserva.marketing_permitido is False
            and not reserva.tags.filter(name=CONVERSION_SIN_COOKIES).exists()):
        return
    if gpc.excluido(reserva.email_invitado):
        return
    meta_capi.push_schedule(reserva)
    reserva.tags.add('sch_meta_capi_done')
    logger.info('Reserva %s: sch_meta_capi_done', reserva_id)


@shared_task(**RETRY_POLICY)
def process_schedule_tiktok_events(self, reserva_id):
    from .models import Reserva
    from .conversions.services import tiktok_events

    reserva = Reserva.objects.get(pk=reserva_id)
    if (reserva.marketing_permitido is False
            and not reserva.tags.filter(name=CONVERSION_SIN_COOKIES).exists()):
        return
    if gpc.excluido(reserva.email_invitado):
        return
    tiktok_events.push_schedule(reserva)
    reserva.tags.add('sch_tiktok_events_done')
    logger.info('Reserva %s: sch_tiktok_events_done', reserva_id)


@shared_task(**RETRY_POLICY)
def process_schedule_google_ads(self, reserva_id):
    from .models import Reserva
    from .conversions.services import google_ads

    reserva = Reserva.objects.get(pk=reserva_id)
    if (reserva.marketing_permitido is False
            and not reserva.tags.filter(name=CONVERSION_SIN_COOKIES).exists()):
        return
    if gpc.excluido(reserva.email_invitado):
        return
    aceptada = google_ads.push_schedule(reserva)
    tag = 'sch_google_ads_done' if aceptada else 'sch_google_ads_failed'
    reserva.tags.add(tag)
    logger.info('Reserva %s: %s', reserva_id, tag)


@shared_task(**RETRY_POLICY)
def process_schedule_activecampaign(self, reserva_id):
    from .models import Reserva
    from .conversions.services import activecampaign

    reserva = Reserva.objects.get(pk=reserva_id)
    activecampaign.push_schedule(reserva)
    reserva.tags.add('sch_activecampaign_done')
    logger.info('Reserva %s: sch_activecampaign_done', reserva_id)


@shared_task(**RETRY_POLICY)
def process_schedule_respondio(self, reserva_id):
    from .models import Reserva
    from .conversions.services import respondio

    reserva = Reserva.objects.get(pk=reserva_id)
    respondio.push_schedule(reserva)
    reserva.tags.add('sch_respondio_done')
    logger.info('Reserva %s: sch_respondio_done', reserva_id)


@shared_task(**RETRY_POLICY)
def process_schedule_crm(self, reserva_id):
    """Envía la Reserva al CRM ingest (tabla Schedules). Doble gate:
    1. CRM_INGEST_ENABLED (interruptor global).
    2. EventType.crm_destino == 'schedule': solo las reservas cuyo tipo de evento
       tiene el destino del CRM en 'Schedule' (la llamada de venta). El resto
       (onboarding, no enviar) no va por acá.
    Mientras no aplique hace no-op (el sweep no reintenta: sch_crm_dispatched ya
    está puesto en el dispatch)."""
    if not settings.CRM_INGEST_ENABLED:
        logger.info('Reserva %s: CRM send SKIPPED (CRM_INGEST_ENABLED=False)', reserva_id)
        return

    from .models import Reserva
    from .conversions.services import crm

    reserva = Reserva.objects.select_related('event_type').get(pk=reserva_id)
    if not (reserva.event_type and reserva.event_type.crm_destino == 'schedule'):
        logger.info('Reserva %s: CRM send SKIPPED (crm_destino != schedule)', reserva_id)
        reserva.tags.add('sch_crm_skipped')
        return

    crm.push_schedule(reserva)
    reserva.tags.add('sch_crm_done')
    logger.info('Reserva %s: sch_crm_done', reserva_id)


@shared_task(**RETRY_POLICY)
def process_onboarding_session(self, reserva_id):
    """Envía la Reserva al CRM como OnboardingSession. Doble gate:
    1. CRM_INGEST_ENABLED (interruptor global).
    2. EventType.crm_destino == 'onboarding': solo las reservas cuyo tipo de evento
       tiene el destino del CRM en 'Onboarding'. El resto (schedule, no enviar) no
       va por acá."""
    if not settings.CRM_INGEST_ENABLED:
        logger.info('Reserva %s: ONB send SKIPPED (CRM_INGEST_ENABLED=False)', reserva_id)
        return

    from .models import Reserva
    from .conversions.services import onboarding

    reserva = Reserva.objects.select_related('event_type').get(pk=reserva_id)
    if not (reserva.event_type and reserva.event_type.crm_destino == 'onboarding'):
        logger.info('Reserva %s: ONB send SKIPPED (crm_destino != onboarding)', reserva_id)
        reserva.tags.add('sch_onboarding_skipped')
        return

    onboarding.push_onboarding_session(reserva)
    reserva.tags.add('sch_onboarding_done')
    logger.info('Reserva %s: sch_onboarding_done', reserva_id)


@shared_task(**RETRY_POLICY)
def process_academia_sesion(self, reserva_id):
    """Registra la reserva en la academia (LMS) como sesión 1 a 1.

    Independiente del CRM: el destino lo decide `EventType.registrar_en_academia`
    y no `crm_destino`. Son dos sistemas distintos y una misma reserva puede ir a
    los dos, a uno o a ninguno.
    """
    from .models import Reserva
    from .conversions.services import academia

    reserva = Reserva.objects.select_related('event_type', 'host').get(pk=reserva_id)
    if not (reserva.event_type and reserva.event_type.registrar_en_academia):
        logger.info('Reserva %s: academia OMITIDA (registrar_en_academia=False)', reserva_id)
        reserva.tags.add('sch_academia_skipped')
        return

    academia.push_sesion(reserva)
    reserva.tags.add('sch_academia_done')
    logger.info('Reserva %s: sch_academia_done', reserva_id)


@shared_task(**RETRY_POLICY)
def process_academia_cancelacion(self, reserva_id):
    """Le cuenta a la academia que la sesión se canceló (o se movió).

    Es la misma mutación que el alta con el estado ya en 'cancelada', así que del
    otro lado es un upsert sobre la fila que ya existe. Sin esto, el dashboard
    contaría como dadas clases que nunca ocurrieron, que es la forma más fácil de
    que nadie se fíe del número.

    No mira `sch_academia_done`: una reserva puede cancelarse antes de que su
    alta llegue a salir, y en ese caso lo que la academia tiene que recibir es
    directamente la sesión cancelada.
    """
    from .models import Reserva
    from .conversions.services import academia

    reserva = Reserva.objects.select_related('event_type', 'host').get(pk=reserva_id)
    if not (reserva.event_type and reserva.event_type.registrar_en_academia):
        logger.info('Reserva %s: cancelación en academia OMITIDA (registrar_en_academia=False)', reserva_id)
        return

    academia.push_sesion(reserva)
    reserva.tags.add('sch_academia_cancelada')
    logger.info('Reserva %s: sch_academia_cancelada', reserva_id)


@shared_task(**RETRY_POLICY)
def process_academia_borrado(self, payload):
    """Da por cancelada en la academia una reserva que ya no existe aquí.

    Recibe el payload en vez del id porque la fila se borró: cuando la tarea
    corre ya no hay nada que consultar. Es el único envío a la academia que no
    puede reconstruirse solo, así que si falla del todo se pierde —de ahí que el
    borrado desde el panel sea la vía menos recomendable para quitar una clase;
    cancelar deja rastro en las dos apps.
    """
    from .conversions.services import academia

    academia.enviar_payload(payload)
    logger.info('Reserva %s: borrado avisado a la academia', payload.get('reservationId'))


@shared_task(**RETRY_POLICY)
def process_schedule_supabase(self, reserva_id):
    """Respaldo de la Reserva en Supabase. Independiente del CRM: se ejecuta
    siempre, aunque el envío al CRM esté desactivado."""
    from .models import Reserva
    from .conversions.services import supabase

    reserva = Reserva.objects.get(pk=reserva_id)
    supabase.push_schedule(reserva)
    reserva.tags.add('sch_supabase_done')
    logger.info('Reserva %s: sch_supabase_done', reserva_id)


def dispatch_schedule_tasks(reserva_id):
    """Evalúa condiciones y encola las tareas de conversión para una reserva."""
    from .models import Reserva
    from .conversions.services.google_ads import ids_de_clic_schedule
    from .conversions.services.utils import build_schedule_ctx
    from calendario.leads.services.utils import is_from_tiktok, is_from_google

    reserva = Reserva.objects.select_related('event_type').prefetch_related('tags').get(pk=reserva_id)

    # Guard: evita doble despacho
    if 'sch_tasks_dispatched' in set(t.name for t in reserva.tags.all()):
        logger.info('Reserva %s: tasks already dispatched, skipping', reserva_id)
        return
    reserva.tags.add('sch_tasks_dispatched')
    sin_cookies = reserva.marketing_permitido is False
    et = reserva.event_type
    is_schedule = bool(et and et.crm_destino == 'schedule')
    excluir = is_schedule and gpc.excluido(reserva.email_invitado)
    if is_schedule and not excluir and sin_cookies and not reserva.es_reagendamiento:
        reserva.tags.add(CONVERSION_SIN_COOKIES)

    # Respaldo en Supabase: siempre, independiente del origen, del CRM y del destino.
    process_schedule_supabase.delay(reserva_id)

    # Academia: al margen del CRM, lo decide `EventType.registrar_en_academia`
    # (hoy, las clases 1 a 1 de los profesores). Se filtra ya aquí para no
    # encolar una tarea por cada una de las ~500 agendas diarias que no van a la
    # academia; la tarea vuelve a comprobarlo por su cuenta.
    if et and et.registrar_en_academia:
        process_academia_sesion.delay(reserva_id)
        reserva.tags.add('sch_academia_dispatched')

    # Conversiones a plataformas de ads (Meta/TikTok/Google) + ActiveCampaign +
    # Respond.io: SOLO para reservas que se notifican al CRM como Schedule (hoy, la
    # consultoría de ConquerLegal). Para el resto (onboarding o sin CRM) no se
    # disparan: esas reservas solo van a Supabase (+ su envío al CRM si aplica).
    if is_schedule:
        s = build_schedule_ctx(reserva)
        lead = s.lead

        # Plataformas de ads condicionadas por la fuente de tráfico. Sin Lead
        # emparejado, se usa el utm_source del tracking como fallback (igual que
        # funnels), para no perder conversiones de reservas sin Lead.
        if lead:
            tiktok_on = is_from_tiktok(lead)
            google_on = is_from_google(lead)
        else:
            src = (s.utm_source or '').lower()
            tiktok_on = 'tiktok' in src
            google_on = src == 'googleads'

        # Conquer Legal: Google Ads/TikTok van por el server container de sGTM
        # (empujarlos también por API los duplicaría). Meta sí va por API, con
        # el token de su negocio (META_ACCESS_TOKEN_LEGAL); ver dispatch_lead_tasks.
        if s.school_code == 'cg':
            tiktok_on = google_on = False
        if sin_cookies:
            google_on = bool(ids_de_clic_schedule(reserva, lead))

        # Meta va para TODAS las reservas Schedule, vengan de donde vengan, igual
        # que el Lead (ver dispatch_lead_tasks): el píxel dispara el Schedule de
        # todas, y el envío por servidor es su respaldo y su deduplicación por
        # event_id. TikTok y Google Ads siguen por fuente.
        if excluir:
            tiktok_on = google_on = False
        if not excluir and reserva.meta_directo is None:
            process_schedule_meta_capi.delay(reserva_id)
        if tiktok_on:
            process_schedule_tiktok_events.delay(reserva_id)
        if google_on:
            process_schedule_google_ads.delay(reserva_id)

        if s.lead_email:
            process_schedule_activecampaign.delay(reserva_id)

        # Respond.io NO se envía desde aquí: al crear el Schedule vía ingest, el
        # CRM ya hace su propio push con los campos completos (nombre y número
        # reales del closer, director, horas, país en español) y las etiquetas
        # schedule-<abbr>. Enviarlo también desde aquí disparaba los workflows
        # de Respond ANTES, con campos a medias (closer como 'usuario.email',
        # sin numero_closer, setter vacío) — el WhatsApp de confirmación salía roto.

    # CRM: el destino lo decide EventType.crm_destino:
    #   'schedule'   → tabla Schedules del CRM (+ conversiones, despachadas arriba)
    #   'onboarding' → tabla OnboardingSession
    #   'none'       → no se envía al CRM
    if is_schedule:
        process_schedule_crm.delay(reserva_id)
        reserva.tags.add('sch_crm_dispatched')
    elif et and et.crm_destino == 'onboarding':
        process_onboarding_session.delay(reserva_id)
        reserva.tags.add('sch_onboarding_dispatched')

    logger.info('Reserva %s: dispatched processing tasks', reserva_id)


@shared_task
def sweep_incomplete_reservas():
    """Re-encola tareas cuyo tag sch_*_done falta (reservas de las últimas 24 h, creadas hace > 5 min)."""
    from .models import Reserva
    from .conversions.services.google_ads import ids_de_clic_schedule
    from .conversions.services.utils import build_schedule_ctx
    from calendario.leads.services.utils import is_from_tiktok, is_from_google

    now = timezone.now()
    cutoff_old = now - timedelta(hours=24)
    cutoff_recent = now - timedelta(minutes=5)

    reservas = (
        Reserva.objects
        .filter(fecha_creacion__gte=cutoff_old, fecha_creacion__lte=cutoff_recent)
        .select_related('event_type')
        .prefetch_related('tags')
    )

    requeued = 0
    exclusiones = gpc.exclusiones()
    for reserva in reservas.iterator(chunk_size=200):
        # .all() reutiliza la caché de prefetch_related; .names() la descarta y
        # relanza un values_list por cada reserva (N+1).
        tag_names = set(t.name for t in reserva.tags.all())
        et = reserva.event_type
        is_schedule = bool(et and et.crm_destino == 'schedule')

        # Supabase: siempre.
        if 'sch_supabase_done' not in tag_names and 'sch_supabase_failed' not in tag_names:
            process_schedule_supabase.delay(reserva.pk)
            requeued += 1

        # Academia: solo los tipos de evento marcados.
        #
        # El alta y la cancelación se reintentan por separado porque son dos
        # envíos distintos con dos finales distintos: una reserva que se agendó
        # bien y se canceló después tiene su alta en `sch_academia_done`, y sin
        # una condición propia para la cancelación ese tag la daría por
        # resuelta. La sesión se quedaría en la academia como confirmada para
        # siempre y contaría en las métricas del profesor.
        if et and et.registrar_en_academia:
            if ('sch_academia_done' not in tag_names
                    and 'sch_academia_failed' not in tag_names):
                process_academia_sesion.delay(reserva.pk)
                requeued += 1
            elif (reserva.estado == Reserva.Estado.CANCELADA
                    and 'sch_academia_cancelada' not in tag_names
                    and 'sch_academia_cancelacion_failed' not in tag_names):
                process_academia_cancelacion.delay(reserva.pk)
                requeued += 1

        # Ads (Meta/TikTok/Google) + ActiveCampaign + Respond.io: SOLO reservas Schedule.
        if is_schedule:
            s = build_schedule_ctx(reserva)
            lead = s.lead

            # Plataformas de ads: por Lead si existe, si no por utm_source (fallback).
            if lead:
                tiktok_on = is_from_tiktok(lead)
                google_on = is_from_google(lead)
            else:
                src = (s.utm_source or '').lower()
                tiktok_on = 'tiktok' in src
                google_on = src == 'googleads'

            # Mismo gate que dispatch_schedule_tasks: Legal manda Meta por API;
            # Google Ads/TikTok van por el server container de sGTM.
            sin_cookies = reserva.marketing_permitido is False
            admitida_sin_cookies = sin_cookies and CONVERSION_SIN_COOKIES in tag_names
            if s.school_code == 'cg':
                tiktok_on = google_on = False
            if sin_cookies:
                google_on = admitida_sin_cookies and bool(ids_de_clic_schedule(reserva, lead))
                tiktok_on = tiktok_on and admitida_sin_cookies

            # Meta para todas las reservas Schedule (ver dispatch_schedule_tasks).
            excluir = gpc.clave_email(reserva.email_invitado or '') in exclusiones
            if excluir:
                tiktok_on = google_on = False
            if (not excluir and (not sin_cookies and reserva.meta_directo not in ('', 'pendiente')
                 or admitida_sin_cookies and reserva.meta_directo is None)
                    and 'sch_meta_capi_done' not in tag_names and 'sch_meta_capi_failed' not in tag_names):
                process_schedule_meta_capi.delay(reserva.pk)
                requeued += 1
            if tiktok_on and 'sch_tiktok_events_done' not in tag_names and 'sch_tiktok_events_failed' not in tag_names:
                process_schedule_tiktok_events.delay(reserva.pk)
                requeued += 1
            if google_on and 'sch_google_ads_done' not in tag_names and 'sch_google_ads_failed' not in tag_names:
                process_schedule_google_ads.delay(reserva.pk)
                requeued += 1
            if s.lead_email and 'sch_activecampaign_done' not in tag_names and 'sch_activecampaign_failed' not in tag_names:
                process_schedule_activecampaign.delay(reserva.pk)
                requeued += 1
            # Respond.io: lo push-ea el CRM al recibir el Schedule (ver dispatch).

        # CRM: el destino lo decide EventType.crm_destino (schedule / onboarding / none).
        if is_schedule:
            if ('sch_crm_done' not in tag_names and 'sch_crm_failed' not in tag_names
                    and 'sch_crm_dispatched' not in tag_names):
                process_schedule_crm.delay(reserva.pk)
                reserva.tags.add('sch_crm_dispatched')
                requeued += 1
        elif et and et.crm_destino == 'onboarding':
            if ('sch_onboarding_done' not in tag_names and 'sch_onboarding_failed' not in tag_names
                    and 'sch_onboarding_dispatched' not in tag_names):
                process_onboarding_session.delay(reserva.pk)
                reserva.tags.add('sch_onboarding_dispatched')
                requeued += 1

    logger.info('[Sweep] Checked reservas since %s, requeued %d tasks', cutoff_old, requeued)
    return requeued
