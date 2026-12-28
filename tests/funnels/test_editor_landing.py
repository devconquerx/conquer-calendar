import json
from unittest.mock import patch

from django.test import Client, TestCase, override_settings

from calendario.funnels.editor_landing import revision, valores, valores_video
from calendario.funnels.admin import FunnelFormAdminForm
from calendario.funnels.models import FunnelForm, PruebaLanding, VisitaLanding
from calendario.leads.models import Lead
from calendario.leads.services.crm import push_lead
from .test_panel_contenido import _usuario, PAGINA, HOST


@override_settings(X_FRAME_OPTIONS='DENY', FUNNEL_SSR_ENABLED=False)
class EditorLandingTest(TestCase):
    def setUp(self):
        gestor = _usuario('gestor@test.com')
        gestor.is_superuser = True
        gestor.save()
        permisos = override_settings(LANDING_AB_USER_IDS=(gestor.pk,))
        permisos.enable()
        self.addCleanup(permisos.disable)
        self.client.force_login(gestor)
        self.f = FunnelForm.objects.get(slug='blocks-eu')
        self.base = '/panel/contenido/funnel/blocks-eu/'
        self.url = '/conquer-blocks/clase-online-gratuita-eu/'

    def enviar(self, accion, variante='A', **datos):
        r = self.client.post(self.base + variante + '/' + accion + '/',
                             json.dumps({**valores(self.f), **datos}), content_type='application/json',
                             HTTP_X_REVISION=revision(self.f))
        self.f.refresh_from_db()
        return r

    def test_solo_superadministradores_autorizados_gestionan_ab(self):
        self.assertContains(self.client.get('/panel/contenido/'), self.base + 'B/')
        editor = _usuario('editor@test.com', 'contenido_eventos.ver', 'contenido_eventos.editar')
        self.client.force_login(editor)
        self.assertEqual(self.enviar('publicar', title='Normal').status_code, 200)
        for superusuario in (False, True):
            editor.is_superuser = superusuario
            editor.save()
            self.assertNotContains(self.client.get('/panel/contenido/'), self.base + 'B/')
            self.assertNotContains(self.client.get(self.base + 'A/'), 'B · Alternativa')
            for ruta in ('B/', 'B/preview/'):
                self.assertEqual(self.client.get(self.base + ruta).status_code, 403)
            for accion in ('guardar', 'publicar', 'subir', 'descartar', 'finalizar'):
                self.assertEqual(self.enviar(accion, 'B', title='Otra').status_code, 403)
            self.assertEqual(self.enviar('finalizar', 'A').status_code, 403)
        self.assertFalse(PruebaLanding.objects.exists())

    def test_vista_previa_privada_y_publicacion(self):
        self.assertContains(self.client.get('/panel/contenido/'), self.base + 'A/')
        self.assertContains(self.client.get(self.base + 'A/'), 'Compliance')
        original = self.f.config
        texto = {'title': 'Título <strong>nuevo</strong>', 'disclaimer': 'Aviso privado\nSegundo párrafo',
                 'copyright': 'Empresa {año}', 'contactLine': 'Consultas por correo'}
        self.assertEqual(self.enviar('guardar', **texto).status_code, 200)
        self.assertEqual(self.f.config, original)
        self.assertNotContains(Client().get(self.url), 'Aviso privado')
        url = self.base + 'A/preview/'
        self.assertEqual(Client().get(url).status_code, 302)
        r = self.client.get(url)
        self.assertContains(r, 'Aviso privado')
        self.assertEqual(r['X-Frame-Options'], 'SAMEORIGIN')
        self.assertNotContains(r, 'pixel-sin-cookies.js')
        self.assertEqual(self.enviar('publicar', **texto).status_code, 200)
        self.assertContains(Client().get(self.url), 'Aviso privado')
        self.assertEqual(self.f.config['landing']['disclaimer'], ['Aviso privado', 'Segundo párrafo'])
        self.assertEqual(self.f.config['blocks'], original['blocks'])

    def test_no_se_envia_welcome_ni_con_config_antigua(self):
        self.f.config['welcome'] = {'title': 'Texto heredado privado'}
        self.f.save()
        for url in (self.url, '/conquer-blocks/video-clase-eu/', self.base + 'video/preview/'):
            respuesta = self.client.get(url)
            self.assertNotContains(respuesta, 'Texto heredado privado')
            self.assertEqual(respuesta.context['funnel_config']['blocks'], self.f.config['blocks'])

    def test_video_independiente_de_landing_y_experimentos(self):
        self.enviar('publicar', 'B', title='Experimento')
        self.client.force_login(_usuario('copy@test.com', 'contenido_eventos.ver', 'contenido_eventos.editar'))
        video = {'videoUrls': ['principal'], 'altVideoUrls': ['alternativa'], 'buttonPercent': 70,
                 'subtitle': 'Vídeo de 15 minutos', 'title': 'Original',
                 'buttonUrl': 'https://example.org'}
        self.f.config['video'] = video
        self.f.save()
        anterior = revision(self.f)
        ruta = self.base + 'video/'
        self.assertContains(self.client.get(ruta), 'Vídeo de 15 minutos')
        datos = {**valores_video(self.f), 'title': 'Nuevo <strong>titular</strong>', 'buttonText': 'Reservar'}

        def enviar(accion, **extra):
            r = self.client.post(ruta + accion + '/', json.dumps({**datos, **extra}),
                                 content_type='application/json', HTTP_X_REVISION=revision(self.f, 'video'))
            self.f.refresh_from_db()
            return r.status_code

        self.assertEqual(enviar('publicar', buttonUrl='otro'), 400)
        self.assertEqual(enviar('publicar', title='<script>'), 400)
        self.assertEqual(enviar('finalizar'), 404)
        self.assertEqual(enviar('guardar'), 200)
        self.assertEqual(self.f.config['video'], video)
        self.assertContains(self.client.get(ruta + 'preview/'), 'Nuevo')
        self.assertEqual(enviar('descartar'), 200)
        self.assertNotIn('video', self.f.edicion_landing)
        self.assertEqual(enviar('publicar'), 200)
        self.assertEqual(self.f.config['video'], {**video, 'title': datos['title'], 'buttonText': 'Reservar'})
        self.assertEqual(revision(self.f), anterior)
        self.assertTrue(self.f.edicion_landing['activa'])

    def test_permisos_y_validacion(self):
        self.assertEqual(self.enviar('guardar', title='<img onerror="alert()">').status_code, 400)
        self.assertEqual(self.enviar('publicar', phoneRequired='1').status_code, 400)
        self.assertEqual(self.enviar('publicar', logoUrl='https://example.com/1.svg').status_code, 400)
        self.assertEqual(self.client.post(self.base + 'A/descartar/').status_code, 409)
        self.client.force_login(_usuario('lectura@test.com', 'contenido_eventos.ver'))
        self.assertEqual(self.enviar('guardar', title='Cambio').status_code, 403)

    def test_eventos_solo_se_pueden_enmarcar_en_preview_autorizada(self):
        url = PAGINA + '?borrador=1'
        self.assertEqual(Client().get(url, HTTP_HOST=HOST)['X-Frame-Options'], 'DENY')
        self.assertEqual(self.client.get(url, HTTP_HOST=HOST)['X-Frame-Options'], 'SAMEORIGIN')

    def test_reparto_y_cierre(self):
        self.assertEqual(self.enviar('publicar', 'B', title='Mi alternativa').status_code, 200)
        codigos = self.f.edicion_landing['codigos']
        self.assertGreater(int(codigos['A']), 10040)
        self.assertEqual(int(codigos['B']), int(codigos['A']) + 1)
        for url in ['/panel/contenido/', self.base + 'A/', '/funnels/']:
            pagina = self.client.get(url)
            self.assertContains(pagina, codigos['B'])
            self.assertContains(pagina, 'Footer del vídeo')
        self.assertContains(self.client.get('/funnels/'), '13 tests corriendo')
        self.assertEqual(self.enviar('guardar', title='Otro').status_code, 409)
        self.assertContains(self.client.get(self.base + 'B/preview/'), 'Mi alternativa')
        self.assertFalse(VisitaLanding.objects.exists())
        with patch('calendario.funnels.editor_landing.choice', side_effect=['A', 'B']):
            self.assertNotContains(Client().get(self.url), 'Mi alternativa')
            self.assertContains(Client().get(self.url), 'Mi alternativa')
        self.assertEqual(VisitaLanding.objects.count(), 2)
        visita = VisitaLanding.objects.get(variante='B')
        with patch('calendario.leads.tasks.dispatch_lead_tasks'):
            r = Client().post('/f/api/lead/', data=json.dumps({
                'funnel': self.f.slug, 'escuela': self.f.escuela,
                'email': 'prueba@example.org', 'name': 'Ejemplo',
                'visita_landing': str(visita.pk), 'utm_form_variant': codigos['A'],
            }), content_type='application/json')
        self.assertEqual(r.status_code, 200)
        lead = Lead.objects.get(pk=r.json()['id'])
        self.assertEqual(lead.utm_form_variant, codigos['B'])
        with self.settings(CRM_API_KEY='local', CRM_BASE_URL='https://example.org'), \
                patch('calendario.leads.services.crm.requests.post') as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {}
            push_lead(lead)
            self.assertEqual(post.call_args.kwargs['json']['utm_form_variant'], codigos['B'])
        visita.refresh_from_db()
        self.assertTrue(visita.convertida)
        self.assertContains(self.client.get(self.base + 'B/'), 'Finalizar y dejar B')
        self.assertEqual(self.enviar('finalizar', 'B').status_code, 200)
        self.assertContains(Client().get(self.url), 'Mi alternativa')
        self.assertEqual(VisitaLanding.objects.count(), 2)
        self.assertContains(self.client.get('/funnels/'), '12 tests corriendo')
        self.assertEqual(self.enviar('publicar', 'B', title='Otro experimento').status_code, 200)
        self.assertGreater(int(self.f.edicion_landing['codigos']['A']), int(codigos['B']))

    def test_bloqueo_de_landing_existente_no_consume_numeros(self):
        self.f = FunnelForm.objects.get(slug='blocks-us')
        self.base = '/panel/contenido/funnel/blocks-us/'
        r = self.client.get(self.base + 'B/')
        self.assertContains(r, 'A: 73 · B: 74')
        self.assertContains(r, 'A: 5 · B: 6')
        self.assertContains(r, 'No se puede iniciar otra')
        self.assertEqual(self.enviar('guardar', 'B', title='Borrador').status_code, 200)
        self.assertEqual(self.enviar('publicar', 'B', title='Borrador').status_code, 409)
        self.assertFalse(PruebaLanding.objects.exists())

    def test_no_reserva_codigos_por_espacios_o_filas_vacias(self):
        base = valores(self.f)
        resp = self.enviar('publicar', 'B', bullets=base['bullets'] + '\n  \n',
                           title='  ' + base['title'] + ' ')
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(PruebaLanding.objects.exists())
        self.assertFalse((self.f.edicion_landing or {}).get('activa'))

    def test_el_admin_no_cambia_el_control_de_un_test_en_curso(self):
        self.enviar('publicar', 'B', title='B')
        campos = {k: getattr(self.f, k) for k in ('slug', 'escuela', 'region', 'key', 'activo', 'nombre')}
        config = {**self.f.config, 'landing': {**self.f.config['landing'], 'title': 'Control cambiado'}}
        form = FunnelFormAdminForm(data={**campos, 'config': config}, instance=self.f)
        self.assertFalse(form.is_valid())
        self.assertIn('prueba A/B', str(form.non_field_errors()))
        self.f.refresh_from_db()
        form = FunnelFormAdminForm(data={**campos, 'config': self.f.config, 'nombre': 'Nombre interno'},
                                   instance=self.f)
        self.assertTrue(form.is_valid(), form.errors)

    def test_pestana_antigua_no_puede_publicar_ni_descartar_otro_borrador(self):
        anterior = revision(self.f)
        self.enviar('guardar', 'B', title='Cambio reciente')
        for accion in ('publicar', 'descartar', 'guardar'):
            resp = self.client.post(self.base + 'B/' + accion + '/',
                                    data=json.dumps({**valores(self.f), 'title': 'Texto antiguo'}),
                                    content_type='application/json', HTTP_X_REVISION=anterior)
            self.assertEqual(resp.status_code, 409)
        self.f.refresh_from_db()
        self.assertEqual(self.f.edicion_landing['B']['title'], 'Cambio reciente')
        self.assertFalse(PruebaLanding.objects.exists())

    def test_una_visita_no_puede_atribuirse_a_otro_funnel(self):
        self.enviar('publicar', 'B', title='Prueba')
        Client().get(self.url)
        visita = VisitaLanding.objects.get()
        with patch('calendario.leads.tasks.dispatch_lead_tasks'):
            for slug, codigo, esperado in [('blocks-us', '74', '74'), ('blocks-latam', '10041', None)]:
                r = Client().post('/f/api/lead/', data=json.dumps({
                    'funnel': slug, 'escuela': self.f.escuela, 'email': 'ejemplo@example.org',
                    'visita_landing': str(visita.pk), 'utm_form_variant': codigo,
                }), content_type='application/json')
                self.assertEqual(Lead.objects.get(pk=r.json()['id']).utm_form_variant, esperado)
        visita.refresh_from_db()
        self.assertFalse(visita.convertida)
