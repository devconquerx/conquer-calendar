import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { buildTrackingPayload } from '../../src/lib/utmParams'
import { getGoogleClickIdsFromCookies, getPixelCookies } from '../../src/lib/cookies'

/* Si la URL del formulario no trae el gclid, el lead lo coge de la cookie del
   Conversion Linker de Google Ads (_gcl_aw / _gcl_gb), quitándole el prefijo
   GCL.<timestamp>. que la API de Google Ads no acepta. */
const borrar = (n) => { document.cookie = `${n}=; max-age=0; path=/` }
const payload = (clickIds) => buildTrackingPayload({ eventId: 'e', journeyId: 'j', utmParams: {}, clickIds, pixelCookies: {} })

describe('gclid desde la cookie de Google Ads', () => {
  beforeEach(() => { window.cqxMarketingPermitido = true })
  afterEach(() => {
    borrar('_gcl_aw')
    borrar('_gcl_gb')
    borrar('_fbp')
    borrar('_fbc')
    delete window.cqxMarketingPermitido
    window.history.replaceState({}, '', '/')
  })

  it('sin permiso no lee cookies existentes ni crea _fbc por un clic en la URL', () => {
    window.cqxMarketingPermitido = false
    document.cookie = '_gcl_aw=GCL.1796220409.COOKIE; path=/'
    document.cookie = '_fbp=fb.1.1.existente; path=/'
    window.history.replaceState({}, '', '/?fbclid=CLIC')
    expect(getPixelCookies()).toEqual({ _fbp: '', _fbc: '', _ttp: '' })
    expect(document.cookie).not.toContain('_fbc=')
    expect(payload({ gclid: 'URL' }).gclid).toBe('URL')
    expect(payload({}).gclid).toBeUndefined()
    window.cqxMarketingPermitido = true
    expect(getPixelCookies()._fbc).toMatch(/\.CLIC$/)
  })

  it('actualiza el FBC de una visita anterior y conserva la fecha del nuevo clic', () => {
    document.cookie = '_fbc=fb.1.1796220409000.anterior; path=/'
    window.history.replaceState({}, '', '/?fbclid=nuevo_Clic-1')
    const nuevo = getPixelCookies()._fbc
    expect(nuevo).toMatch(/^fb\.1\.\d{13}\.nuevo_Clic-1$/)
    expect(document.cookie).toContain(`_fbc=${nuevo}`)
    expect(getPixelCookies()._fbc).toBe(nuevo)
    window.history.replaceState({}, '', '/')
    expect(getPixelCookies()._fbc).toBe(nuevo)
  })

  it('elige el clic correcto entre cookies homónimas sin renovar su fecha', () => {
    window.history.replaceState({}, '', '/landing/?fbclid=actual')
    document.cookie = '_fbc=fb.1.1796220409000.anterior; path=/landing'
    document.cookie = '_fbc=fb.1.1796220509000.actual; path=/'
    try {
      expect(getPixelCookies()._fbc).toBe('fb.1.1796220509000.actual')
    } finally {
      document.cookie = '_fbc=; max-age=0; path=/landing'
    }
  })

  it('sin permiso no reemplaza ni expone la cookie del clic anterior', () => {
    window.cqxMarketingPermitido = false
    document.cookie = '_fbc=fb.1.1796220409000.anterior; path=/'
    window.history.replaceState({}, '', '/?fbclid=nuevo')
    expect(getPixelCookies()._fbc).toBe('')
    expect(document.cookie).toContain('_fbc=fb.1.1796220409000.anterior')
  })

  it('saca el gclid y el gbraid de las cookies', () => {
    document.cookie = '_gcl_aw=GCL.1796220409.Cj0KCQiA_abc-123; path=/'
    document.cookie = '_gcl_gb=GCL.1796220409.0AAAAAB_xyz; path=/'
    expect(getGoogleClickIdsFromCookies()).toEqual({ gclid: 'Cj0KCQiA_abc-123', gbraid: '0AAAAAB_xyz' })
  })

  it('ignora cookies con otro formato', () => {
    document.cookie = '_gcl_aw=basura; path=/'
    expect(getGoogleClickIdsFromCookies()).toEqual({})
  })

  it('sin click id de Google en la URL, el lead lleva el de la cookie', () => {
    document.cookie = '_gcl_aw=GCL.1796220409.DE_LA_COOKIE; path=/'
    expect(payload({ fbclid: 'F1' })).toMatchObject({ gclid: 'DE_LA_COOKIE', fbclid: 'F1' })
  })

  it('si la URL trae gclid, manda el de la URL y no mezcla', () => {
    document.cookie = '_gcl_aw=GCL.1796220409.DE_LA_COOKIE; path=/'
    document.cookie = '_gcl_gb=GCL.1796220409.GB_COOKIE; path=/'
    const p = payload({ gclid: 'DE_LA_URL' })
    expect(p.gclid).toBe('DE_LA_URL')
    expect(p.gbraid).toBeUndefined()
  })

  it('si la URL trae wbraid, no añade el gclid de la cookie', () => {
    document.cookie = '_gcl_aw=GCL.1796220409.DE_LA_COOKIE; path=/'
    expect(payload({ wbraid: 'W1' }).gclid).toBeUndefined()
  })

  it('sin cookie ni URL no inventa nada', () => {
    expect(payload({}).gclid).toBeUndefined()
  })
})
