// Una autorización por confirmación, aislada de las demás pestañas. El ID en
// la URL solo identifica el intento: por sí solo no autoriza una conversión.
export function prepareConfirmedSchedule(params, id, value) {
  params.delete('schedule_id')
  if (!id) return
  try {
    if (localStorage.getItem(`cqx_sent_schedule:${id}`)) return
    sessionStorage.setItem(`cqx_pending_schedule:${id}`, String(value || 1))
    params.set('schedule_id', id)
  } catch {
    // Sin almacenamiento no se puede distinguir una recarga de una conversión.
  }
}

export function consumeConfirmedSchedule(search, details = {}) {
  const id = new URLSearchParams(search).get('schedule_id')
  if (!id) return null
  try {
    const key = `cqx_pending_schedule:${id}`
    const value = Number(sessionStorage.getItem(key))
    if (!value) return null
    if ([10, 50, 100].includes(value)) details.value = value
    sessionStorage.removeItem(key)
    if (localStorage.getItem(`cqx_sent_schedule:${id}`)) return null
    localStorage.setItem(`cqx_sent_schedule:${id}`, '1')
    return id
  } catch {
    return null
  }
}
