import logging

from calendario.leads.services.activecampaign import enviar_relay
from .utils import _escuela_del_evento, _school_code_from_escuela, build_schedule_ctx

logger = logging.getLogger(__name__)

ESCUELAS_PUENTE = {'cb', 'cf', 'cl', 'cg'}


def _escuelas_puente():
    return ESCUELAS_PUENTE


def _registro_del_lead(lead, escuela, email):
    """Registro del lead de la reserva (funnel, nombre, UTM y si llegó a AC), para que Relay complete a quien se
    registró antes de activar el puente y agenda ahora. Solo si es el mismo email y la misma escuela que la agenda."""
    if lead is None or (lead.email or '').strip().lower() != (email or '').strip().lower():
        return None
    from calendario.leads.services.activecampaign import CUSTOM_FIELD_MAP, _escuela_relay, _funnel_key, get_school_code

    codigo = get_school_code(lead)
    if _escuela_relay(codigo) != escuela:
        return None
    etiquetas = set(lead.tags.names())
    return {'funnel': _funnel_key(lead, codigo) or '', 'nombre_completo': lead.full_name or '',
            'utm': {k: str(getattr(lead, k)) for k in CUSTOM_FIELD_MAP if getattr(lead, k, None)},
            'en_ac': bool(etiquetas & {'activecampaign_done', 'relay_puente_lead_done'}),
            'referencia': f'calendar-lead:{lead.pk}', 'fecha': lead.created.isoformat() if lead.created else ''}


def push_relay(reserva, s=None):
    """Devuelve False solo para reservas fuera del alcance de Relay."""
    s = s or build_schedule_ctx(reserva)
    codigo = s.school_code or _school_code_from_escuela(_escuela_del_evento(reserva.event_type))
    escuela = 'cf' if codigo == 'fi' else codigo
    if not s.lead_email or escuela not in _escuelas_puente():
        return False
    datos = {'email': s.lead_email, 'nombre_completo': s.lead_name or '', 'escuela': escuela,
             'telefono': s.lead_phone_number or '', 'origen': 'calendar', 'reiniciar': False}
    if registro := _registro_del_lead(getattr(s, 'lead', None), escuela, s.lead_email):
        datos['registro'] = registro
    r = enviar_relay('agenda', datos, f'calendar:agenda:{reserva.pk}')
    try:
        relay = bool(r.json().get('relay'))
    except ValueError:
        relay = None
    logger.info('[Relay] Reserva %s: agenda %s enviada al puente (relay=%s)', reserva.pk, escuela, relay)
    return True


def push_schedule(reserva):
    """Registra la agenda en Relay y marca su recepción."""
    if push_relay(reserva):
        reserva.tags.add('sch_relay_puente_done')
