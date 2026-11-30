import { createContext, useState, useEffect, useCallback, useMemo } from 'react'
import { generateEventId, getOrCreateEventId, getOrCreateJourneyId, generateScheduleEventId, getOrCreatePrellamadaUuid } from '../../lib/trackingIds'
import { getPixelCookies } from '../../lib/cookies'
import { getUtmParams, getClickIds, buildTrackingPayload } from '../../lib/utmParams'
import { pushToDataLayer } from '../../lib/pixelEvents'

export const TrackingContext = createContext(null)

export default function TrackingProvider({ children }) {
  const [eventId] = useState(() => getOrCreateEventId())
  const [journeyId] = useState(() => getOrCreateJourneyId())
  // uuid de la Prellamada: se reutiliza durante 24h (ver trackingIds.js), para
  // que volver a entrar al embudo caiga en la MISMA Prellamada en vez de crear
  // otra. Es la clave de upsert que viaja al CRM.
  const [prellamadaUuid] = useState(() => getOrCreatePrellamadaUuid())
  const [utmParams] = useState(() => getUtmParams())
  const [clickIds] = useState(() => getClickIds())
  // Lectura al montar: crea `_fbc` a partir del `fbclid` de la URL cuanto antes.
  // NO sirve como valor final de `_fbp`: esa cookie la pone el píxel de Meta
  // cuando GTM carga, y GTM se difiere al primer gesto o a ~3,5 s de reposo
  // (`_sgtm_head.html`), así que al montar casi nunca existe todavía. Leída
  // aquí, un visitante nuevo mandaba siempre `_fbp` vacío (solo lo traía quien
  // ya tenía la cookie de otra visita).
  const [pixelCookies] = useState(() => getPixelCookies())
  // Lectura en el momento de usarla (envío del formulario): lo que haya ahora
  // en las cookies, y lo del montaje como respaldo.
  const leerPixelCookies = useCallback(() => {
    const ahora = getPixelCookies()
    return {
      _fbc: ahora._fbc || pixelCookies._fbc || '',
      _fbp: ahora._fbp || pixelCookies._fbp || '',
      _ttp: ahora._ttp || pixelCookies._ttp || '',
    }
  }, [pixelCookies])
  // IPv6 del visitante. Django solo ve la IPv4 que le pasa Cloudflare, así que
  // hay que preguntarla desde el cliente igual que hacía conquerx-funnels-new
  // (`api64.ipify.org`, quedándose con la respuesta solo si trae ':', porque el
  // servicio devuelve la IPv4 cuando no hay IPv6). Es un dato de matching para
  // las CAPI de Meta y TikTok. Fire-and-forget: si falla o tarda, el formulario
  // se envía igual y el campo va vacío, como hasta ahora.
  const [ipv6, setIpv6] = useState('')

  useEffect(() => {
    let cancelado = false
    fetch('https://api64.ipify.org?format=json')
      .then((r) => r.json())
      .then((d) => {
        if (!cancelado && d?.ip && d.ip.includes(':')) setIpv6(d.ip)
      })
      .catch(() => {})
    return () => { cancelado = true }
  }, [])

  useEffect(() => {
    pushToDataLayer({
      event_id: eventId,
      journey_id: journeyId,
    })
    console.log('[Tracking] event_id:', eventId, '| journey_id:', journeyId)
  }, [eventId, journeyId])

  const generateNewEventId = useCallback(() => generateEventId(), [])

  const buildFullPayload = useCallback(
    () =>
      buildTrackingPayload({
        eventId,
        journeyId,
        uuid: prellamadaUuid,
        utmParams,
        clickIds,
        pixelCookies: leerPixelCookies(),
        ipv6,
      }),
    [eventId, journeyId, prellamadaUuid, utmParams, clickIds, leerPixelCookies, ipv6]
  )

  const value = useMemo(
    () => ({
      eventId,
      journeyId,
      prellamadaUuid,
      utmParams,
      clickIds,
      pixelCookies,
      leerPixelCookies,
      generateNewEventId,
      generateScheduleEventId,
      buildFullPayload,
    }),
    [eventId, journeyId, prellamadaUuid, utmParams, clickIds, pixelCookies, leerPixelCookies, generateNewEventId, buildFullPayload]
  )

  return <TrackingContext.Provider value={value}>{children}</TrackingContext.Provider>
}
