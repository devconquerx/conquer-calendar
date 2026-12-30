import logging
import time

import requests
from django.conf import settings

from calendario.core.resiliencia import nivel_de_fallo

from calendario.leads.services.utils import es_lead_de_lanzamiento

logger = logging.getLogger(__name__)

# Lead.school (slug interno del calendario) → código de escuela del CRM, el
# vocabulario que guardaba el funnel viejo en LeadRegister.school. OJO finance:
# el CRM usa 'fi' (SCHOOL_TAGS/SCHOOL_PIXEL_MAP indexan por 'fi'); con el slug
# largo su Meta CAPI/TikTok/Ads de paridad daban SKIP (pixel_id=None). La
# traducción vive SOLO aquí: internamente el calendario sigue con el slug (los
# tags de Respond.io derivan 'CF' de él y no deben cambiar).
_SCHOOL_CRM_CODE = {
    'conquer-blocks': 'cb', 'conquerblocks': 'cb', 'conquer-blocks-esp': 'cb',
    # Conquer AI cuelga de Blocks para el CRM (no hay escuela 'ai'): se
    # distingue por el funnel, 'ai-eu'.
    'conquer-ai': 'cb', 'conquerai': 'cb',
    'conquer-finance': 'fi', 'conquerfinance': 'fi', 'cf': 'fi',
    # Kids no es una escuela aparte para el CRM: es una línea de Languages y va
    # como 'cl', igual que 'conquer-blocks-esp' va como 'cb'. Sin esta entrada
    # el slug viajaba crudo ('conquer-languages-kids') y el CRM lo guardaba como
    # escuela desconocida.
    'conquer-languages': 'cl', 'conquerlanguages': 'cl', 'conquer-languages-kids': 'cl',
    'conquer-legal': 'cg', 'conquerlegal': 'cg',
}


def push_lead(lead):
    """Envía el Lead al ingest del CRM.

    Devuelve True si se llegó a enviar y False si se omitió por falta de API
    key. Lo devuelve en vez de tragárselo porque quien llama marca el lead como
    enviado: sin este aviso, una key ausente o rotada dejaría todos los leads
    marcados `crm_done` sin haber salido, y el sweep no los reintentaría nunca.
    """
    base_url = settings.CRM_BASE_URL.rstrip('/')
    url = f'{base_url}/api/v1/ingest/lead-register/'
    api_key = settings.CRM_API_KEY

    if not api_key:
        logger.warning('[CRM] No API key configured, skipping lead %s', lead.pk)
        return False

    payload = {
        # Discriminador de origen: con 'calendario' el CRM NO re-etiqueta ni
        # re-empuja conversiones (lo hace esta app); sin él (Make/funnel viejo)
        # el CRM sigue haciendo todo como siempre.
        # `source: calendario` le dice al CRM que NO etiquete ni empuje
        # conversiones, porque de eso se encarga esta app. Para los leads de
        # evento es al revés: aquí solo se hace el POST y nada más, así que hay
        # que dejar que el CRM haga su trabajo de siempre —Respond.io,
        # ActiveCampaign, tags— igual que cuando los mandaba Make, que tampoco
        # enviaba `source`. Sin esto llegaban sin una sola etiqueta y se
        # quedaban fuera de los flujos.
        **({} if es_lead_de_lanzamiento(lead) else {'source': 'calendario'}),
        'marketing_permitido': lead.marketing_permitido,
        'email': lead.email,
        'full_name': lead.full_name,
        'last_name': lead.last_name,
        'lead_phone': lead.lead_phone,
        'lead_phone_prefix': lead.lead_phone_prefix,
        'lead_country': lead.lead_country,
        'date_submitted': lead.date_submitted.isoformat() if lead.date_submitted else None,
        'ip_address': lead.ip_address,
        'ipv6_address': lead.ipv6_address,
        'page_url': lead.page_url,
        'funnel': lead.funnel,
        'school': _SCHOOL_CRM_CODE.get((lead.school or '').lower().strip(), lead.school),
        'product': lead.product,
        'conditions': lead.conditions,
        # UTMs
        'utm_source': lead.utm_source,
        'utm_campaign': lead.utm_campaign,
        'utm_medium': lead.utm_medium,
        'utm_content': lead.utm_content,
        'utm_term': lead.utm_term,
        'utm_idcampaign': lead.utm_idcampaign,
        'utm_adsetid': lead.utm_adsetid,
        'utm_adid': lead.utm_adid,
        'utm_form_variant': lead.utm_form_variant,
        'utm_title': lead.utm_title,
        'utm_vsl': lead.utm_vsl,
        # Click IDs
        'gclid': lead.gclid,
        'gbraid': lead.gbraid,
        'wbraid': lead.wbraid,
        'fbclid': lead.fbclid,
        'msclkid': lead.msclkid,
        'dclid': lead.dclid,
        'ttclid': lead.ttclid,
        'gclsrc': lead.gclsrc,
        # Cookies de píxel (advanced matching del CAPI de paridad del CRM; el
        # funnel viejo las mandaba y el ingest ya las acepta)
        '_fbp': lead._fbp,
        '_fbc': lead._fbc,
        '_ttp': lead._ttp,
        '_ga': lead._ga,
        '_gid': lead._gid,
        # Tracking
        'event_id': lead.event_id,
        'journey_id': lead.journey_id,
        'recaptcha_score': float(lead.recaptcha_score) if lead.recaptcha_score is not None else None,
        'user_agent': lead.user_agent,
        # Geo
        'country_code': lead.country_code,
        'country_name': lead.country_name,
        'city': lead.city,
        'is_proxy': lead.is_proxy,
    }

    from calendario.funnels.gpc import excluido, quitar_identificadores
    if excluido(lead.email):
        payload.update(cqx_gpc=True, marketing_permitido=False)
        quitar_identificadores(payload)
    payload = {k: v for k, v in payload.items() if v is not None}

    start = time.time()
    response = requests.post(
        url,
        json=payload,
        headers={
            'X-API-Key': api_key,
            'Content-Type': 'application/json',
        },
        timeout=15,
    )
    elapsed_ms = int((time.time() - start) * 1000)

    if response.status_code in (200, 201):
        logger.info(
            '[CRM] Lead %s sent successfully (%dms) — response: %s',
            lead.pk, elapsed_ms, response.text[:200],
        )
        # El ingest responde {"id": <LeadRegister.pk>, "created": true}; se
        # guarda como referencia al LeadRegister del CRM.
        try:
            lr_id = int((response.json() or {}).get('id') or 0)
        except (ValueError, TypeError, AttributeError):
            lr_id = 0
        if lr_id and lead.crm_lead_register_id != lr_id:
            lead.crm_lead_register_id = lr_id
            lead.save(update_fields=['crm_lead_register_id'])
    else:
        logger.log(
            nivel_de_fallo(status=response.status_code),
            '[CRM] Lead %s failed (%dms) — status=%d response=%s',
            lead.pk, elapsed_ms, response.status_code, response.text[:500],
        )
        response.raise_for_status()

    return True


def push_vsl_progress(email, vsl_key, percent):
    """PATCH del progreso de vídeo al CRM ingest.

    Vivía en `leads/views.py` y salía dentro del request de
    `/f/api/video-progress/`. Ahora la llama `process_vsl_crm` desde la cola:
    ver ahí por qué. Sin CRM_API_KEY hace no-op y lo registra. Si el CRM no
    responde o da 5xx, lanza para que la tarea lo reintente.
    """
    api_key = getattr(settings, 'CRM_API_KEY', '')
    if not api_key:
        logger.warning('[CRM] No API key configured, skipping vsl-progress PATCH')
        return

    base_url = getattr(settings, 'CRM_BASE_URL', '').rstrip('/')
    url = f'{base_url}/api/v1/ingest/lead-register/vsl-progress/'

    payload = {
        'email': email,
        'vsl_percent_cb': None,
        'vsl_percent_cl': None,
        'vsl_percent_cf': None,
    }
    payload[vsl_key] = percent

    try:
        response = requests.patch(
            url,
            json=payload,
            headers={'X-API-Key': api_key, 'Content-Type': 'application/json'},
            timeout=10,
        )
        if response.status_code in (200, 201):
            logger.info('[CRM] vsl-progress PATCH ok for %s (%s=%s)', email, vsl_key, percent)
        elif response.status_code == 404:
            # No es un fallo: es alguien viendo el vídeo cuyo correo no está en
            # el CRM —tráfico que entra por un enlace directo, sin pasar por el
            # formulario—. Se registraba como error y eran 87 eventos semanales
            # en Sentry tapando los que sí importan. Queda como info por si
            # algún día hace falta medir cuántos son.
            logger.info(
                '[CRM] vsl-progress: %s no tiene LeadRegister, no hay dónde anotarlo', email,
            )
        else:
            logger.log(
                nivel_de_fallo(status=response.status_code),
                '[CRM] vsl-progress PATCH failed — status=%d response=%s',
                response.status_code, response.text[:500],
            )
            # Un 5xx se reintenta (process_vsl_crm, 24 h): el CRM guarda el
            # máximo, así que un hito viejo que llega tarde no pisa a uno nuevo.
            if nivel_de_fallo(status=response.status_code) == logging.WARNING:
                response.raise_for_status()
    except requests.RequestException as exc:
        logger.warning('[CRM] vsl-progress PATCH error: %s', exc)
        raise
