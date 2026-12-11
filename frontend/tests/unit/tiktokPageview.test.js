import { readFileSync } from 'node:fs'
import { expect, it, vi } from 'vitest'

const transporte = readFileSync(
  '../calendario/static/js/pixel-sin-cookies.js', 'utf8',
)
const pixel = 'CTMK2ORC77U1LI1DFAD0'

function cargarTransporte(permiso, pixelConfigurado = pixel, enviarVista = () => Promise.resolve({ type: 'opaque' })) {
  const navegador = {
    cqxMarketingPermitido: permiso,
    document: {
      currentScript: { dataset: { cqxTiktokPageview: pixelConfigurado, cqxEscuela: 'conquer-blocks' } },
      getElementById: () => null,
    },
    fetch: vi.fn((url) => url.includes('analytics.tiktok.com') ? enviarVista() : Promise.resolve()),
    crypto: { randomUUID: () => '0f696ab3-39c7-41d7-b8e9-122dc6b27bf9' },
    location: { href: 'https://www.conquerblocks.com/landing?ttclid=clic&email=privado%40example.invalid' },
  }
  new Function('window', transporte)(navegador)
  return navegador
}

it('envía una vista de TikTok sin cookies ni SDK y conserva el clic sin exponer otros parámetros', () => {
  const navegador = cargarTransporte(false)
  navegador.cqxPageViewTikTokSinCookies(pixel, 'conquer-blocks')
  const peticiones = navegador.fetch.mock.calls.filter(([url]) => url.includes('analytics.tiktok.com'))
  expect(peticiones).toHaveLength(1)
  const [, opciones] = peticiones[0]
  expect(opciones).toMatchObject({ credentials: 'omit', referrerPolicy: 'no-referrer', keepalive: true })
  expect(JSON.parse(opciones.body)).toMatchObject({
    event: 'Pageview',
    event_id: '0f696ab3-39c7-41d7-b8e9-122dc6b27bf9',
    context: {
      pixel: { code: pixel },
      page: { url: 'https://www.conquerblocks.com/landing?ttclid=clic' },
      ad: { callback: expect.stringMatching(/^clic\.\d+$/) },
    },
  })
  expect(opciones.body).not.toContain('privado')
})

it.each([
  ['falla', () => Promise.reject(new TypeError('Petición bloqueada'))],
  ['está pendiente', () => new Promise(() => {})],
  ['tiene respuesta opaca', () => Promise.resolve({ type: 'opaque', status: 0 })],
])('si el envío sin cookies %s, conserva la primera vista del SDK con el mismo ID', async (_, enviarVista) => {
  const navegador = cargarTransporte(false, pixel, enviarVista)
  const [, opciones] = navegador.fetch.mock.calls.find(([url]) => url.includes('analytics.tiktok.com'))
  const { event_id } = JSON.parse(opciones.body)
  await Promise.resolve()
  navegador.cqxMarketingPermitido = true
  const cola = navegador.ttq
  cola._i = { [pixel]: [] }
  cola.push(['track', 'Lead'])
  cola.push(['page'])
  cola.push(['page'])
  expect([...cola]).toEqual([
    ['track', 'Lead'],
    ['track', 'Pageview', {}, { event_id }],
    ['page'],
  ])
  expect(cola.push).toBe(Array.prototype.push)
})

it('con permiso previo o sin un destino deja intacto el flujo del SDK', () => {
  for (const [permiso, destino] of [[true, pixel], [false, '']]) {
    const navegador = cargarTransporte(permiso, destino)
    expect(navegador.fetch).not.toHaveBeenCalled()
    expect(navegador.ttq).toBeUndefined()
  }
})
