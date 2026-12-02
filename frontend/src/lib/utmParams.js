/**
 * UTM parameter and click ID extraction from current URL.
 */
import { getGoogleClickIdsFromCookies } from './cookies'

export const TRACKING_QUERY_KEYS = [
  'utm_source',
  'utm_medium',
  'utm_campaign',
  'utm_content',
  'utm_term',
  'utm_idcampaign',
  'utm_adsetid',
  'utm_adid',
  'conditions',
  'product',
  '_ga',
  '_gid',
  // No es un UTM: es el pre_email del setter que generó el link directo de
  // preagendamiento (lo manda el CRM en la URL de /agenda/.../). Viaja igual
  // que los UTMs — mismo mecanismo de propagación — hasta la Reserva y de ahí
  // al CRM como campo separado (ver bookings/services.py RESERVA_TRACKING_FIELDS
  // y conversions/services/crm.py).
  'setter',
]

const CLICK_ID_KEYS = [
  'gclid',
  'gbraid',
  'wbraid',
  'fbclid',
  'msclkid',
  'dclid',
  'ttclid',
  'gclsrc',
]

// Nombres alternativos con los que puede llegar una clave en la URL. El CRM
// llama `setter_pre_email` al pre_email del setter en los links que genera;
// aqui dentro (y hasta Reserva.setter) la clave es `setter`.
const QUERY_KEY_ALIASES = {
  setter: ['setter_pre_email'],
}

/** Read UTM params from current URL */
export function getUtmParams() {
  if (typeof window === 'undefined') return {}
  const params = new URLSearchParams(window.location.search)
  const result = {}
  for (const key of TRACKING_QUERY_KEYS) {
    const val = params.get(key) || (QUERY_KEY_ALIASES[key] || []).map((a) => params.get(a)).find(Boolean)
    if (val) result[key] = val
  }
  return result
}

/** Read ad platform click IDs from current URL */
export function getClickIds() {
  if (typeof window === 'undefined') return {}
  const params = new URLSearchParams(window.location.search)
  const result = {}
  for (const key of CLICK_ID_KEYS) {
    const val = params.get(key)
    if (val) result[key] = val
  }
  return result
}

const GOOGLE_CLICK_ID_KEYS = ['gclid', 'gbraid', 'wbraid']

/**
 * Si la URL no trae ningún click id de Google, usa el que guardó el Conversion
 * Linker en sus cookies (ver getGoogleClickIdsFromCookies). Se lee al armar el
 * payload, no al montar, porque la cookie la pone GTM y puede llegar después.
 * Nunca mezcla: si la URL trae alguno, manda solo los de la URL.
 */
function clickIdsConRespaldoDeGoogle(clickIds) {
  const ids = clickIds || {}
  if (GOOGLE_CLICK_ID_KEYS.some((k) => ids[k])) return ids
  return { ...ids, ...getGoogleClickIdsFromCookies() }
}

/**
 * Build a flat tracking payload combining UTMs + click IDs + pixel cookies + tracking IDs.
 */
export function buildTrackingPayload({ eventId, journeyId, uuid, utmParams, clickIds, pixelCookies, ipv6 }) {
  return {
    event_id: eventId,
    journey_id: journeyId,
    // uuid de la Prellamada (clave de upsert en el CRM). Solo se incluye si viene.
    ...(uuid ? { uuid } : {}),
    ...utmParams,
    ...clickIdsConRespaldoDeGoogle(clickIds),
    _fbc: pixelCookies?._fbc || '',
    _fbp: pixelCookies?._fbp || '',
    _ttp: pixelCookies?._ttp || '',
    // IPv6 del visitante, resuelta en cliente. El servidor solo ve la IPv4 que
    // le entrega Cloudflare, así que sin esto el campo llegaba siempre vacío.
    // Solo se incluye si se resolvió: si el fetch aún no volvió, mejor omitirla
    // que pisar con '' un valor que el CRM ya tuviera.
    ...(ipv6 ? { ipv6_address: ipv6 } : {}),
    user_agent: navigator.userAgent || '',
    url: window.location.href,
  }
}
