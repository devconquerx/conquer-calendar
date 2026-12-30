"""
La última fila del calendario público se completa con los primeros días del
mes siguiente, y esos días son reservables.

Antes, los días de relleno se pintaban siempre apagados: quien entraba a final
de mes tenía que pasar de mes para ver las horas de "pasado mañana". Ahora la
cola de la cuadrícula es clicable (si tiene slots y cae dentro de la ventana
reservable), mientras que los días de relleno del principio siguen apagados
—ahí el mes ya arranca en el día 1—.

Marzo de 2027 es el mes de prueba porque empieza en lunes y tiene 31 días: la
cuadrícula queda de 5 filas exactas y la cola es del 1 al 4 de abril (jueves,
viernes, sábado y domingo).
"""
import calendar
from datetime import date, datetime, time, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from calendario.availability.models import BloqueHorarioSemanal
from calendario.bookings.views_public import (
    _build_calendar_ctx, _calcular_slots_mes_json, _semanas_calendario,
)
from tests.factories import crear_disponibilidad, crear_event_type, crear_host

PATCH_BUSY = 'calendario.bookings.services.obtener_busy_intervalos'
TZ = ZoneInfo('Europe/Madrid')

# Un miércoles de marzo de 2027, para que la ventana rodante por defecto
# (60 días) cubra de sobra la cola de abril.
AHORA = datetime.combine(date(2027, 3, 10), time(9, 0), tzinfo=TZ)


class SemanaExtraFinAnioTest(SimpleTestCase):

    def test_solo_diciembre_anade_una_semana_cada_anio(self):
        for year in range(2026, 2041):
            for month in range(1, 13):
                with self.subTest(year=year, month=month):
                    mes = date(year, month, 1)
                    normales = calendar.Calendar(firstweekday=0).monthdatescalendar(year, month)
                    semanas = _semanas_calendario(mes)
                    self.assertEqual(len(semanas), len(normales) + (month == 12))
                    self.assertEqual(semanas[:len(normales)], normales)
                    if month == 12:
                        self.assertEqual(semanas[-1], [
                            normales[-1][-1] + timedelta(days=i) for i in range(1, 8)
                        ])

    @patch('calendario.bookings.views_public.calcular_slots_cacheado')
    def test_contexto_y_json_incluyen_slots_de_la_semana_extra(self, calcular):
        calcular.return_value = [datetime(2027, 1, 8, 9, tzinfo=TZ)]
        args = (object(), TZ, date(2026, 12, 28))
        contexto = _build_calendar_ctx(
            *args, date(2026, 12, 1), date(2027, 1, 31), None)
        ultima = contexto['cal_semanas'][-1]
        self.assertEqual(ultima[0]['fecha'], date(2027, 1, 4))
        self.assertEqual(ultima[-1]['fecha'], date(2027, 1, 10))
        self.assertTrue(ultima[4]['clickable'])
        self.assertTrue(ultima[4]['es_cola'])
        datos = _calcular_slots_mes_json(
            *args, date(2027, 1, 31), '2026-12')
        self.assertEqual(datos['dias']['2027-01-08'], ['09:00'])
        self.assertEqual(len(datos['slots_utc']['2027-01-08']), 1)
        self.assertEqual(calcular.call_args_list[0], calcular.call_args_list[1])

    @patch('calendario.bookings.views_public.calcular_slots_cacheado', return_value=[])
    def test_semana_extra_visible_fuera_de_la_ventana(self, calcular):
        contexto = _build_calendar_ctx(
            object(), TZ, date(2026, 12, 28), date(2026, 12, 1),
            date(2026, 12, 31), None)
        for dia in contexto['cal_semanas'][-1]:
            self.assertTrue(dia['es_cola'])
            self.assertFalse(dia['clickable'])
        self.assertEqual(calcular.call_args.args[2], date(2027, 1, 1))


class _DatetimeFijo(datetime):
    """La vista pública saca el "hoy" del visitante con datetime.now(tz)."""

    @classmethod
    def now(cls, tz=None):
        return AHORA.astimezone(tz) if tz else AHORA


@patch(PATCH_BUSY, return_value=[])
@patch('calendario.bookings.views_public.datetime', _DatetimeFijo)
@patch('django.utils.timezone.now', return_value=AHORA)
class CuadriculaColaMesTest(TestCase):

    def setUp(self):
        self.host = crear_host(email='cola.mes@test.com')
        self.host.timezone = 'Europe/Madrid'
        self.host.save(update_fields=['timezone'])
        BloqueHorarioSemanal.objects.filter(horario__host=self.host).delete()
        for dia in range(5):  # L-V de 09:00 a 18:00
            crear_disponibilidad(self.host, dia=dia)
        self.et = crear_event_type(self.host, nombre='Cola de mes', duracion=30)

    def _url(self, nombre):
        return reverse(f'public_booking:{nombre}', kwargs={
            'user_slug': self.host.slug,
            'event_type_slug': self.et.slug,
        })

    def _grid(self, mes='2027-03-01'):
        resp = self.client.get(self._url('booking_page'), {'mes': mes, 'tz': 'Europe/Madrid'})
        self.assertEqual(resp.status_code, 200)
        return {d['fecha']: d for semana in resp.context['cal_semanas'] for d in semana}

    def test_la_cuadricula_llega_hasta_completar_la_ultima_fila(self, *_):
        grid = self._grid()
        self.assertEqual(min(grid), date(2027, 3, 1))
        self.assertEqual(max(grid), date(2027, 4, 4))

    def test_la_cola_del_mes_siguiente_es_clicable(self, *_):
        grid = self._grid()
        self.assertTrue(grid[date(2027, 4, 1)]['clickable'])   # jueves
        self.assertTrue(grid[date(2027, 4, 2)]['clickable'])   # viernes
        self.assertFalse(grid[date(2027, 4, 3)]['clickable'])  # sábado, sin horario
        self.assertFalse(grid[date(2027, 4, 4)]['clickable'])  # domingo, sin horario

    def test_la_cola_sin_horas_se_pinta_apagada_pero_visible(self, *_):
        # El fin de semana de la cola no es reservable, pero tiene que verse:
        # 'out' lleva visibility:hidden y dejaría huecos en mitad de la fila.
        grid = self._grid()
        for dia in (1, 2, 3, 4):
            self.assertTrue(grid[date(2027, 4, dia)]['es_cola'])
        self.assertFalse(grid[date(2027, 3, 31)]['es_cola'])

    def test_la_cola_fuera_de_la_ventana_se_sigue_viendo(self, *_):
        # Aunque no haya nada reservable en el mes siguiente, la fila se
        # completa igual en vez de quedarse a medias.
        self.et.aviso_maximo_dias = 21  # 10/03 + 21 = 31/03
        self.et.save(update_fields=['aviso_maximo_dias'])
        grid = self._grid()
        for dia in (1, 2, 3, 4):
            celda = grid[date(2027, 4, dia)]
            self.assertTrue(celda['es_cola'])
            self.assertFalse(celda['clickable'])

    def test_el_relleno_del_principio_sigue_apagado(self, *_):
        # Abril de 2027 empieza en jueves: la primera fila arrastra del 29 al 31
        # de marzo, que son laborables con horas y aun así no se ofrecen.
        grid = self._grid(mes='2027-04-01')
        for dia in (29, 30, 31):
            celda = grid[date(2027, 3, dia)]
            self.assertFalse(celda['en_mes'])
            self.assertFalse(celda['es_cola'])
            self.assertFalse(celda['clickable'])

    def test_la_cola_respeta_el_final_de_la_ventana_reservable(self, *_):
        # Ventana rodante que muere el 31 de marzo: la cola de abril se apaga.
        self.et.aviso_maximo_dias = 21  # 10/03 + 21 = 31/03
        self.et.save(update_fields=['aviso_maximo_dias'])
        grid = self._grid()
        self.assertTrue(grid[date(2027, 3, 31)]['clickable'])
        self.assertFalse(grid[date(2027, 4, 1)]['clickable'])

    def test_el_json_del_mes_trae_los_slots_de_la_cola(self, *_):
        resp = self.client.get(self._url('slots_mes_json'), {'mes': '2027-03', 'tz': 'Europe/Madrid'})
        self.assertEqual(resp.status_code, 200)
        dias = resp.json()['dias']
        self.assertIn('2027-04-01', dias)
        self.assertIn('2027-04-02', dias)
        self.assertNotIn('2027-04-03', dias)
