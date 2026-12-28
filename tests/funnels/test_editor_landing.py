import json
from unittest.mock import patch

from django.test import Client, TestCase, override_settings

from calendario.funnels.editor_landing import revision, valores
from calendario.funnels.models import FunnelForm, VisitaLanding
from .test_panel_contenido import _usuario, PAGINA, HOST


@override_settings(X_FRAME_OPTIONS='DENY', FUNNEL_SSR_ENABLED=False)
class EditorLandingTest(TestCase):
    def setUp(self):
        self.client.force_login(_usuario('editor@test.com', 'contenido_eventos.ver', 'contenido_eventos.editar'))
        self.f = FunnelForm.objects.get(slug='blocks-eu')
        self.base = '/panel/contenido/funnel/blocks-eu/'
        self.url = '/conquer-blocks/clase-online-gratuita-eu/'

    def enviar(self, accion, variante='A', **datos):
        r = self.client.post(self.base + variante + '/' + accion + '/',
                             json.dumps({**valores(self.f), **datos}), content_type='application/json',
                             HTTP_X_REVISION=revision(self.f))
        self.f.refresh_from_db()
        return r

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
                'visita_landing': str(visita.pk),
            }), content_type='application/json')
        self.assertEqual(r.status_code, 200)
        visita.refresh_from_db()
        self.assertTrue(visita.convertida)
        self.assertContains(self.client.get(self.base + 'B/'), 'Finalizar y dejar B')
        self.assertEqual(self.enviar('finalizar', 'B').status_code, 200)
        self.assertContains(Client().get(self.url), 'Mi alternativa')
        self.assertEqual(VisitaLanding.objects.count(), 2)
