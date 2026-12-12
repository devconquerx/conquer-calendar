import { getPixelIds } from './pixelConfig'

// Misma tabla que CONVERSION_VALUES en leads/services/utils.py. Para reservas
// nativas manda el valor calculado por Django a partir del lead enlazado.
export function metaValue(region, schedule = false) {
  const code = String(region || '').toLowerCase().split('-').find(p => ['eu', 'us', 'usa', 'latam'].includes(p))
  const lead = { eu: 10, us: 5, usa: 5 }[code] || 1
  return schedule ? lead * 10 : lead
}

const pending = new Map()
const sent = new Set()

// GTM sigue decidiendo en qué páginas y para qué eventos se dispara la etiqueta.
// Cada disparo consume su propio contacto, incluso si GTM se cargó tarde.
export function prepareMeta({ schoolSlug, event, id, journeyId, email, phone, name, value }) {
  const pixel = getPixelIds(schoolSlug)?.meta
  if (!pixel || !id || window.cqxMarketingPermitido !== true) return
  const key = `${pixel}:${event}:${id}`
  if (sent.has(key)) return
  const match = {}
  if (journeyId) match.external_id = journeyId
  if (email?.trim()) match.em = email.trim().toLowerCase()
  if (name?.trim()) match.fn = name.trim().split(/\s+/)[0].toLowerCase()
  if (phone?.replace(/\D/g, '')) match.ph = phone.replace(/\D/g, '')
  pending.set(key, { pixel, event, id, value, match })
  window.cqxMetaConversion = triggerMeta
}

function triggerMeta(pixel, event, id) {
  if (window.cqxMarketingPermitido !== true) return
  const prefix = `${pixel}:${event}:`
  const key = id ? prefix + id : Array.from(pending.keys()).find(k => k.startsWith(prefix))
  const data = pending.get(key)
  if (!data) return
  pending.delete(key)
  sent.add(key)
  send(data, 0)
}

function send(data, attempt) {
  if (window.cqxMarketingPermitido !== true) return
  const { pixel, event, id, match, value } = data
  const fbq = window.fbq
  let state
  try {
    state = fbq?.getState?.()?.pixels?.find(p => p.id === pixel)
  } catch { /* Si el SDK cambia, conservar el track normal. */ }
  // Hasta descargar la configuración, fbq encola el evento y leería el
  // contacto después de restaurarlo. Es habitual al abrir la confirmación.
  const configs = fbq?.instance?.configsLoaded
  if ((!state || (configs && !configs[pixel])) && attempt < 80) {
    setTimeout(() => send(data, attempt + 1), 25)
    return
  }
  if (typeof fbq !== 'function') return
  // El SDK ignora otro init si PageView ya aportó external_id. Solo durante
  // trackSingle se expone el contacto actual al normalizador/hash del SDK.
  const previous = state?.userData
  try {
    if (state) state.userData = match
  } catch { state = null }
  try {
    fbq('trackSingle', pixel, event, { value, currency: 'EUR' }, { eventID: id })
  } finally {
    if (state) state.userData = previous
  }
}
