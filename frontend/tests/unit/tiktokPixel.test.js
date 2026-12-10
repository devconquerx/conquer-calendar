import { afterEach, expect, it, vi } from 'vitest'
import { fireAllLead, fireAllSchedule } from '../../src/lib/pixelEvents'

afterEach(() => {
  vi.useRealTimers()
  delete window.cqxMarketingPermitido
  delete window.cqxPixelSinCookies
  delete window.cqxAuditarConversion
  delete window.dataLayer
  delete window.ttq
  window.history.replaceState({}, '', '/')
})

it('usa el píxel de la escuela y el mismo nombre e ID de Lead y Schedule que la API', async () => {
  window.cqxMarketingPermitido = true
  window.history.replaceState({}, '', '/?ttclid=clic-tiktok')
  const tracker = { identify: vi.fn(), track: vi.fn() }
  window.ttq = { instance: vi.fn(() => tracker) }
  window.cqxAuditarConversion = vi.fn()

  fireAllLead({
    schoolSlug: 'conquer-blocks', eventId: 'lead-tiktok', journeyId: 'viaje-tiktok',
    email: ' ANA@EXAMPLE.INVALID ',
  })
  const reserva = { schoolSlug: 'conquer-blocks', eventId: 'lead-tiktok', scheduleEventId: 'cita-tiktok' }
  await Promise.all([fireAllSchedule(reserva), fireAllSchedule(reserva)])

  expect(window.ttq.instance.mock.calls).toEqual([['CTMK2ORC77U1LI1DFAD0'], ['CTMK2ORC77U1LI1DFAD0']])
  expect(tracker.identify).toHaveBeenCalledWith({ email: 'ana@example.invalid' })
  expect(tracker.track.mock.calls).toEqual([
    ['Lead', {}, { event_id: 'lead-tiktok' }],
    ['Schedule', {}, { event_id: 'cita-tiktok' }],
  ])
  expect(window.cqxAuditarConversion).toHaveBeenCalledWith(
    'conquer-blocks', 'Schedule', 'cita-tiktok', 'tiktok_sdk', { email: undefined },
  )
})

it('espera al GTM diferido una vez y cancela el envío si se retira el permiso', async () => {
  vi.useFakeTimers()
  window.cqxMarketingPermitido = true
  window.history.replaceState({}, '', '/?utm_source=TikTokAds')
  const tracker = { track: vi.fn() }
  const cita = { schoolSlug: 'conquer-finance', scheduleEventId: 'cita-diferida' }
  const pendiente = fireAllSchedule(cita)
  expect(fireAllSchedule(cita)).toBe(pendiente)
  window.ttq = { instance: () => tracker }
  await vi.advanceTimersByTimeAsync(50)
  await pendiente
  expect(tracker.track.mock.calls).toEqual([['Schedule', {}, { event_id: 'cita-diferida' }]])

  delete window.ttq
  const revocada = fireAllSchedule({ ...cita, scheduleEventId: 'cita-revocada' })
  window.ttq = { instance: () => tracker }
  window.cqxMarketingPermitido = false
  await vi.advanceTimersByTimeAsync(50)
  await revocada
  expect(tracker.track).toHaveBeenCalledTimes(1)
})

it('no usa el SDK por un clic vacío, por otro origen, en Legal ni al rechazar', () => {
  window.cqxMarketingPermitido = true
  window.ttq = { instance: vi.fn() }
  window.history.replaceState({}, '', '/?ttclid=&utm_source=MetaAds')
  fireAllSchedule({ schoolSlug: 'conquer-languages', scheduleEventId: 'cita-otro-origen' })
  window.history.replaceState({}, '', '/?ttclid=clic-tiktok')
  fireAllSchedule({ schoolSlug: 'conquer-legal', scheduleEventId: 'cita-legal' })

  window.cqxMarketingPermitido = false
  window.cqxPixelSinCookies = vi.fn()
  fireAllSchedule({ schoolSlug: 'conquer-languages', scheduleEventId: 'cita-no-permiso' })
  expect(window.ttq.instance).not.toHaveBeenCalled()
  expect(window.cqxPixelSinCookies).toHaveBeenCalledWith(expect.objectContaining({
    tiktok: 'CVIQE0JC77U02UO7SEC0', tiktokEvent: 'Schedule', eventId: 'cita-no-permiso',
  }))
})
