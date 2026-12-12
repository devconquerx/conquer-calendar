import { afterEach, expect, it, vi } from 'vitest'
import { fireAllLead, fireAllSchedule } from '../../src/lib/pixelEvents'

afterEach(() => {
  delete window.cqxMarketingPermitido
  delete window.dataLayer
  delete window.gtag
  delete window.cqxPixelSinCookies
  document.head.querySelectorAll('script[src*="googletagmanager.com"]').forEach((script) => script.remove())
  window.history.replaceState({}, '', '/')
})

it('envía lead y cita a las acciones web de Google, sin cookies ni datos del formulario', () => {
  window.cqxMarketingPermitido = false
  window.gtag = vi.fn()
  window.history.replaceState({}, '', '/?email=ana%40example.invalid&gclid=click-url')
  fireAllLead({
    schoolSlug: 'conquer-legal', eventId: 'lead-1', journeyId: 'viaje-1',
    email: 'ana@example.invalid', fbp: 'cookie-previa',
  })
  const cita = { schoolSlug: 'conquer-legal', eventId: 'lead-1', scheduleEventId: 'cita-1' }
  fireAllSchedule(cita)
  fireAllSchedule(cita)

  const eventos = window.gtag.mock.calls.filter(([tipo]) => tipo === 'event')
  expect(eventos).toHaveLength(2)
  expect(eventos[0][2]).toMatchObject({
    send_to: 'AW-18262406754/mj06CLbW98McEOLsmIRE', transaction_id: 'lead-1',
  })
  expect(eventos[1][2]).toMatchObject({
    send_to: 'AW-18262406754/Zw1RCLzW98McEOLsmIRE', transaction_id: 'cita-1',
  })
  expect(JSON.stringify(eventos)).toContain('gclid=click-url')
  expect(JSON.stringify(eventos)).not.toMatch(/example\.invalid|cookie-previa/)
  expect(window.dataLayer).toEqual([])
  expect(document.head.querySelectorAll('script[src*="googletagmanager.com"]')).toHaveLength(1)
})

it('con cookies autorizadas conserva el evento del contenedor por escuela', () => {
  window.cqxMarketingPermitido = true
  fireAllLead({ schoolSlug: 'conquer-blocks', eventId: 'lead-2', journeyId: 'viaje-2', fbp: 'cookie' })
  expect(window.dataLayer).toEqual([expect.objectContaining({
    event: 'form_submit_lead', event_id: 'lead-2', fbp: 'cookie',
  })])
})

it('sin cookies usa el mismo ID para Meta y TikTok cuando corresponde por origen', () => {
  window.cqxMarketingPermitido = false
  window.cqxPixelSinCookies = vi.fn()
  window.history.replaceState({}, '', '/clase-online-gratuita-eu?ttclid=clic-tiktok')
  fireAllLead({
    schoolSlug: 'conquer-blocks', eventId: 'lead-3', journeyId: 'viaje-3', email: 'ana@example.invalid',
  })
  expect(window.cqxPixelSinCookies).toHaveBeenLastCalledWith({
    escuela: 'conquerblocks',
    meta: '921361326426436', tiktok: 'CTMK2ORC77U1LI1DFAD0', metaEvent: 'Lead',
    tiktokEvent: 'Lead', eventId: 'lead-3', email: 'ana@example.invalid', metaValue: 1,
  })

  window.history.replaceState({}, '', '/confirmacion-llamada')
  fireAllSchedule({ schoolSlug: 'conquer-blocks', eventId: 'lead-3', scheduleEventId: 'cita-3' })
  expect(window.cqxPixelSinCookies).toHaveBeenLastCalledWith(expect.objectContaining({
    meta: '921361326426436', tiktok: undefined, metaEvent: 'Schedule', eventId: 'cita-3',
  }))
})
