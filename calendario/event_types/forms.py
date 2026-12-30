from datetime import date

from django import forms
from django.contrib.auth import get_user_model
from django.utils.text import slugify

from calendario.bookings import sms

from .models import EventType, EventTypeXHost


User = get_user_model()


def _hosts_queryset():
    return (User.objects
            .filter(is_active=True, roles_asignados__rol__nombre='host')
            .distinct()
            .order_by('first_name', 'username'))


def _generar_slug_equipo(nombre, exclude_pk=None):
    base = slugify(nombre) or 'evento'
    slug = base
    i = 2
    while True:
        qs = EventType.objects.filter(slug_equipo=slug)
        if exclude_pk:
            qs = qs.exclude(pk=exclude_pk)
        if not qs.exists():
            return slug
        slug = f'{base}-{i}'
        i += 1


class EventTypeForm(forms.ModelForm):
    incremento_inicio_minutos = forms.TypedChoiceField(
        coerce=int,
        choices=EventType.INCREMENTO_CHOICES,
        initial=30,
        label='Incremento de inicio',
    )
    buffer_antes_minutos = forms.IntegerField(
        required=False, min_value=0, initial=0,
        label='Buffer antes (min)',
    )
    buffer_despues_minutos = forms.IntegerField(
        required=False, min_value=0, initial=0,
        label='Buffer después (min)',
    )
    aviso_minimo_minutos = forms.TypedChoiceField(
        coerce=int,
        choices=EventType.AVISO_MINIMO_CHOICES,
        initial=0,
        label='Aviso mínimo',
    )
    aviso_maximo_dias = forms.IntegerField(
        required=False, min_value=1, max_value=365, initial=60,
        label='Rango máximo (días)',
    )
    # El checkbox del formulario; el modelo guarda el modo como texto para que se
    # pueda ampliar más adelante sin migrar datos.
    rango_por_fechas = forms.BooleanField(
        required=False,
        label='Usar un rango de fechas concreto',
    )
    rango_fecha_inicio = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={'type': 'date'}),
        label='Reservable desde',
    )
    rango_fecha_fin = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={'type': 'date'}),
        label='Reservable hasta',
    )
    es_equipo = forms.BooleanField(
        required=False,
        label='Evento de equipo',
    )
    # Los días bloqueados del evento, como fechas AAAA-MM-DD separadas por comas.
    # Lo rellena el calendario de la sección «Días bloqueados».
    fechas_bloqueadas = forms.CharField(
        required=False,
        widget=forms.HiddenInput,
        label='Días bloqueados',
    )
    hosts = forms.ModelMultipleChoiceField(
        queryset=_hosts_queryset(),
        required=False,
        widget=forms.MultipleHiddenInput,
        label='Organizadores',
    )

    class Meta:
        model = EventType
        fields = [
            'nombre', 'nombre_publico', 'descripcion', 'duracion_minutos',
            'incremento_inicio_minutos',
            'buffer_antes_minutos', 'buffer_despues_minutos',
            'aviso_minimo_minutos', 'aviso_maximo_dias',
            'ampliar_disponibilidad', 'ampliacion_umbral_slots', 'ampliacion_dias',
            'rango_fecha_inicio', 'rango_fecha_fin', 'activo', 'acceso',
            'crm_destino', 'registrar_en_academia', 'academia_lms_id',
            'unico_por_invitado', 'limite_reservas', 'limite_reservas_dias', 'limite_cancelacion_horas',
            'limite_evento', 'limite_evento_dias',
            'mostrar_caja_comentarios',
            'sms_activo', 'sms_mensaje', 'sms_usar_horas_correo',
            'sms_recordatorio_1_horas', 'sms_recordatorio_2_horas',
            'confirmacion_tipo', 'confirmacion_url',
            'permite_doble_reserva', 'gcal_palabras_ignorar',
        ]
        widgets = {
            'descripcion': forms.Textarea(attrs={'rows': 3}),
            'gcal_palabras_ignorar': forms.Textarea(attrs={'rows': 3}),
        }
        labels = {
            'crm_destino': 'Destino en el CRM',
            'registrar_en_academia': 'Registrar las sesiones en la academia',
            'academia_lms_id': 'Academia en el LMS',
            'unico_por_invitado': 'Solo una reserva por invitado',
            'mostrar_caja_comentarios': 'Caja de comentarios',
        }

    @property
    def sms_config_js(self):
        """Lo que necesita la vista previa del SMS en el panel."""
        return {
            'defecto': sms.MENSAJE_POR_DEFECTO,
            'ejemplo': sms.valores_de_ejemplo(),
            'recortables': sms.RECORTABLES,
            'minimo': sms.LONGITUD_MINIMA_RECORTE,
            'maximo': sms.MAX_CARACTERES,
        }

    @property
    def sms_variables(self):
        return sms.VARIABLES

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        self.fields['ampliacion_umbral_slots'].required = False
        self.fields['ampliacion_dias'].required = False
        campo_doble = self.add_prefix('permite_doble_reserva')
        configura_doble = campo_doble in self.data or f'{campo_doble}_presente' in self.data
        self._doble_reserva = (
            self.fields['permite_doble_reserva'].clean(self.data.get(campo_doble))
            if self.is_bound and configura_doble else self.instance.permite_doble_reserva
        )
        # Un campo deshabilitado no se envía. Django conserva el valor inicial
        # también ante un POST manipulado que intente cambiar las reglas antiguas.
        self.fields['gcal_palabras_ignorar'].disabled = self._doble_reserva
        if user is not None and self.instance.pk and not self.instance.puede_ver_titulo_privado(user):
            # No basta con esconder el input: tampoco se acepta un POST manipulado.
            self.fields.pop('nombre')
        self.fields['hosts'].queryset = _hosts_queryset()
        # Igual que los buffers y los avisos: no todas las vistas del panel
        # reenvían el formulario entero, y un campo obligatorio de más rompe el
        # guardado desde las que mandan solo un subconjunto.
        self.fields['acceso'].required = False
        if self.instance.pk and not self.is_bound:
            self.fields['rango_por_fechas'].initial = (
                self.instance.rango_tipo == EventType.RANGO_FECHAS
            )
        if not self.is_bound:
            self.fields['fechas_bloqueadas'].initial = ','.join(
                sorted(d.isoformat() for d in self.instance.dias_bloqueados)
            )
        if self.instance.pk and self.instance.slug_equipo:
            self.fields['es_equipo'].initial = True
            if not self.is_bound:
                self.fields['hosts'].initial = list(
                    EventTypeXHost.objects
                    .filter(event_type=self.instance)
                    .values_list('host_id', flat=True)
                )

    def clean_ampliar_disponibilidad(self):
        campo = self.add_prefix('ampliar_disponibilidad')
        if campo not in self.data and f'{campo}_presente' not in self.data:
            return self.instance.ampliar_disponibilidad
        return self.cleaned_data['ampliar_disponibilidad']

    def clean_ampliacion_umbral_slots(self):
        valor = self.cleaned_data.get('ampliacion_umbral_slots')
        return self.instance.ampliacion_umbral_slots if valor is None else valor

    def clean_ampliacion_dias(self):
        valor = self.cleaned_data.get('ampliacion_dias')
        return self.instance.ampliacion_dias if valor is None else valor

    def clean_permite_doble_reserva(self):
        return self._doble_reserva

    def clean_gcal_palabras_ignorar(self):
        if self.add_prefix('gcal_palabras_ignorar') not in self.data:
            return self.instance.gcal_palabras_ignorar
        return self.cleaned_data.get('gcal_palabras_ignorar', '')

    def clean_nombre_publico(self):
        if self.add_prefix('nombre_publico') not in self.data:
            return self.instance.nombre_publico
        return self.cleaned_data.get('nombre_publico', '')

    def clean_buffer_antes_minutos(self):
        v = self.cleaned_data.get('buffer_antes_minutos')
        return v if v is not None else 0

    def clean_buffer_despues_minutos(self):
        v = self.cleaned_data.get('buffer_despues_minutos')
        return v if v is not None else 0

    def clean_aviso_minimo_minutos(self):
        v = self.cleaned_data.get('aviso_minimo_minutos')
        return v if v is not None else 0

    def clean_aviso_maximo_dias(self):
        v = self.cleaned_data.get('aviso_maximo_dias')
        return v if v is not None else 60

    def clean_acceso(self):
        """Si el POST no lo trae, se conserva lo que el evento ya tenía.

        Abrir o cerrar un evento a los alumnos tiene que ser siempre una
        decisión explícita: un guardado desde otra pantalla no puede cambiarlo
        de rebote en ningún sentido.
        """
        v = self.cleaned_data.get('acceso')
        return v or self.instance.acceso or EventType.ACCESO_PUBLICO

    def clean_fechas_bloqueadas(self):
        """Valida las fechas y las deja ordenadas y sin repetir.

        Si el POST no trae el campo, se conservan las que tenía el evento:
        no todas las vistas reenvían el formulario entero, y un guardado desde
        otra pantalla no puede desbloquear los días de rebote.
        """
        if self.add_prefix('fechas_bloqueadas') not in self.data:
            return list(self.instance.fechas_bloqueadas or [])
        crudo = self.cleaned_data.get('fechas_bloqueadas') or ''
        fechas = set()
        for trozo in crudo.split(','):
            trozo = trozo.strip()
            if not trozo:
                continue
            try:
                fechas.add(date.fromisoformat(trozo))
            except ValueError:
                raise forms.ValidationError(f'«{trozo}» no es una fecha válida.')
        return [d.isoformat() for d in sorted(fechas)]

    def save(self, commit=True):
        self.instance.fechas_bloqueadas = self.cleaned_data['fechas_bloqueadas']
        return super().save(commit=commit)

    def clean(self):
        """Traduce el checkbox del formulario al modo que guarda el modelo.

        Las fechas se conservan aunque se desmarque el checkbox: el modo lo decide
        `rango_tipo`, así que quedan guardadas sin efecto y volver a marcarlo no
        obliga a escribirlas otra vez.
        """
        cleaned = super().clean()
        usa_fechas = bool(cleaned.get('rango_por_fechas'))
        self.instance.rango_tipo = (
            EventType.RANGO_FECHAS if usa_fechas else EventType.RANGO_ROLLING
        )
        if not usa_fechas:
            return cleaned

        inicio = cleaned.get('rango_fecha_inicio')
        fin = cleaned.get('rango_fecha_fin')
        if not inicio:
            self.add_error('rango_fecha_inicio', 'Indica desde qué día se puede reservar.')
        if not fin:
            self.add_error('rango_fecha_fin', 'Indica hasta qué día se puede reservar.')
        if inicio and fin and fin < inicio:
            self.add_error('rango_fecha_fin', 'La fecha final no puede ser anterior a la inicial.')
        return cleaned
