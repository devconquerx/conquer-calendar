import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import LandingForm from '../../src/components/landing/LandingForm'
import { registerLead } from '../../src/api'
import { getTheme } from '../../src/themes'
import { renderConFunnel } from './helpers'

vi.mock('../../src/api', () => ({ registerLead: vi.fn() }))
vi.mock('../../src/lib/pixelEvents', () => ({ fireAllLead: vi.fn(), pushToDataLayer: vi.fn() }))

const CONFIG = { landing: { title: 't', bullets: ['a'], buttonText: 'Ver vídeo gratis' } }

function temaDePagina(escuela) {
  const base = getTheme(escuela)
  return !base.paperboard && base.landingVariant === 'paperboard'
    ? { ...base, ...base.landingPaper, paperboard: true, hexboard: false }
    : base
}

function montar(opts = {}) {
  const escuela = opts.escuela || 'conquer-blocks'
  // `landing` permite simular las banderas que en producción vienen de la
  // config del funnel en BD (hoy: `whatsappOptin` en las dos landings de EU).
  const config = opts.landing
    ? { ...CONFIG, landing: { ...CONFIG.landing, ...opts.landing } }
    : CONFIG
  return renderConFunnel(
    <LandingForm program="fullstack" region={opts.region || 'latam'} formConfig={config}
                 school={{ slug: escuela }} funnelSlug={opts.slug || 'blocks-latam'}
                 themeOverride={temaDePagina(escuela)} />,
    { escuela, ...opts }
  )
}

/* jsdom no dispara el submit de forma fiable al pulsar el botón, así que los
   tests envían el <form> directamente: es el mismo camino que recorre el
   navegador (onSubmit → validate → registerLead). */
const enviarForm = (container) => fireEvent.submit(container.querySelector('form'))

async function enviar(container, { nombre = 'Ana', email = 'ana@ejemplo.com' } = {}) {
  fireEvent.change(screen.getByPlaceholderText(/nombre/i), { target: { value: nombre } })
  fireEvent.change(screen.getByPlaceholderText(/email/i), { target: { value: email } })
  enviarForm(container)
  await waitFor(() => expect(registerLead).toHaveBeenCalled())
  return registerLead.mock.calls.at(-1)[0]
}

describe('formulario de la landing', () => {
  /* El píxel de Meta pone `_fbp` cuando GTM carga, que es después de montar
     (GTM va diferido). Si el formulario lo leyera al montar, un visitante nuevo
     lo mandaría siempre vacío. Tiene que leerlo al enviar. */
  it('manda el _fbp que el píxel puso después de montar', async () => {
    window.cqxMarketingPermitido = true
    document.cookie = '_fbp=; max-age=0; path=/'
    const { container } = montar()
    document.cookie = '_fbp=fb.1.1700000000000.123456789; path=/'
    try {
      expect((await enviar(container))._fbp).toBe('fb.1.1700000000000.123456789')
    } finally {
      document.cookie = '_fbp=; max-age=0; path=/'
      delete window.cqxMarketingPermitido
    }
  })

  it('manda la variante del test de fondo como utm_form_variant', async () => {
    const { container } = montar({ slug: 'languages-latam', escuela: 'conquer-languages', storageKey: 'form_variant_cl_latam', variante: '64' })
    expect((await enviar(container)).utm_form_variant).toBe('64')
  })

  /* Tests cerrados el 07/10/2026 con la rama B fija: ya no mandan código, ni
     siquiera a quien tenga guardada la rama perdedora de cuando corrían. */
  for (const c of [
    { slug: 'blocks-latam', storageKey: 'form_variant_cb_latam', variante: '57' },
    { slug: 'finance-latam', escuela: 'conquer-finance', storageKey: 'form_variant_cf_latam', variante: '61' },
    // Finance EU (56) usa el mismo camino; aquí no se envía porque su teléfono
    // obligatorio depende del país que resuelve la geo (asíncrona) y el test
    // salía intermitente. Su ganador lo fija formVariant.test.js.
    { slug: 'blocks-eu', region: 'eu', storageKey: 'form_variant_cb_eu_fondo', variante: '70' },
  ])
    it(`${c.slug}: test cerrado, no manda utm_form_variant`, async () => {
      const { container } = montar(c)
      expect('utm_form_variant' in (await enviar(container))).toBe(false)
    })

  it('no manda utm_form_variant en un funnel sin experimento', async () => {
    // languages-ge no participa en ningún A/B (las tres regiones grandes sí).
    const { container } = montar({ slug: 'languages-ge', escuela: 'conquer-languages', region: 'ge' })
    expect('utm_form_variant' in (await enviar(container))).toBe(false)
  })

  /* A/B de la VSL de Legal EU-2: la rama se sortea al entrar a la landing (el
     vídeo es lo que cambia, así que tiene que estar decidida antes), pero NO
     viaja en el Lead: su sitio es la prellamada. */
  it('legal-eu-2: sortea la VSL en la landing y no la manda en el lead', async () => {
    const { container } = montar({ slug: 'legal-eu-2', escuela: 'conquer-legal', region: 'eu' })
    await waitFor(() => expect(['17', '18']).toContain(localStorage.getItem('form_variant_video_cg_eu_2')))
    expect('utm_form_variant' in (await enviar(container))).toBe(false)
  })

  it('legal-eu-2: respeta la rama que el visitante ya tenía', async () => {
    montar({ slug: 'legal-eu-2', escuela: 'conquer-legal', region: 'eu', storageKey: 'form_variant_video_cg_eu_2', variante: '18' })
    await waitFor(() => expect(localStorage.getItem('form_variant_video_cg_eu_2')).toBe('18'))
  })

  it('legal-eu (el original) no entra en el sorteo de la VSL', async () => {
    montar({ slug: 'legal-eu', escuela: 'conquer-legal', region: 'eu' })
    await new Promise((r) => setTimeout(r, 0))
    expect(Object.keys(localStorage).filter((k) => k.startsWith('form_variant_video'))).toHaveLength(0)
  })

  it('manda el prefijo del pais detectado aunque el lead no deje telefono', async () => {
    // El CRM recibia este campo siempre relleno. El funnel viejo lo lograba
    // metiendo un '+34' fijo; aqui va el prefijo real del pais del visitante.
    const { container } = montar({ slug: 'blocks-latam' })
    const body = await enviar(container)
    expect('lead_phone' in body).toBe(false)
    expect(body.lead_phone_prefix).toMatch(/^\+\d+$/)
  })

  it('el honeypot de apellido pide el autofill del navegador (family-name)', async () => {
    // Con autocomplete="off" el navegador no lo rellenaba y last_name llegaba
    // siempre vacio al CRM.
    const { container } = montar({ slug: 'blocks-latam' })
    const hp = container.querySelector('input[name="last_name"]')
    expect(hp).toBeTruthy()
    expect(hp.getAttribute('autocomplete')).toBe('family-name')
  })

  it('NO manda la variante del vídeo en el lead: esa va en la prellamada', async () => {
    const { container } = montar({ slug: 'languages-latam', escuela: 'conquer-languages', storageKey: 'form_variant_video_cl_latam', variante: '12' })
    const body = await enviar(container)
    // Manda la del test de la landing (63/64), nunca el código del vídeo.
    expect(['63', '64']).toContain(body.utm_form_variant)
  })

  it('incluye escuela, funnel, consentimiento y el email normalizado', async () => {
    const { container } = montar({ slug: 'blocks-latam' })
    const body = await enviar(container, { email: '  ANA@Ejemplo.COM ' })
    expect(body).toMatchObject({ escuela: 'conquer-blocks', funnel: 'blocks-latam', email: 'ana@ejemplo.com' })
    expect(body.conditions).toMatch(/^Acepta las políticas: /)
  })

  it('exige nombre y correo antes de registrar nada', async () => {
    const { container } = montar({ slug: 'blocks-latam' })
    enviarForm(container)
    await waitFor(() => expect(screen.getAllByText(/obligatorio/i).length).toBeGreaterThan(0))
    expect(registerLead).not.toHaveBeenCalled()
  })

  it('avisa de un correo mal escrito', async () => {
    const { container } = montar({ slug: 'blocks-latam' })
    fireEvent.change(screen.getByPlaceholderText(/nombre/i), { target: { value: 'Ana' } })
    fireEvent.change(screen.getByPlaceholderText(/email/i), { target: { value: 'ana@' } })
    enviarForm(container)
    await waitFor(() => expect(screen.getByText(/no valido|no válido/i)).toBeInTheDocument())
    expect(registerLead).not.toHaveBeenCalled()
  })
})

/* Los A/B de teléfono/WhatsApp llevan meses vivos en EU: estos tests fijan su
   comportamiento para que un cambio en el registro de experimentos no los
   altere sin que nos enteremos. */
it('solo pide recuperar el email si la persona marca la casilla', async () => {
  const { container } = montar()
  const alta = screen.getByRole('checkbox', { name: /suscripción estaba inactiva/ })
  expect(alta).not.toBeChecked()
  fireEvent.click(alta)
  expect((await enviar(container)).alta_email).toBe('reactivar-v1')
})

it('no infiere reactivación de la aceptación de políticas', async () => {
  const { container } = montar()
  expect((await enviar(container)).alta_email).toBeNull()
})

describe('A/B de teléfono/WhatsApp (EU)', () => {
  /* Se busca el checkbox real, no el texto: el aviso legal de Finance también
     menciona WhatsApp en las DOS variantes y haría ambigua la búsqueda. */
  const hayCheckbox = (container) => !!container.querySelector('input[type="checkbox"]:not([name="reactivar_email"])')

  /* El honeypot es un input[type=tel] dentro de un contenedor aria-hidden
     colocado a -10000px, así que «pedir el teléfono» = tener un tel FUERA de
     esa caja. */
  const telefonoVisible = (container) => [...container.querySelectorAll('input[type="tel"]')]
    .some((i) => !i.closest('[aria-hidden="true"]'))

  /* Blocks EU ya NO prueba el checkbox: ganó la rama que lo lleva y quedó fija
     por config (`landing.whatsappOptin`, migración 0027), así que sale en las
     DOS ramas del test de fondo que corre ahora en su lugar. */
  for (const [rama, variante] of [['control', '69'], ['fondo blanco', '70']])
    it(`Blocks EU (${rama}): el checkbox sale igual, ya no depende de la variante`, () => {
      const { container } = montar({
        slug: 'blocks-eu', region: 'eu',
        storageKey: 'form_variant_cb_eu_fondo', variante,
        landing: { whatsappOptin: true },
      })
      expect(hayCheckbox(container)).toBe(true)
      expect(screen.getByText(/repetición por WhatsApp/i)).toBeInTheDocument()
    })

  /* US estrena el 14/09/2026 su propio A/B de captura de teléfono: control sin
     pedirlo (solo honeypot) frente a la rama con el checkbox de WhatsApp. Es el
     mismo mecanismo que corrió en EU, con códigos propios. */
  for (const c of [
    { marca: 'Blocks US', slug: 'blocks-us', escuela: 'conquer-blocks', storageKey: 'form_variant_cb_us_tel', sinTelefono: '73', conCheckbox: '74' },
    { marca: 'Languages US', slug: 'languages-us', escuela: 'conquer-languages', storageKey: 'form_variant_cl_us_tel', sinTelefono: '75', conCheckbox: '76' },
  ]) {
    it(`${c.marca} ${c.sinTelefono} (control): no se pide el teléfono`, () => {
      const { container } = montar({ slug: c.slug, escuela: c.escuela, region: 'us', storageKey: c.storageKey, variante: c.sinTelefono })
      expect(hayCheckbox(container)).toBe(false)
      // El honeypot sí existe (capta el autofill del navegador), pero va
      // escondido fuera de pantalla: lo que no debe haber es un campo visible.
      expect(telefonoVisible(container)).toBe(false)
    })

    it(`${c.marca} ${c.conCheckbox} (test): sale el checkbox de WhatsApp`, () => {
      const { container } = montar({ slug: c.slug, escuela: c.escuela, region: 'us', storageKey: c.storageKey, variante: c.conCheckbox })
      expect(hayCheckbox(container)).toBe(true)
      expect(screen.getByText(/repetición por WhatsApp/i)).toBeInTheDocument()
    })

    it(`${c.marca}: la variante viaja en el lead`, async () => {
      const { container } = montar({ slug: c.slug, escuela: c.escuela, region: 'us', storageKey: c.storageKey, variante: c.conCheckbox })
      expect((await enviar(container)).utm_form_variant).toBe(c.conCheckbox)
    })
  }

  it('Blocks EU sin la bandera de config se queda sin checkbox', () => {
    // Fija que el checkbox depende SOLO de la config: si la migración no llega
    // a una fila, la landing pierde el check y hay que enterarse.
    const { container } = montar({ slug: 'blocks-eu', region: 'eu', storageKey: 'form_variant_cb_eu_fondo', variante: '70' })
    expect(hayCheckbox(container)).toBe(false)
  })

  it('Finance EU: ganó el 56, teléfono siempre visible y obligatorio para todos', async () => {
    // Aunque tenga guardada la rama perdedora (55, checkbox) de cuando corría.
    const { container } = montar({ slug: 'finance-eu', escuela: 'conquer-finance', region: 'eu', storageKey: 'form_variant_cf', variante: '55' })
    expect(hayCheckbox(container)).toBe(false)
    expect(screen.getByPlaceholderText(/número de whatsapp \*/i)).toBeInTheDocument()
    fireEvent.change(screen.getByPlaceholderText(/nombre/i), { target: { value: 'Ana' } })
    fireEvent.change(screen.getByPlaceholderText(/email/i), { target: { value: 'ana@ejemplo.com' } })
    enviarForm(container)
    await waitFor(() => expect(screen.getByText(/ingresa tu número de whatsapp/i)).toBeInTheDocument())
    expect(registerLead).not.toHaveBeenCalled()
  })

  /* Conquer AI no corre ningún A/B: pide el teléfono siempre y obligatorio, sin
     checkbox, fijo por config (`landing.phoneRequired`, migración 0032). Su
     landing clonó de Blocks EU la bandera `whatsappOptin`, que la migración
     quita; estos tests fijan que el campo no dependa de ninguna variante. */
  it('Conquer AI: teléfono visible y obligatorio, sin checkbox', async () => {
    const { container } = montar({
      slug: 'ai-eu', region: 'eu', landing: { phoneRequired: true },
    })
    expect(hayCheckbox(container)).toBe(false)
    expect(telefonoVisible(container)).toBe(true)
    expect(screen.getByPlaceholderText(/número de whatsapp \*/i)).toBeInTheDocument()

    fireEvent.change(screen.getByPlaceholderText(/nombre/i), { target: { value: 'Ana' } })
    fireEvent.change(screen.getByPlaceholderText(/email/i), { target: { value: 'ana@ejemplo.com' } })
    enviarForm(container)
    await waitFor(() => expect(screen.getByText(/ingresa tu número de whatsapp/i)).toBeInTheDocument())
    expect(registerLead).not.toHaveBeenCalled()
  })

  it('el teléfono obligatorio manda sobre el checkbox de la config', () => {
    // Si una fila conserva las dos banderas (la migración se aplica sobre una
    // config clonada), no puede salir el check: no hay nada que revelar.
    const { container } = montar({
      slug: 'ai-eu', region: 'eu', landing: { phoneRequired: true, whatsappOptin: true },
    })
    expect(hayCheckbox(container)).toBe(false)
    expect(telefonoVisible(container)).toBe(true)
  })

  it('Blocks LATAM no hereda el checkbox de EU', () => {
    const { container } = montar({ slug: 'blocks-latam', storageKey: 'form_variant_cb_latam', variante: '58' })
    expect(hayCheckbox(container)).toBe(false)
  })
})
