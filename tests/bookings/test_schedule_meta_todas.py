"""El Schedule va a Meta por servidor para TODAS las reservas Schedule, no solo
las de leads de Meta: el píxel dispara el de todas y el servidor es su respaldo."""
from unittest.mock import patch

from django.test import TestCase

from tests.factories import crear_disponibilidad, crear_event_type, crear_host, crear_reserva

PARCHES = ['process_schedule_supabase', 'process_schedule_tiktok_events', 'process_schedule_google_ads',
           'process_schedule_activecampaign', 'process_schedule_respondio', 'process_academia_sesion']


def _mock_gcal():
    return [
        patch('calendario.bookings.services.hay_conflicto_calendario', return_value=False),
        patch('calendario.bookings.services.crear_evento_google'),
        patch('calendario.bookings.services.obtener_busy_intervalos', return_value=[]),
    ]


class ScheduleMetaParaTodasTests(TestCase):

    def setUp(self):
        host = crear_host()
        for dia in range(5):
            crear_disponibilidad(host, dia=dia)
        self.et = crear_event_type(host, nombre='Llamada de ventas')
        self.et.crm_destino = 'schedule'
        self.et.save(update_fields=['crm_destino'])

    def _reserva_sin_meta(self):
        g = _mock_gcal()
        with g[0], g[1], g[2], patch('calendario.bookings.tasks.dispatch_schedule_tasks'):
            reserva = crear_reserva(self.et)
        reserva.tags.remove('sch_tasks_dispatched')
        return reserva

    def _parches(self):
        return [patch(f'calendario.bookings.tasks.{n}.delay') for n in PARCHES
                if hasattr(__import__('calendario.bookings.tasks', fromlist=[n]), n)]

    def test_reserva_que_no_viene_de_meta_tambien_va_a_meta(self):
        from calendario.bookings import tasks
        reserva = self._reserva_sin_meta()
        ps = self._parches()
        for p in ps: p.start()
        try:
            with patch.object(tasks.process_schedule_meta_capi, 'delay') as meta:
                tasks.dispatch_schedule_tasks(reserva.pk)
        finally:
            for p in ps: p.stop()
        meta.assert_called_once_with(reserva.pk)

    def test_gpc_no_se_reenvia_ni_con_tag_sin_cookies(self):
        from calendario.bookings import tasks
        from calendario.funnels import gpc
        reserva = self._reserva_sin_meta()
        gpc.excluido(reserva.email_invitado, registrar=True)
        with patch('celery.app.task.Task.apply_async'), patch.object(tasks.process_schedule_meta_capi, 'delay') as meta:
            tasks.dispatch_schedule_tasks(reserva.pk)
            meta.assert_not_called()
        reserva.tags.add(tasks.CONVERSION_SIN_COOKIES)
        with patch('requests.post') as post:
            tasks.process_schedule_meta_capi(reserva.pk)
            tasks.process_schedule_google_ads(reserva.pk)
            tasks.process_schedule_tiktok_events(reserva.pk)
            post.assert_not_called()

    def test_confirmacion_directa_sin_cookies_emite_pixel_una_sola_vez(self):
        from calendario.bookings.views_public import _FIRMA_PIXEL_RESERVA

        self.et.nombre = 'Conquer Blocks Latam'
        self.et.save(update_fields=['nombre'])
        reserva = self._reserva_sin_meta()
        reserva.marketing_permitido = False
        reserva.event_id = 'cita-sin-cookies'
        reserva.save(update_fields=['marketing_permitido', 'event_id'])
        url = f'/r/{reserva.confirmacion_token}/'
        firma = _FIRMA_PIXEL_RESERVA.sign(str(reserva.pk))

        sin_firma = self.client.get(url)
        primera = self.client.get(url, {'pixel': firma})
        segunda = self.client.get(url, {'pixel': firma})

        self.assertNotContains(sin_firma, 'cqx-schedule-pixel-sin-cookies')
        self.assertContains(primera, 'cqx-schedule-pixel-sin-cookies')
        self.assertContains(primera, '"eventId": "cita-sin-cookies"')
        self.assertNotIn('cqx_reserva_', str(primera.cookies))
        self.assertNotContains(segunda, 'cqx-schedule-pixel-sin-cookies')
