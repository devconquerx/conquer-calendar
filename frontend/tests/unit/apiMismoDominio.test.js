import { afterEach, describe, expect, it, vi } from 'vitest'

/* El registro del lead sale por el dominio de la página cuando la sirve nuestro
   Django (la plantilla define __CQX_CALENDAR_ORIGIN__), para que el servidor vea
   la IP real del visitante —IPv6 incluida— a través de Cloudflare. Embebido en
   Webflow (sin la variable) sigue yendo al origen del calendario. */
describe('apiUrlMismoDominio', () => {
  afterEach(() => {
    delete window.__CQX_CALENDAR_ORIGIN__
    vi.unstubAllEnvs()
    vi.unstubAllGlobals()
    vi.resetModules()
  })

  it('en una página nuestra (variable vacía) usa la ruta relativa', async () => {
    window.__CQX_CALENDAR_ORIGIN__ = ''
    const { apiUrlMismoDominio } = await import('../../src/lib/apiBase')
    expect(apiUrlMismoDominio('/f/api/lead/')).toBe('/f/api/lead/')
  })

  it('si la plantilla fija un origen, lo respeta', async () => {
    window.__CQX_CALENDAR_ORIGIN__ = 'https://calendar.conquerx.com/'
    const { apiUrlMismoDominio } = await import('../../src/lib/apiBase')
    expect(apiUrlMismoDominio('/f/api/lead/')).toBe('https://calendar.conquerx.com/f/api/lead/')
  })

  it('sin la variable (embebido fuera) cae al comportamiento de siempre', async () => {
    const { apiUrlMismoDominio, apiUrl } = await import('../../src/lib/apiBase')
    expect(apiUrlMismoDominio('/f/api/lead/')).toBe(apiUrl('/f/api/lead/'))
  })

  it('envía Lead y Schedule al dominio del banner aunque el build tenga otro origen', async () => {
    vi.stubEnv('VITE_CALENDAR_ORIGIN', 'https://calendar.conquerx.com')
    window.__CQX_CALENDAR_ORIGIN__ = ''
    const fetch = vi.fn().mockResolvedValue({ json: async () => ({ ok: true }) })
    vi.stubGlobal('fetch', fetch)
    const { registerLead, postReservar } = await import('../../src/api')

    await registerLead({ event_id: 'lead' })
    await postReservar('blocks-latam', { schedule_event_id: 'schedule' })

    expect(fetch.mock.calls.map(([url]) => url)).toEqual([
      '/f/api/lead/',
      '/f/api/blocks-latam/reservar/',
    ])
  })
})
