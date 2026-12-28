"""Tests A/B activos del funnel — para listarlos en el panel /funnels/.

TESTS_AB refleja los experimentos de `frontend/src/lib/formVariant.js`.
Los del editor se añaden desde la BD. Solo puede haber uno por funnel y entidad.

Para que no se separen, `tests/funnels/test_ab_panel.py` lee el fichero JS,
extrae sus experimentos y falla si no coinciden con esta lista.
"""

# Dónde acaba guardada la variante de cada familia de tests.
LEAD = 'Lead'
PRELLAMADA = 'Prellamada'

# (funnel, dónde se guarda, qué prueba, opción A, opción B)
# Cada opción es (etiqueta, código).
TESTS_AB = [
    # ── Landing: la variante viaja en el Lead (LeadRegister.utm_form_variant)
    ('cl-latam', LEAD, 'Fondo de la landing', ('papel', '63'), ('blanco', '64')),
    ('cb-us', LEAD, 'Captura de teléfono', ('no se pide', '73'), ('checkbox de WhatsApp', '74')),
    ('cl-us', LEAD, 'Captura de teléfono', ('no se pide', '75'), ('checkbox de WhatsApp', '76')),
    # Cerrados el 07/10/2026 con la rama B como ganadora fija y SIN mandar ya
    # utm_form_variant (`WINNING_VARIANTS` en formVariant.js): cb-latam fondo
    # blanco (57/58), fi-latam fondo blanco (61/62) y fi-eu campo de WhatsApp
    # obligatorio (55/56). Sus códigos no se reciclan.
    # También el 07/10/2026, con el PAPEL como ganador (sin experimento ni
    # código): cb-eu (69/70), cb-eu-2 (71/72) y cl-eu (65/66).
    # Conquer AI no está en ninguno: pide el teléfono siempre y obligatorio, fijo
    # por config (`landing.phoneRequired`). Tuvo un test el 14/09/2026 con los
    # códigos 77/78, retirado el mismo día; NO se reciclan.
    # Las dos landings de US cerraron el A/B de fondo el 14/09/2026 con el PAPEL
    # como ganador (59/60 y 67/68) y pasaron al del teléfono. Sus códigos de
    # fondo no se reciclan.
    # El A/B del checkbox de WhatsApp de Blocks EU (51/52 y 53/54) se apagó el
    # 27/08/2026: ganó la rama CON checkbox, que queda fija por config
    # (`landing.whatsappOptin`) en los dos funnels. Sus códigos NO se reciclan.

    # ── Página de vídeo: la variante viaja en la Prellamada
    #    (Prellamada.utm_form_variant → PreSchedule.utm_form_variant del CRM)
    ('cb-eu', PRELLAMADA, 'Footer del vídeo', ('con footer', '1'), ('sin footer', '2')),
    ('cb-latam', PRELLAMADA, 'Footer del vídeo', ('con footer', '3'), ('sin footer', '4')),
    ('cb-us', PRELLAMADA, 'Footer del vídeo', ('con footer', '5'), ('sin footer', '6')),
    ('fi-eu', PRELLAMADA, 'Footer del vídeo', ('con footer', '7'), ('sin footer', '8')),
    ('fi-latam', PRELLAMADA, 'Footer del vídeo', ('con footer', '9'), ('sin footer', '10')),
    ('cl-latam', PRELLAMADA, 'Footer del vídeo', ('con footer', '11'), ('sin footer', '12')),
    ('cl-eu', PRELLAMADA, 'Footer del vídeo', ('con footer', '13'), ('sin footer', '14')),
    ('cl-us', PRELLAMADA, 'Footer del vídeo', ('con footer', '15'), ('sin footer', '16')),
    # Este no prueba el footer sino el vídeo en sí (13/10/2026). Se sortea ya en
    # la landing, pero igualmente solo se guarda en la prellamada.
    ('cg-eu-2', PRELLAMADA, 'VSL del vídeo', ('larga', '17'), ('corta', '18')),
]


def codigo_funnel(slug):
    from calendario.leads.views import _FUNNEL_SLUG_TO_CRM_CODE
    return _FUNNEL_SLUG_TO_CRM_CODE.get(slug, slug)


def landing_ocupada(slug):
    codigo = codigo_funnel(slug)
    return any(f == codigo and entidad == LEAD for f, entidad, *_ in TESTS_AB)


def tests_para_panel():
    """Los tests en el formato que consume la plantilla del panel."""
    return [
        {
            'funnel': funnel,
            'entidad': entidad,
            'prueba': prueba,
            'a_etiqueta': a[0], 'a_codigo': a[1],
            'b_etiqueta': b[0], 'b_codigo': b[1],
        }
        for funnel, entidad, prueba, a, b in TESTS_AB
    ]


def tests_funnel(funnel):
    """Una fila por destino: el vídeo nunca ocupa el campo de la landing."""
    codigo = codigo_funnel(funnel.slug)
    filas = [t for t in tests_para_panel() if t['funnel'] == codigo]
    estado = funnel.edicion_landing or {}
    if estado.get('activa') and not landing_ocupada(funnel.slug):
        codigos = estado.get('codigos', {})
        filas.append({
            'funnel': codigo, 'entidad': LEAD, 'prueba': 'Contenido de la landing',
            'a_etiqueta': 'Principal', 'b_etiqueta': 'Alternativa',
            'a_codigo': codigos.get('A', '—'), 'b_codigo': codigos.get('B', '—'),
            'editor': True,
        })
    return filas
