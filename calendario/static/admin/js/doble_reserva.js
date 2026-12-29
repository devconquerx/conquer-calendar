(function () {
  'use strict'
  document.addEventListener('DOMContentLoaded', function () {
    var doble = document.getElementById('id_permite_doble_reserva')
    var reglas = document.getElementById('id_gcal_palabras_ignorar')
    if (!doble || !reglas) return
    function actualizar() {
      reglas.disabled = doble.checked
    }
    doble.addEventListener('change', actualizar)
    actualizar()
  })
})()
