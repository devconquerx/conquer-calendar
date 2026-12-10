/**
 * Cookie reading utilities for pixel tracking.
 */

export function readCookie(name) {
  if (typeof document === 'undefined') return ''
  const match = document.cookie.match(new RegExp('(?:^|;\\s*)' + name + '=([^;]*)'))
  return match ? decodeURIComponent(match[1]) : ''
}

/**
 * Get Meta and TikTok pixel cookies.
 * _fbc: reads cookie, fallback builds from fbclid URL param (for in-app browsers).
 * _fbp: reads Meta Pixel browser cookie.
 * _ttp: reads TikTok Pixel browser cookie.
 */
export function getPixelCookies() {
  if (typeof window === 'undefined' || window.cqxMarketingPermitido !== true) {
    return { _fbc: '', _fbp: '', _ttp: '' }
  }
  const _fbp = readCookie('_fbp')

  let _fbc = readCookie('_fbc')
  if (!_fbc) {
    const fbclid = new URLSearchParams(window.location.search).get('fbclid')
    if (fbclid) {
      _fbc = `fb.1.${Date.now()}.${fbclid}`
      document.cookie = `_fbc=${_fbc}; max-age=${7 * 24 * 3600}; path=/; SameSite=Lax`
    }
  }

  const _ttp = readCookie('_ttp')

  return { _fbc, _fbp, _ttp }
}

/**
 * Click ids de Google Ads guardados en las cookies del Conversion Linker.
 *
 * Respaldo para cuando la URL del formulario ya no trae el gclid (el visitante
 * navegó desde la página a la que llegó, o vuelve días después del clic): la
 * etiqueta Conversion Linker de GTM lo guarda en `_gcl_aw` (gclid) y `_gcl_gb`
 * (gbraid) con el formato `GCL.<timestamp>.<id>`. La API de Google Ads no
 * acepta la cookie entera, solo el id que va después del segundo punto.
 */
export function getGoogleClickIdsFromCookies() {
  if (typeof window === 'undefined' || window.cqxMarketingPermitido !== true) return {}
  const extraer = (valor) => {
    const partes = (valor || '').split('.')
    return partes.length >= 3 && partes[0] === 'GCL' ? partes.slice(2).join('.') : ''
  }
  const result = {}
  const gclid = extraer(readCookie('_gcl_aw'))
  if (gclid) result.gclid = gclid
  const gbraid = extraer(readCookie('_gcl_gb'))
  if (gbraid) result.gbraid = gbraid
  return result
}
