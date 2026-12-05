import { expect, it } from 'vitest'
import { consumeConfirmedSchedule, prepareConfirmedSchedule } from '../../src/lib/confirmedSchedule'

it('cada confirmación consume únicamente su reserva, una sola vez', () => {
  const a = new URLSearchParams()
  const b = new URLSearchParams()
  prepareConfirmedSchedule(a, 'A')
  prepareConfirmedSchedule(b, 'B')
  localStorage.setItem('cqx_schedule_event_id', 'B')
  expect(consumeConfirmedSchedule(a)).toBe('A')
  expect(consumeConfirmedSchedule(a)).toBeNull()
  expect(consumeConfirmedSchedule(b)).toBe('B')
})

it('una reprogramación o un enlace sin reserva no autoriza el píxel', () => {
  const params = new URLSearchParams('schedule_id=anterior')
  prepareConfirmedSchedule(params, null)
  expect(params.has('schedule_id')).toBe(false)
  expect(consumeConfirmedSchedule('?schedule_id=inventado')).toBeNull()
})
