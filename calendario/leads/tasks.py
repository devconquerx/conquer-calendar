import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone
from calendario.funnels.consentimiento import CONVERSION_SIN_COOKIES
from calendario.funnels import gpc

logger = logging.getLogger(__name__)

# Solo los leads admitidos tras activar este flujo se recuperan en el sweep.
GOOGLE_ADS_CLICK_DENIED = 'google_ads_click_denied'

# ---------------------------------------------------------------------------
# Retry policy shared by all service tasks
# ---------------------------------------------------------------------------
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
# Individual service tasks
# ---------------------------------------------------------------------------

@shared_task(**RETRY_POLICY)
def process_meta_capi(self, lead_id, esperas=0):
    # `esperas` queda por compatibilidad con tareas ya encoladas; no se usa.
    from calendario.leads.models import Lead
    from calendario.leads.services import meta_capi

    lead = Lead.objects.get(pk=lead_id)
    if (lead.marketing_permitido is False
            and not lead.tags.filter(name=CONVERSION_SIN_COOKIES).exists()):
        return
    if gpc.excluido(lead.email):
        return
    meta_capi.push_lead(lead)
    lead.tags.add('meta_capi_done')
    logger.info('Lead %s: meta_capi_done', lead_id)


@shared_task(**RETRY_POLICY)
def process_tiktok_events(self, lead_id):
    from calendario.leads.models import Lead
    from calendario.leads.services import tiktok_events

    lead = Lead.objects.get(pk=lead_id)
    if (lead.marketing_permitido is False
            and not lead.tags.filter(name=CONVERSION_SIN_COOKIES).exists()):
        return
    if gpc.excluido(lead.email):
        return
    tiktok_events.push_lead(lead)
    lead.tags.add('tiktok_events_done')
    logger.info('Lead %s: tiktok_events_done', lead_id)


@shared_task(**RETRY_POLICY)
def process_google_ads(self, lead_id):
    from calendario.leads.models import Lead
    from calendario.leads.services import google_ads

    lead = Lead.objects.get(pk=lead_id)
    if lead.marketing_permitido is False and not lead.tags.filter(name=GOOGLE_ADS_CLICK_DENIED).exists():
        return
    if gpc.excluido(lead.email):
        return
    aceptado = google_ads.push_lead(lead)
    tag = 'google_ads_done' if aceptado else 'google_ads_failed'
    lead.tags.add(tag)
    logger.info('Lead %s: %s', lead_id, tag)


@shared_task(**RETRY_POLICY)
def process_respondio(self, lead_id):
    from calendario.leads.models import Lead
    from calendario.leads.services import respondio

    lead = Lead.objects.get(pk=lead_id)
    respondio.push_lead(lead)
    lead.tags.add('respondio_done')
    logger.info('Lead %s: respondio_done', lead_id)


@shared_task(**RETRY_POLICY)
def process_activecampaign(self, lead_id):
    from calendario.leads.models import Lead
    from calendario.leads.services import activecampaign

    lead = Lead.objects.get(pk=lead_id)
    activecampaign.push_lead(lead)
    lead.tags.add('activecampaign_done')
    logger.info('Lead %s: activecampaign_done', lead_id)


@shared_task
def process_funnelchat(lead_id):
    """Ya no hace nada: los flows de bienvenida de FunnelChat están apagados a
    propósito (no se usan) y cada envío volvía con 409 `flow_disabled`. Los
    reintentos acababan en 429 y en una alerta de circuito abierto por minuto.

    Se queda como no-op solo para vaciar las tareas que siguen en la cola.
    """
    logger.info('Lead %s: FunnelChat retirado, skip', lead_id)


@shared_task(**RETRY_POLICY)
def process_vsl_activecampaign(self, lead_id, percent, region=None):
    """Escribe el % de VSL visto en ActiveCampaign (cada 10%).

    A diferencia del resto de tareas de este módulo no marca ningún tag *_done:
    se dispara una vez por cada tramo reportado, así que no la recoge el sweep.
    """
    from calendario.leads.models import Lead
    from calendario.leads.services import activecampaign

    lead = Lead.objects.get(pk=lead_id)
    activecampaign.push_vsl_percent(lead, percent, region, evento_id=self.request.id)


@shared_task(**RETRY_POLICY)
def process_vsl_crm(self, email, vsl_key, percent):
    """Reenvía el hito de VSL al CRM.

    Salía con `requests.patch` dentro del request de `/f/api/video-progress/`,
    que es un ping cada 10% de vídeo: cuando el CRM tardaba, la petición del
    visitante se quedaba esperando hasta diez segundos y con ella uno de los
    tres workers de gunicorn (FUNNELS-5C, 121 read timeout en una semana). Ese
    dato no le urge a nadie, así que va por la cola como sus dos vecinos de la
    misma vista: el respaldo en Supabase y el % a ActiveCampaign.

    Si el CRM está caído (red, timeout, 5xx) `push_vsl_progress` lanza y la
    tarea se reintenta como las demás del CRM; antes se tragaba el fallo y el
    hito se perdía (FUNNELS-5C/C). Un 4xx no se reintenta: repetirlo no lo
    arregla.
    """
    from calendario.leads.services import crm

    crm.push_vsl_progress(email, vsl_key, percent)


@shared_task(**RETRY_POLICY)
def process_crm_send(self, lead_id):
    """Envía el Lead al CRM ingest. Gated por CRM_INGEST_ENABLED:
    mientras esté en False hace no-op (y el sweep no lo reintenta)."""
    if not settings.CRM_INGEST_ENABLED:
        logger.info('Lead %s: CRM send SKIPPED (CRM_INGEST_ENABLED=False)', lead_id)
        return

    from calendario.leads.models import Lead
    from calendario.leads.services import crm, geo

    lead = Lead.objects.get(pk=lead_id)
    # Geo por IP antes del envío (el funnel viejo mandaba city/country con el
    # lead). Best-effort: si geojs falla, el lead viaja sin geo igualmente.
    try:
        geo.enrich_lead(lead)
    except Exception:
        logger.exception('Lead %s: geo enrichment falló; se continúa sin geo', lead_id)
    enviado = crm.push_lead(lead)
    if not enviado:
        # Sin API key no ha salido nada. Se marca aparte para que el sweep lo
        # reintente cuando la key vuelva, en vez de darlo por enviado.
        lead.tags.add('crm_skipped')
        logger.warning('Lead %s: crm_skipped (sin API key)', lead_id)
        return
    lead.tags.add('crm_done')
    logger.info('Lead %s: crm_done', lead_id)


@shared_task(**RETRY_POLICY)
def process_supabase(self, lead_id):
    """Respaldo del Lead en Supabase. Independiente del CRM: se ejecuta siempre,
    aunque el envío al CRM esté desactivado."""
    from calendario.leads.models import Lead
    from calendario.leads.services import supabase

    lead = Lead.objects.get(pk=lead_id)
    supabase.push_lead(lead)
    lead.tags.add('supabase_done')
    logger.info('Lead %s: supabase_done', lead_id)


# ---------------------------------------------------------------------------
# Dispatch helper — called from the signal
# ---------------------------------------------------------------------------

from calendario.leads.services.utils import es_lead_de_lanzamiento  # noqa: F401


def dispatch_lead_tasks(lead_id):
    """Evaluate conditions and enqueue applicable service tasks for a lead."""
    from calendario.leads.models import Lead
    from calendario.leads.services.utils import fires_pixel_lead, is_from_meta, is_from_tiktok, is_from_google

    from calendario.leads.services.utils import get_school_code

    lead = Lead.objects.get(pk=lead_id)
    lanzamiento = es_lead_de_lanzamiento(lead)
    es_legal = get_school_code(lead) == 'cg'
    sin_cookies = lead.marketing_permitido is False
    meta_on = fires_pixel_lead(lead) or is_from_meta(lead)
    tiktok_on = not es_legal and is_from_tiktok(lead)
    google_on = is_from_google(lead) and (
        bool(lead.gclid or lead.gbraid or lead.wbraid) if sin_cookies else not es_legal
    )
    excluir = gpc.excluido(lead.email)
    if excluir:
        meta_on = tiktok_on = google_on = False
    if not excluir and sin_cookies and (lanzamiento or meta_on or tiktok_on):
        lead.tags.add(CONVERSION_SIN_COOKIES)
    if not lanzamiento and sin_cookies and google_on:
        lead.tags.add(GOOGLE_ADS_CLICK_DENIED)

    process_supabase.delay(lead_id)

    if lanzamiento:
        # El CRM sigue enviando los lanzamientos con cookies autorizadas.
        # Para los nuevos registros sin cookies, el CRM conserva su guardia;
        # este calendario envía los eventos con el mismo ID del formulario.
        if sin_cookies and not excluir:
            process_meta_capi.delay(lead_id)
            process_tiktok_events.delay(lead_id)
        process_crm_send.delay(lead_id)
        logger.info('Lead %s: lanzamiento → CRM', lead_id)
        return

    # En Legal, con cookies, Google Ads y TikTok siguen por sGTM. Sin cookies
    # no se carga ese contenedor; Google puede recibir el clic por API.
    # Meta CAPI va para TODOS los leads de landings con pixel (cualquier fuente),
    # igual que el CRM viejo — no solo los de MetaAds (paridad y dedup del pixel).
    if meta_on:
        process_meta_capi.delay(lead_id)
    if tiktok_on:
        process_tiktok_events.delay(lead_id)
    if google_on:
        process_google_ads.delay(lead_id)
    # Respond.io: las etiquetas de lead (lead-<ABBR>, <ABBR>, región) se asignan
    # al crear el lead, tenga teléfono o no. Si llega sin teléfono, el contacto se
    # crea por email y el número se reconcilia luego (prellamada/reserva).
    if lead.email:
        process_respondio.delay(lead_id)
        # Validar el email no es cosa del calendario: lo hace Relay al recibir
        # el contacto, y él decide si lo escribe en ActiveCampaign.
        process_activecampaign.delay(lead_id)
        process_crm_send.delay(lead_id)

    logger.info('Lead %s: dispatched processing tasks', lead_id)


# ---------------------------------------------------------------------------
# Periodic sweep — catches anything that failed after all retries
# ---------------------------------------------------------------------------

@shared_task
def sweep_incomplete_leads():
    """Re-encola tareas cuyo tag *_done falta (leads de las últimas 24 h, creados hace > 5 min)."""
    from calendario.leads.models import Lead
    from calendario.leads.services.utils import fires_pixel_lead, is_from_meta, is_from_tiktok, is_from_google

    now = timezone.now()
    cutoff_old = now - timedelta(hours=24)
    cutoff_recent = now - timedelta(minutes=5)

    leads = (
        Lead.objects
        .filter(created__gte=cutoff_old, created__lte=cutoff_recent)
        .prefetch_related('tags')
    )

    from calendario.leads.services.utils import get_school_code

    requeued = 0
    # Sin `.iterator(chunk_size=200)`: con él Django repite el prefetch de tags
    # por cada bloque de 200 (~20 queries por pasada, FUNNELS-F2/CJ). Son los
    # leads de 24 h —unos miles—, así que caben en memoria de una vez.
    exclusiones = gpc.exclusiones()
    for lead in leads:
        excluir = gpc.clave_email(lead.email or '') in exclusiones
        # .all() reutiliza la caché de prefetch_related; .names() la descarta y
        # relanza un values_list por cada lead (N+1).
        tag_names = set(t.name for t in lead.tags.all())

        # Supabase: todos, también los de evento.
        if 'supabase_done' not in tag_names and 'supabase_failed' not in tag_names:
            process_supabase.delay(lead.pk)
            requeued += 1

        if es_lead_de_lanzamiento(lead):
            if not excluir and CONVERSION_SIN_COOKIES in tag_names:
                if not tag_names & {'meta_capi_done', 'meta_capi_failed'}:
                    process_meta_capi.delay(lead.pk)
                    requeued += 1
                if not tag_names & {'tiktok_events_done', 'tiktok_events_failed'}:
                    process_tiktok_events.delay(lead.pk)
                    requeued += 1
            if (settings.CRM_INGEST_ENABLED and lead.email
                    and 'crm_done' not in tag_names and 'crm_failed' not in tag_names):
                process_crm_send.delay(lead.pk)
                requeued += 1
            continue

        # Mismo gate que dispatch_lead_tasks: Legal manda Meta por API;
        # Google Ads/TikTok van por el server container de sGTM.
        es_legal = get_school_code(lead) == 'cg'

        permite_ads = lead.marketing_permitido is not False
        envia_conversion = not excluir and (permite_ads or CONVERSION_SIN_COOKIES in tag_names)
        if envia_conversion and (fires_pixel_lead(lead) or is_from_meta(lead)) and 'meta_capi_done' not in tag_names and 'meta_capi_failed' not in tag_names:
            process_meta_capi.delay(lead.pk)
            requeued += 1

        if envia_conversion and not es_legal and is_from_tiktok(lead) and 'tiktok_events_done' not in tag_names and 'tiktok_events_failed' not in tag_names:
            process_tiktok_events.delay(lead.pk)
            requeued += 1

        if (not excluir and ((permite_ads and not es_legal) or GOOGLE_ADS_CLICK_DENIED in tag_names)
                and is_from_google(lead)
                and 'google_ads_done' not in tag_names and 'google_ads_failed' not in tag_names):
            process_google_ads.delay(lead.pk)
            requeued += 1

        if lead.email and 'respondio_done' not in tag_names and 'respondio_failed' not in tag_names:
            process_respondio.delay(lead.pk)
            requeued += 1

        if (lead.email and 'activecampaign_done' not in tag_names
                and 'activecampaign_failed' not in tag_names):
            process_activecampaign.delay(lead.pk)
            requeued += 1

        if (settings.CRM_INGEST_ENABLED and lead.email
                and 'crm_done' not in tag_names and 'crm_failed' not in tag_names):
            process_crm_send.delay(lead.pk)
            requeued += 1

    logger.info('[Sweep] Checked leads since %s, requeued %d tasks', cutoff_old, requeued)
    return requeued
