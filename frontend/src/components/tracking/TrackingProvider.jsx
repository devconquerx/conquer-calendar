import { createContext, useState, useEffect, useCallback, useMemo } from 'react'
import { generateEventId, getOrCreateEventId, getOrCreateJourneyId, generateScheduleEventId, getOrCreatePrellamadaUuid } from '../../lib/trackingIds'
import { getPixelCookies } from '../../lib/cookies'
import { getUtmParams, getClickIds, buildTrackingPayload } from '../../lib/utmParams'
import { pushToDataLayer } from '../../lib/pixelEvents'

export const TrackingContext = createContext(null)

export default function TrackingProvider({ children }) {
  const [visitId] = useState(() => getOrCreateEventId())
  const [eventId, setEventId] = useState(visitId)
  const [journeyId] = useState(() => getOrCreateJourneyId())
  // uuid de la Prellamada: se reutiliza durante 24h (ver trackingIds.js), para
  // que volver a entrar al embudo caiga en la MISMA Prellamada en vez de crear
  // otra. Es la clave de upsert que viaja al CRM.
  const [prellamadaUuid] = useState(() => getOrCreatePrellamadaUuid())
  const [utmParams] = useState(() => getUtmParams())
  const [clickIds] = useState(() => getClickIds())
  // Consultar la decisión al enviar; ni leer al montar ni conservar valores
  // en memoria después de que se retire el permiso de cookies.
  const leerPixelCookies = getPixelCookies
  useEffect(() => {
    window.cqxIPv6?.(15000)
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
      }),
    [eventId, journeyId, prellamadaUuid, utmParams, clickIds, leerPixelCookies]
  )

  const value = useMemo(
    () => ({
      visitId,
      setEventId,
      eventId,
      journeyId,
      prellamadaUuid,
      utmParams,
      clickIds,
      leerPixelCookies,
      generateNewEventId,
      generateScheduleEventId,
      buildFullPayload,
    }),
    [visitId, eventId, journeyId, prellamadaUuid, utmParams, clickIds, leerPixelCookies, generateNewEventId, buildFullPayload]
  )

  return <TrackingContext.Provider value={value}>{children}</TrackingContext.Provider>
}
