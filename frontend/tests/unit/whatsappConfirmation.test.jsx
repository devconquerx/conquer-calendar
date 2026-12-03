import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import WhatsappConfirmation, {
  isWhatsappRequested,
  REDIRECCION_MS,
  whatsappBrand,
  WHATSAPP_URL,
} from '../../src/components/WhatsappConfirmation'

describe('confirmación por WhatsApp (closers sin setter)', () => {
  it('solo se activa con ?confirmar=whatsapp', () => {
    expect(isWhatsappRequested('?event_id=1&confirmar=whatsapp')).toBe(true)
    expect(isWhatsappRequested('?event_id=1')).toBe(false)
    expect(isWhatsappRequested('')).toBe(false)
    expect(isWhatsappRequested(undefined)).toBe(false)
  })

  it('existe para Blocks, Finance y Languages, no para el resto', () => {
    expect(whatsappBrand('conquerblocks')).toBeTruthy()
    expect(whatsappBrand('conquerfinance')).toBeTruthy()
    expect(whatsappBrand('conquerlanguages')).toBeTruthy()
    expect(whatsappBrand('conquerlegal')).toBeNull()
  })

  it('lleva al canal de WhatsApp de Respond.io', () => {
    expect(WHATSAPP_URL).toBe('https://wa.me/34602407862?text=CONFIRMO')
  })
})

describe('vista previa', () => {
  it('solo con ?vista_previa=1', async () => {
    const { isVistaPrevia } = await import('../../src/components/WhatsappConfirmation')
    expect(isVistaPrevia('?confirmar=whatsapp&vista_previa=1')).toBe(true)
    expect(isVistaPrevia('?confirmar=whatsapp')).toBe(false)
  })
})

describe('redirección a WhatsApp al minuto', () => {
  const tema = { id: 'conquerblocks' }
  let assign

  beforeEach(() => {
    vi.useFakeTimers()
    assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })
  })

  afterEach(() => {
    cleanup()
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('si no pulsa el botón, al minuto le lleva a WhatsApp', () => {
    render(<WhatsappConfirmation theme={tema} />)
    vi.advanceTimersByTime(REDIRECCION_MS - 1)
    expect(assign).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(assign).toHaveBeenCalledWith(WHATSAPP_URL)
  })

  it('si ya pulsó el botón, no redirige', () => {
    render(<WhatsappConfirmation theme={tema} />)
    fireEvent.click(screen.getByRole('link'))
    vi.advanceTimersByTime(REDIRECCION_MS)
    expect(assign).not.toHaveBeenCalled()
  })

  it('en la vista previa no redirige', () => {
    render(<WhatsappConfirmation theme={tema} redirigir={false} />)
    vi.advanceTimersByTime(REDIRECCION_MS)
    expect(assign).not.toHaveBeenCalled()
  })
})
