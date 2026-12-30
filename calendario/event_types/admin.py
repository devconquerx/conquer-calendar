from django import forms
from django.contrib import admin
from django.utils.safestring import mark_safe

from calendario.bookings.admin import ConfigCorreoEventoInline

from .models import EventType, EventTypeXHost


class EventTypeAdminForm(forms.ModelForm):
    class Meta:
        model = EventType
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['ampliacion_umbral_slots'].required = False
        self.fields['ampliacion_dias'].required = False
        campo = self.add_prefix('permite_doble_reserva')
        doble = (
            self.fields['permite_doble_reserva'].clean(self.data.get(campo))
            if self.is_bound else self.instance.permite_doble_reserva
        )
        self.fields['gcal_palabras_ignorar'].disabled = doble

    def clean_ampliacion_umbral_slots(self):
        valor = self.cleaned_data.get('ampliacion_umbral_slots')
        return self.instance.ampliacion_umbral_slots if valor is None else valor

    def clean_ampliacion_dias(self):
        valor = self.cleaned_data.get('ampliacion_dias')
        return self.instance.ampliacion_dias if valor is None else valor


@admin.register(EventType)
class EventTypeAdmin(admin.ModelAdmin):
    form = EventTypeAdminForm
    list_display = ('nombre', 'nombre_publico', 'host', 'duracion_minutos', 'slug_equipo', 'activo', 'crm_destino', 'registrar_en_academia', 'fecha_actualizacion')
    list_filter = ('activo', 'permite_doble_reserva', 'crm_destino', 'registrar_en_academia', 'academia_lms_id', 'sms_activo')
    search_fields = ('nombre', 'nombre_publico', 'host__username', 'host__email')
    readonly_fields = ('id',)
    fields = ('id', 'host', 'nombre', 'nombre_publico', 'slug', 'slug_equipo', 'descripcion', 'duracion_minutos',
              'buffer_antes_minutos', 'buffer_despues_minutos', 'aviso_minimo_minutos',
              'aviso_maximo_dias',
              'ampliar_disponibilidad', 'ampliacion_umbral_slots', 'ampliacion_dias',
              'precio', 'activo', 'crm_destino',
              'registrar_en_academia', 'academia_lms_id',
              'unico_por_invitado', 'limite_reservas', 'limite_reservas_dias', 'limite_cancelacion_horas',
              'limite_evento', 'limite_evento_dias', 'fechas_bloqueadas',
              'sms_activo', 'sms_mensaje', 'sms_usar_horas_correo',
              'sms_recordatorio_1_horas', 'sms_recordatorio_2_horas',
              'confirmacion_tipo', 'confirmacion_url',
              'permite_doble_reserva', 'gcal_palabras_ignorar')
    inlines = [ConfigCorreoEventoInline]
    actions = ('activar_registro_academia', 'desactivar_registro_academia')

    # Qué se registra en la academia se decide tipo de evento a tipo de evento, y
    # van a ser muchos: marcarlos de uno en uno desde el formulario es la clase de
    # tarea que acaba resolviéndose con un script suelto que nadie vuelve a ver.
    # Con el filtro «registrar_en_academia» de la derecha y estas dos acciones se
    # hace desde el admin, en lote, sin tocar la base a mano.
    @admin.action(description='Registrar las sesiones en la academia')
    def activar_registro_academia(self, request, queryset):
        n = queryset.update(registrar_en_academia=True)
        self.message_user(request, f'{n} tipo(s) de evento pasan a registrarse en la academia.')

    @admin.action(description='Dejar de registrar las sesiones en la academia')
    def desactivar_registro_academia(self, request, queryset):
        n = queryset.update(registrar_en_academia=False)
        self.message_user(request, f'{n} tipo(s) de evento dejan de registrarse en la academia.')

    class Media:
        js = (
            'admin/js/confirmacion_toggle.js', 'admin/js/doble_reserva.js',
            'admin/js/ampliacion_disponibilidad.js',
        )


@admin.register(EventTypeXHost)
class EventTypeXHostAdmin(admin.ModelAdmin):
    list_display = ('event_type', 'host', 'fecha_creacion')
    list_filter = ('event_type__activo',)
    search_fields = ('event_type__nombre', 'host__username', 'host__email')
