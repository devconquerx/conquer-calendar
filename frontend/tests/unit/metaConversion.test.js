import { afterEach, expect, it, vi } from 'vitest'
import { fireAllLead, fireAllSchedule } from '../../src/lib/pixelEvents'
import { leadEventId } from '../../src/lib/trackingIds'
import { prepareConfirmedSchedule, consumeConfirmedSchedule } from '../../src/lib/confirmedSchedule'

afterEach(() => {
  vi.useRealTimers()
  history.replaceState(null, '')
  sessionStorage.clear()
  localStorage.clear()
  for (const key of ['fbq', 'cqxMetaConversion', 'cqxMarketingPermitido', 'dataLayer']) delete window[key]
})

it('distingue contactos al volver atrás y reutiliza el ID al reintentar o recargar', async () => {
  const school = 'conquer-finance'
  const a = await leadEventId('inicio', school, ' ANA@example.invalid ')
  const b = await leadEventId('inicio', school, 'otra@example.invalid')
  expect(a).not.toBe(b)
  expect(await leadEventId('recarga', school, 'ana@example.invalid')).toBe(a)
  window.cqxMarketingPermitido = true
  for (const eventId of [a, b, a]) fireAllLead({ schoolSlug: school, journeyId: 'viaje', eventId })
  expect(window.dataLayer.map(e => e.event_id)).toEqual([a, b])
})

it('aísla los datos de cada contacto y conserva el PageView sin un segundo init', () => {
  window.cqxMarketingPermitido = true
  const id = '921361326426436'
  const state = { id, userData: { external_id: 'original' } }
  const events = []
  window.fbq = (...args) => events.push([...args, state.userData])
  window.fbq.getState = () => ({ pixels: [state] })
  const base = { schoolSlug: 'conquer-blocks', journeyId: 'viaje' }
  fireAllLead({ ...base, eventId: 'a', region: 'cb-eu-2', name: 'Ana P', phone: '+34 600', email: 'a@example.invalid' })
  fireAllLead({ ...base, eventId: 'b', region: 'us', email: 'b@example.invalid' })
  window.cqxMetaConversion(id, 'Lead')
  window.cqxMetaConversion(id, 'Lead')
  const params = new URLSearchParams()
  prepareConfirmedSchedule(params, 'reserva', 100)
  const details = {}
  const scheduleEventId = consumeConfirmedSchedule(params, details)
  fireAllSchedule({ ...base, ...details, scheduleEventId, email: 'b@example.invalid' })
  window.cqxMetaConversion(id, 'Schedule', scheduleEventId)
  window.cqxMetaConversion(id, 'Schedule', scheduleEventId)
  expect(events).toEqual([
    ['trackSingle', id, 'Lead', { value: 10, currency: 'EUR' }, { eventID: 'a' }, { em: 'a@example.invalid', fn: 'ana', ph: '34600', external_id: 'viaje' }],
    ['trackSingle', id, 'Lead', { value: 5, currency: 'EUR' }, { eventID: 'b' }, { em: 'b@example.invalid', external_id: 'viaje' }],
    ['trackSingle', id, 'Schedule', { value: 100, currency: 'EUR' }, { eventID: 'reserva' }, { em: 'b@example.invalid', external_id: 'viaje' }],
  ])
  expect(state.userData).toEqual({ external_id: 'original' })
})

it('cancela el envío diferido al revocar el permiso', () => {
  vi.useFakeTimers()
  window.cqxMarketingPermitido = true
  fireAllLead({ schoolSlug: 'conquer-legal', eventId: 'cancelado', region: 'eu' })
  window.cqxMetaConversion('2428151880928158', 'Lead')
  window.cqxMarketingPermitido = false
  window.fbq = vi.fn()
  vi.runAllTimers()
  expect(window.fbq).not.toHaveBeenCalled()
})
