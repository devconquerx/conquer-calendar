# Reservas desde ElevenLabs

## Activación en el servidor

Configurar en el entorno del servicio Django:

```dotenv
BOOKING_API_KEY=<secreto-aleatorio-de-alta-entropia>
```

La clave debe generarse y compartirse por un canal seguro; no incluirla en Git,
documentación, prompts ni conversaciones. No reutilizar claves de otros servicios.
Sin clave la API devuelve 503. La clave autoriza reservas en todos los eventos
públicos admitidos por esta ruta; no hay una lista que mantener por evento.
Solo admite eventos públicos, activos y con organizador principal activo.
No requiere migraciones. Aplicar los cambios del entorno al desplegar.
Configurar límites de peticiones en el proxy/WAF antes de exponer la integración
y evitar registrar el cuerpo o la cabecera Authorization.

## URL del evento y zona horaria

Para una URL pública:

```text
https://calendar.conquerx.com/e/sesion-de-consultoria-conquer-blocks-eu-3/?tz=America%2FCaracas
```

La herramienta de consulta utiliza:

```text
GET https://calendar.conquerx.com/e/sesion-de-consultoria-conquer-blocks-eu-3/slots.json?tz=America%2FCaracas&mes=2026-12
```

La herramienta de reserva utiliza:

```text
POST https://calendar.conquerx.com/e/sesion-de-consultoria-conquer-blocks-eu-3/api/reservar/?tz=America%2FCaracas
```

Las URLs anteriores solo estarán disponibles para reserva tras desplegar el código
y configurar la clave. El evento se identifica en la ruta: no se envía en el JSON.
La URL pública original sigue siendo una página web, no el endpoint nuevo.

## Herramienta de ElevenLabs

- Nombre: `agendar_sesion`.
- Tipo: webhook de servidor.
- Método: `POST`.
- URL: la URL de API del evento deseado.
- Content-Type: `application/json`.
- Cabecera secreta: `Authorization: Bearer <BOOKING_API_KEY>`.
- Guardar la clave como secreto de ElevenLabs, no como parámetro generado por el modelo.
- Descripción: «Reserva la sesión. Úsala una sola vez, solo después de que el
  lead haya dicho que sí al resumen de sus datos».
- No requiere cookies, sesión ni token CSRF. Solo este endpoint está exento de CSRF;
  el formulario público mantiene su protección.

Cuerpo JSON (valores ilustrativos; no ejecutar como prueba en un evento comercial):

```json
{
  "inicio_utc": "2030-01-15T16:00:00Z",
  "nombre": "Prueba Test",
  "email": "persona@example.com",
  "telefono": "+584249007340"
}
```

Todos los valores deben ser texto. Los cuatro campos anteriores son obligatorios.
`inicio_utc` debe llevar zona horaria: utilizar el valor exacto de `slots_utc`
asociado a la hora local elegida en `dias`. No calcular el UTC por intuición.
Nombre: entre 2 y 150 caracteres; email válido; teléfono internacional válido.

Opcionales: `tz` (zona IANA), `notas` (hasta 1000 caracteres), `url` (origen)
y `setter` (seguimiento autorizado). La zona del JSON tiene prioridad sobre `tz`
en la URL; sin ambas se usa la zona del organizador de referencia.
No se aceptan campos desconocidos.

## Respuestas

Reserva creada o reserva idéntica ya existente, HTTP 200:

```json
{"estado": "confirmada", "inicio_utc": "2030-01-15T16:00:00+00:00", "reserva_id": 42}
```

El servicio existente controla reenvíos de la misma persona, evento y horario;
al reutilizar la reserva no vuelve a enviar sus correos.

Hueco no disponible, HTTP 409:

```json
{"estado": "ocupado"}
```

Error de validación, HTTP 400:

```json
{
  "estado": "error",
  "codigo": "datos_no_validos",
  "mensaje": "Revisa los campos indicados.",
  "errores": {"email": ["Introduce una dirección de correo electrónico válida."]}
}
```

Otros códigos: 401 credencial incorrecta; 403 reserva no permitida;
404 evento inexistente, inactivo o no público; 405 método incorrecto; 409 otra reserva
existente o límite alcanzado; 413 cuerpo excesivo; 415 contenido no JSON;
503 integración sin configurar o resultado desconocido.

Si hay un error de red, timeout o `resultado_desconocido`, no afirmar que la reserva
no se creó ni seleccionar automáticamente otro hueco. Comprobar el resultado.
Errores externos al endpoint (proxy, servidor o middleware) pueden no devolver JSON.

## Integraciones y tiempo de respuesta

Se reutiliza `crear_reserva`: validaciones, elección automática de organizador,
control de disponibilidad y duplicados, Google Calendar/Meet e integraciones
configuradas. Se ejecuta también la confirmación por correo del flujo público.
Meet, correo y CRM dependen de sus credenciales, plantillas y configuración.
WhatsApp depende del flujo del CRM/Respond.io; no se añade un envío independiente.

`confirmada` significa que existe la reserva, no que todos los proveedores externos
hayan completado sus envíos. Google y correo mantienen el procesamiento del flujo
actual dentro de la petición: **no se garantiza un máximo de 2–3 segundos**.
Medirlo con el evento de prueba y ajustar el timeout de la herramienta.

## Prueba de extremo a extremo

1. Crear un tipo de evento público de prueba con enlace `/e/<slug>/`.
2. Elegir organizadores, calendarios y comunicaciones apropiados para las pruebas.
3. Consultar sus horarios y elegir uno vigente.
4. Usar una identidad y un correo/teléfono propios o autorizados.
5. Reservar con el endpoint del evento de prueba y comprobar la respuesta, el panel,
   Google/Meet, correos y CRM según estén configurados.
6. Repetir exactamente la misma reserva y comprobar que conserva `reserva_id`
   y no crea otra cita ni reenvía confirmaciones.
7. Comprobar credencial incorrecta, datos inválidos y hueco ocupado.

Es una reserva real: aunque se llame evento de prueba, puede ocupar un calendario
y enviar comunicaciones. No existe un modo de simulación en este endpoint.

## Comprobaciones automatizadas

Pruebas del contrato HTTP y de validación en
`tests/bookings/test_api_reservas.py`, con dependencias de reserva simuladas para
no contactar con proveedores ni crear citas reales. Las pruebas existentes de
`crear_reserva` cubren la lógica de negocio que se reutiliza.
