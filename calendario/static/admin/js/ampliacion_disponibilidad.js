(function () {
  'use strict'
  function iniciar() {
    var activar = document.getElementById('id_ampliar_disponibilidad')
    var umbral = document.getElementById('id_ampliacion_umbral_slots')
    var dias = document.getElementById('id_ampliacion_dias')
    var fechas = document.getElementById('rango_por_fechas')
    if (!activar || !umbral || !dias) return
    function actualizar() {
      var deshabilitado = !activar.checked || Boolean(fechas && fechas.checked)
      umbral.disabled = deshabilitado
      dias.disabled = deshabilitado
    }
    activar.addEventListener('change', actualizar)
    if (fechas) fechas.addEventListener('change', actualizar)
    actualizar()
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', iniciar)
  } else {
    iniciar()
  }
})()
