/**
 * Event helpers — arquitectura server-side GTM (sGTM).
 *
 * El contenedor GTM se carga server-side en el <head> a través del loader
 * first-party (load.somos.<marca>.com → _includes/_sgtm_head.html). Es ese
 * contenedor dispara Meta / GA4 / Google Ads cuando hay permiso para cookies
 * publicitarias. El contenedor carga el SDK de TikTok, pero el funnel debe
 * llamar a su píxel para los registros y las citas.
 *
 * Sin permiso, la etiqueta de Google Ads emite la señal de Consent Mode
 * y Meta/TikTok usan el transporte web que no incorpora cookies.
 *
 * Eventos emitidos al dataLayer (configurar el trigger en el contenedor GTM):
 *   - 'virtual_page_view'  → PageView en cambios de etapa SPA (sin recarga)
 *   - 'form_submit_lead'   → Lead                (al enviar el formulario)
 *   - 'calendly_scheduled' → Schedule            (tras agendar en Calendly)
 * El campo `event_id` permite la deduplicación con el server-side / CAPI.
 */

import { getPixelIds, normalizeSchool } from './pixelConfig'
import { metaValue, prepareMeta } from './metaPixel'

const googleAdsConfigured = new Set()
const googleEventsSent = new Set()
const tiktokEvents = new Map()

function isTikTokTraffic(searchParams) {
  const source = (searchParams.get('utm_source') || '').toLowerCase()
  return source.includes('tiktok') || Boolean(searchParams.get('ttclid'))
}

function fireTikTokWithCookies({ schoolSlug, eventId, event, email }) {
  const pixel = getPixelIds(schoolSlug)?.tiktok
  if (!eventId || !pixel || window.cqxMarketingPermitido !== true) return
  if (!isTikTokTraffic(new URLSearchParams(window.location.search))) return

  const key = `${pixel}:${event}:${eventId}`
  if (tiktokEvents.has(key)) return tiktokEvents.get(key)

  // El GTM publicado solo inicializa el SDK y envía PageView. En una
  // confirmación nueva el contenedor todavía puede estar cargando. En cuanto
  // su cola esté disponible, el propio SDK se encarga de procesar el track.
  const envio = (async () => {
    for (let attempt = 0; attempt < 20 && window.cqxMarketingPermitido === true; attempt++) {
      const tracker = window.ttq?.instance?.(pixel)
      if (tracker?.track) {
        const contact = email?.trim().toLowerCase()
        if (contact) tracker.identify?.({ email: contact })
        tracker.track(event, {}, { event_id: eventId })
        window.cqxAuditarConversion?.(schoolSlug, event, eventId, 'tiktok_sdk', { email: contact })
        return true
      }
      await new Promise((resolve) => setTimeout(resolve, 50))
    }
    return false
  })().catch(() => false).then((sent) => {
    if (!sent) tiktokEvents.delete(key)
  })

  tiktokEvents.set(key, envio)
  return envio
}

function fireSocialWithoutCookies({ schoolSlug, eventId, email, schedule = false, value }) {
  const ids = getPixelIds(schoolSlug)
  if (!ids) return
  const { pathname, searchParams } = new URL(window.location.href)
  const source = (searchParams.get('utm_source') || '').toLowerCase()
  const fromMeta = source === 'metaads' || searchParams.has('fbclid')
  const fromTikTok = isTikTokTraffic(searchParams)
  const metaLanding = /evento-online|clase-online-gratuita/.test(pathname) ||
    (normalizeSchool(schoolSlug) === 'conquerlegal' && /^\/hub\/registro-(2-eu|eu|latam|us)\/?$/.test(pathname))
  const envio = window.cqxPixelSinCookies?.({
    escuela: normalizeSchool(schoolSlug),
    meta: (schedule || fromMeta || metaLanding) ? ids.meta : undefined,
    tiktok: fromTikTok ? ids.tiktok : undefined,
    metaEvent: schedule ? 'Schedule' : 'Lead',
    metaValue: value,
    // TikTok normaliza el nombre histórico SubmitForm de Events API a Lead.
    tiktokEvent: schedule ? 'Schedule' : 'Lead',
    eventId,
    email,
  })
  return envio?.catch(() => {})
}

function fireGoogleWithoutCookies(school, event, eventId) {
  const action = getPixelIds(school)?.googleAds?.web?.[event]
  if (!eventId || !action) return
  const key = `${action}:${eventId}`
  if (googleEventsSent.has(key)) return
  googleEventsSent.add(key)

  window.dataLayer = window.dataLayer || []
  window.gtag = window.gtag || function () { window.dataLayer.push(arguments) }
  const tagId = action.split('/')[0]
  const page = new URL(window.location.href)
  for (const key of [...page.searchParams.keys()]) {
    if (!['gclid', 'gbraid', 'wbraid', 'gclsrc'].includes(key)) page.searchParams.delete(key)
  }
  page.hash = ''
  const pageReferrer = document.referrer ? new URL(document.referrer).origin : ''
  if (!googleAdsConfigured.has(tagId)) {
    if (!googleAdsConfigured.size) window.gtag('js', new Date())
    googleAdsConfigured.add(tagId)
    window.gtag('config', tagId, {
      send_page_view: false,
      page_location: page.href,
      page_referrer: pageReferrer,
    })
    const script = document.createElement('script')
    script.async = true
    script.src = `https://www.googletagmanager.com/gtag/js?id=${tagId}`
    document.head.appendChild(script)
  }
  window.gtag('event', 'conversion', {
    send_to: action,
    transaction_id: eventId,
    page_location: page.href,
    page_referrer: pageReferrer,
  })
  window.cqxAuditarConversion?.(school, event === 'lead' ? 'Lead' : 'Schedule', eventId, 'google_gtag', {
    url: true, referente: pageReferrer, gclid: page.searchParams.has('gclid'), gbraid: page.searchParams.has('gbraid'),
    wbraid: page.searchParams.has('wbraid'), gclsrc: page.searchParams.has('gclsrc'),
  })
}

// ---------------------------------------------------------------------------
// DataLayer
// ---------------------------------------------------------------------------

export function pushToDataLayer(data) {
  if (window.cqxGPC) return
  if (window.cqxMarketingPermitido === false) return
  window.dataLayer = window.dataLayer || []
  window.dataLayer.push(data)
}

// ---------------------------------------------------------------------------
// Unified wrappers — un solo dataLayer.push por acción; GTM dispara los tags
// ---------------------------------------------------------------------------

/**
 * Pageview virtual para navegaciones SPA (pushState). El PageView de la carga
 * inicial lo dispara el contenedor GTM al cargar; este se usa al cambiar de
 * etapa (landing → video → stepform → confirmación) sin recarga.
 */
export function fireAllPageView() {
  pushToDataLayer({
    event: 'virtual_page_view',
    page_location: window.location.href,
    page_path: window.location.pathname,
  })
}

// Landing y StepForm comparten el evento, incluso tras recargar el segundo.
// Un mismo visitante puede enviar otro registro con otro event_id.
const firedLeads = new Set()

/**
 * Lead — al enviar el formulario.
 * GTM envía Meta/GA4/Google; TikTok normaliza el SubmitForm de Events API al
 * mismo evento Lead que manda el SDK. Idempotente por escuela y evento.
 */
export function fireAllLead({ eventId, journeyId, email, phone, name, schoolSlug, fbp, fbc, region }) {
  if (window.cqxGPC) return
  const key = `cqx_sent_lead:${normalizeSchool(schoolSlug)}:${eventId || journeyId}`
  if (firedLeads.has(key)) return
  try {
    if (sessionStorage.getItem(key)) return
    sessionStorage.setItem(key, '1')
  } catch { /* El Set sigue cubriendo la SPA. */ }
  firedLeads.add(key)
  const value = metaValue(region)
  if (window.cqxMarketingPermitido === false) {
    fireSocialWithoutCookies({ schoolSlug, eventId, email, value })
    fireGoogleWithoutCookies(schoolSlug, 'lead', eventId)
    return
  }
  prepareMeta({ schoolSlug, event: 'Lead', id: eventId, journeyId, email, phone, name, value })
  pushToDataLayer({
    event: 'form_submit_lead',
    school: normalizeSchool(schoolSlug),
    event_id: eventId || '',
    journey_id: journeyId || '',
    // Datos para advanced matching / server-side (GTM los hashea/normaliza)
    lead_email: email || '',
    lead_phone: phone || '',
    lead_name: name || '',
    fbp: fbp || '',
    fbc: fbc || '',
    // Aliases que ya consumía el contenedor existente
    form_email: email || '',
    form_name: name || '',
    form_phone: phone || '',
  })
  window.cqxAuditarConversion?.(schoolSlug, 'Lead', eventId, 'gtm_data_layer', {
    email, telefono: phone, nombre: name, fbp, fbc,
  })
  fireTikTokWithCookies({ schoolSlug, eventId, event: 'Lead', email })
}

/**
 * Schedule — tras agendar la llamada en Calendly.
 * GTM envía Meta/GA4/Google; el SDK de TikTok recibe el ID de la cita.
 */
export function fireAllSchedule({ eventId, journeyId, schoolSlug, calendlyEventUuid, scheduleEventId, email, name, phone, region, value = metaValue(region, true) }) {
  if (window.cqxGPC) return
  if (window.cqxMarketingPermitido === false) {
    fireGoogleWithoutCookies(schoolSlug, 'schedule', scheduleEventId || eventId)
    // Para una navegación inmediata, el llamador puede esperar hasta que el
    // hash esté listo y fetch quede encolado, sin esperar a la red.
    return fireSocialWithoutCookies({ schoolSlug, eventId: scheduleEventId || eventId, email, schedule: true, value })
  }
  prepareMeta({ schoolSlug, event: 'Schedule', id: scheduleEventId || eventId, journeyId, email, phone, name, value })
  pushToDataLayer({
    event: 'calendly_scheduled',
    school: normalizeSchool(schoolSlug),
    event_id: eventId || '',
    journey_id: journeyId || '',
    calendly_event_uuid: calendlyEventUuid || '',
    schedule_event_id: scheduleEventId || '',
  })
  window.cqxAuditarConversion?.(schoolSlug, 'Schedule', scheduleEventId || eventId, 'gtm_data_layer', {})
  return fireTikTokWithCookies({ schoolSlug, eventId: scheduleEventId || eventId, event: 'Schedule', email })
}

export { normalizeSchool }
