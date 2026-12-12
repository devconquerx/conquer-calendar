import { expect, test } from '@playwright/test'
import { enviarLanding, simularBackend, urlEtapa } from './helpers'

test('atrás y recarga mantienen el ID por contacto entre API, píxel y siguiente etapa', async ({ page }) => {
  const { leads } = await simularBackend(page)
  await page.addInitScript(() => { window.cqxMarketingPermitido = true })
  await page.goto(urlEtapa({}))
  const enviar = async (email) => {
    await enviarLanding(page, { email })
    await expect(page).toHaveURL(/event_id=/)
    const id = new URL(page.url()).searchParams.get('event_id')
    expect(leads.at(-1).event_id).toBe(id)
    return id
  }
  const a = await enviar('uno@example.com')
  await page.goBack()
  const b = await enviar('dos@example.com')
  expect(a).not.toBe(b)
  const eventos = () => page.evaluate(() => (window.dataLayer || []).filter(e => e.event === 'form_submit_lead').map(e => e.event_id))
  expect(await eventos()).toEqual([a, b])
  await page.goBack()
  await page.reload()
  expect(await enviar('uno@example.com')).toBe(a)
  expect(await eventos()).toEqual([])
})
