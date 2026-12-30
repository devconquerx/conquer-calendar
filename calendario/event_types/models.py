import uuid
from datetime import date, timedelta

from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.text import slugify


class EventType(models.Model):
    host = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='event_types',
    )
    nombre = models.CharField(max_length=150, verbose_name='Título privado')
    nombre_publico = models.CharField(
        max_length=150, blank=True, default='', verbose_name='Título público',
        help_text='Si está vacío, se muestra el título privado.',
    )
    slug = models.SlugField(max_length=120)
    descripcion = models.TextField(blank=True, default='')
    duracion_minutos = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(5), MaxValueValidator(480)],
    )
    AVISO_MINIMO_CHOICES = [
        (0,   'Sin aviso mínimo'),
        (15,  '15 minutos'),
        (30,  '30 minutos'),
        (45,  '45 minutos'),
        (60,  '1 hora'),
        (120, '2 horas'),
        (180, '3 horas'),
        (1440,  '1 día'),
        (4320,  '3 días'),
        (14400, '10 días'),
    ]

    INCREMENTO_CHOICES = [
        (15, '15 minutos'),
        (20, '20 minutos'),
        (30, '30 minutos'),
        (40, '40 minutos'),
        (45, '45 minutos'),
        (60, '60 minutos'),
    ]
    incremento_inicio_minutos = models.PositiveSmallIntegerField(
        default=30,
        choices=INCREMENTO_CHOICES,
        help_text="Cada cuántos minutos aparece un slot disponible.",
    )
    buffer_antes_minutos = models.PositiveSmallIntegerField(default=0)
    buffer_despues_minutos = models.PositiveSmallIntegerField(default=0)
    aviso_minimo_minutos = models.PositiveSmallIntegerField(
        default=0,
        choices=AVISO_MINIMO_CHOICES,
    )
    aviso_maximo_dias = models.PositiveSmallIntegerField(
        default=60,
        validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text=(
            "Rango máximo (rolling) en días naturales desde hoy. El último día "
            "entra entero: con 3 días, el día de hoy+3 se abre completo a sus "
            "00:00, no hora a hora conforme avanza el reloj."
        ),
    )
    ampliar_disponibilidad = models.BooleanField(
        default=False,
        verbose_name='Abrir más días si queda poca disponibilidad',
    )
    ampliacion_umbral_slots = models.PositiveIntegerField(
        default=0,
        verbose_name='Ampliar cuando queden estos slots o menos',
        help_text='Horarios distintos disponibles en el rango normal, no plazas por organizador.',
    )
    ampliacion_dias = models.PositiveSmallIntegerField(
        default=3,
        validators=[MinValueValidator(1), MaxValueValidator(365)],
        verbose_name='Días adicionales que se abren',
        help_text='Se añaden una sola vez al rango normal, aunque no aporten suficientes slots.',
    )
    # Hasta dónde se puede reservar. Dos modos excluyentes, como en Calendly:
    #   'rolling' -> los próximos N días desde ahora mismo (aviso_maximo_dias);
    #   'fechas'  -> un rango fijo con fecha de inicio y de fin, para eventos que
    #                solo existen en una temporada concreta (una convocatoria, un
    #                curso) y que dejan de aceptar reservas al pasarse.
    # El modo por defecto es el rolling: los eventos que ya existen no cambian.
    RANGO_ROLLING = 'rolling'
    RANGO_FECHAS = 'fechas'
    RANGO_CHOICES = [
        (RANGO_ROLLING, 'Días rodantes (a partir de hoy)'),
        (RANGO_FECHAS, 'Rango de fechas concreto'),
    ]
    rango_tipo = models.CharField(
        max_length=10,
        choices=RANGO_CHOICES,
        default=RANGO_ROLLING,
        verbose_name='Tipo de rango de reserva',
    )
    rango_fecha_inicio = models.DateField(
        null=True, blank=True,
        verbose_name='Reservable desde',
        help_text="Solo se usa con el rango de fechas concreto.",
    )
    rango_fecha_fin = models.DateField(
        null=True, blank=True,
        verbose_name='Reservable hasta',
        help_text="Solo se usa con el rango de fechas concreto. Es un día inclusive.",
    )
    FORMATO_TITULO_CHOICES = [
        ('evento_invitado', 'Evento · Invitado  (ej: "Consultoría con Juan")'),
        ('invitado_evento', 'Invitado · Evento  (ej: "Juan - Consultoría")'),
    ]
    formato_titulo_gcal = models.CharField(
        max_length=20,
        choices=FORMATO_TITULO_CHOICES,
        default='evento_invitado',
        help_text="Orden del título que aparece en Google Calendar / Google Meet.",
    )
    slug_equipo = models.SlugField(max_length=120, blank=True, null=True, unique=True)
    precio = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    activo = models.BooleanField(default=True)

    class CrmDestino(models.TextChoices):
        NO_ENVIAR = 'none', 'No enviar al CRM'
        ONBOARDING = 'onboarding', 'Onboarding'
        SCHEDULE = 'schedule', 'Schedule (llamada)'

    crm_destino = models.CharField(
        max_length=20,
        choices=CrmDestino.choices,
        default=CrmDestino.NO_ENVIAR,
        verbose_name='Destino en el CRM',
        help_text=(
            "A qué tabla del CRM se envía la reserva al agendarse: 'No enviar' "
            "(default, no va al CRM), 'Onboarding', o 'Schedule' (la llamada de venta; "
            "además dispara las conversiones a redes/ActiveCampaign/Respond.io)."
        ),
    )

    # La academia lleva su propia gestión académica y necesita el histórico de
    # las sesiones: cuántas da cada profesor al mes, cuál es su media, qué uso
    # real tiene el servicio. Ese histórico no puede vivir aquí, porque las
    # reservas antiguas se acabarán limpiando.
    #
    # Va aparte de `acceso` a propósito, y en los dos sentidos: hay eventos
    # embebidos que no son gestión académica (un webinar), y hay sesiones que
    # interesa registrar sin estar embebidas. Atarlo al embebido dejaría fuera
    # justo lo segundo, que es la mayoría.
    #
    # Disponible en todos los tipos de evento; qué se marca es una decisión de
    # negocio que se va tomando sobre la marcha (ver las acciones en lote del
    # admin).
    registrar_en_academia = models.BooleanField(
        default=False,
        verbose_name='Registrar las sesiones en la academia',
        help_text=(
            'Cada reserva de este tipo de evento se envía a la academia al '
            'agendarse, y también al cancelarse o reagendarse. Es de donde salen '
            'las métricas de los profesores.'
        ),
    )

    # El LMS es multi-academia: sus cursos, sus matrículas y sus eventos de
    # calendario cuelgan todos de una `Academy`, y sus mutaciones piden un
    # `academy_id`. Desde aquí no hay forma de deducirlo, y del otro lado tampoco:
    # su `Professor` no tiene academia —solo la indirecta por `masters`, que falla
    # si no tiene másters asignados y es ambigua si los tiene de dos—, y el
    # `UserProfile` pertenece a varias a la vez. El dato que hace falta no es «la
    # academia del profesor» sino «la academia de la sesión», y el único sitio
    # donde existe sin ambigüedad es este: el tipo de evento sí es de una marca
    # concreta.
    #
    # Se guarda el id numérico porque es la clave primaria de su `Academy` y el
    # contrato de la mutación pide un entero, pero quien configura elige por
    # nombre: el número es suyo y no significa nada de este lado.
    #
    # Opcional: si se deja vacío, la sesión viaja con `academyId: null`. Eso no la
    # pierde —se guarda igual y cuenta para las métricas por profesor—, pero la
    # deja fuera de cualquier recuento por academia hasta que se rellene y se
    # reenvíe.
    class AcademiaLms(models.IntegerChoices):
        """Las `Academy` del LMS, con el id que tienen en su base de producción.

        Conquer Business (id 4) existe allí pero está en desarrollo y todavía no
        se usa, así que no se ofrece. Cuando arranque, se añade aquí y ya está.
        """
        BLOCKS = 1, 'Conquer Blocks'
        FINANCE = 2, 'Conquer Finance'
        LANGUAGES = 3, 'Conquer Languages'

    academia_lms_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        choices=AcademiaLms.choices,
        verbose_name='Academia en el LMS',
        help_text=(
            'A qué academia pertenecen estas sesiones. Vacío = la sesión se '
            'registra igual, pero no entra en los recuentos por academia.'
        ),
    )

    class ConfirmacionTipo(models.TextChoices):
        DEFAULT = 'default', 'Página de confirmación'
        URL = 'url', 'URL personalizada'

    confirmacion_tipo = models.CharField(
        max_length=10,
        choices=ConfirmacionTipo.choices,
        default=ConfirmacionTipo.DEFAULT,
        verbose_name='Redirección post-reserva',
        help_text='A dónde se lleva al invitado después de reservar.',
    )
    confirmacion_url = models.CharField(
        max_length=500,
        blank=True,
        default='',
        verbose_name='Path de confirmación',
        help_text='Path interno (ej: /conquer-blocks/confirmacion-llamada-latam/). Solo aplica si el tipo es "URL personalizada".',
    )

    unico_por_invitado = models.BooleanField(
        default=True,
        help_text="Si está activo, un mismo email (o un mismo teléfono) no puede reservar este evento dos veces mientras tenga una reserva futura confirmada.",
    )

    # Tope de reservas por invitado en una ventana móvil de días, contada por la
    # fecha de la cita (ver `bookings.services.comprobar_limite_reservas`). Los
    # dos vacíos = sin límite; o los dos o ninguno.
    limite_reservas = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1)],
        verbose_name='Máximo de reservas por invitado',
        help_text='Cuántas reservas puede tener un mismo invitado cada «días del límite». Vacío: sin límite.',
    )
    limite_reservas_dias = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1)],
        verbose_name='Días del límite',
        help_text='Tamaño de la ventana, contada por la fecha de la cita. Con 1 reserva cada 30 días, '
                  'quien tuvo cita el 10/09 no puede tener otra hasta el 10/10.',
    )
    # Cancelar a última hora no devuelve la plaza: si el propio invitado cancela
    # o reagenda con menos de estas horas de antelación, la reserva sigue
    # contando para su tope como si la hubiera tenido. Las que cancela el host
    # o el panel no cuentan nunca. Vacío = las canceladas no cuentan.
    limite_cancelacion_horas = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1)],
        verbose_name='Cancelación tardía que sigue contando (horas)',
        help_text='Si el invitado cancela o reagenda con menos de estas horas de antelación, la reserva '
                  'sigue contando para su límite. Vacío: las canceladas nunca cuentan.',
    )

    # Recordatorios por SMS al invitado (ver `bookings.sms`).
    sms_activo = models.BooleanField(
        default=False,
        verbose_name='Enviar recordatorios por SMS',
    )
    sms_mensaje = models.TextField(
        blank=True,
        default='',
        verbose_name='Mensaje del SMS',
        help_text='Vacío: se envía el mensaje por defecto. Máximo 160 caracteres, sin tildes ni emojis '
                  '(se quitan solos). Variables: {{nombre}}, {{nombre_invitado}}, {{nombre_host}}, '
                  '{{nombre_evento}}, {{fecha}}, {{hora}}, {{zona}}, {{duracion}}, {{google_meet_url}}, '
                  '{{link_reagendar}}, {{link_cancelar}}.',
    )
    sms_usar_horas_correo = models.BooleanField(
        default=True,
        verbose_name='SMS a las mismas horas que el correo',
        help_text='Usa las horas del recordatorio por correo; si el evento no tiene, 24 h y 1 h antes. '
                  'Desmárcalo para elegir otras.',
    )
    sms_recordatorio_1_horas = models.PositiveSmallIntegerField(
        null=True, blank=True, default=24,
        validators=[MinValueValidator(1)],
        verbose_name='SMS 1: horas antes',
        help_text='Solo si no usa las horas del correo. Vacío: no se envía.',
    )
    sms_recordatorio_2_horas = models.PositiveSmallIntegerField(
        null=True, blank=True, default=1,
        validators=[MinValueValidator(1)],
        verbose_name='SMS 2: horas antes',
        help_text='Solo si no usa las horas del correo. Vacío: no se envía.',
    )

    # Tope de reservas del tipo de evento entero, sumando todos los invitados y
    # todos los organizadores, en la misma ventana móvil de días (ver
    # `bookings.services.dias_llenos_evento`). Lleno el cupo, los días afectados
    # dejan de ofrecer horas. Los dos vacíos = sin límite; o los dos o ninguno.
    limite_evento = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1)],
        verbose_name='Máximo de reservas del evento',
        help_text='Cuántas reservas admite este evento en total cada «días del máximo», '
                  'sumando todos los invitados. Vacío: sin límite.',
    )
    limite_evento_dias = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1)],
        verbose_name='Días del máximo del evento',
        help_text='Tamaño de la ventana, contada por la fecha de la cita. Con 2 cada 1 día, '
                  'en cuanto un día tiene dos reservas desaparecen sus horas.',
    )

    # Días concretos en los que este evento no se ofrece, aunque los
    # organizadores tengan horas libres (festivos, cierres de una convocatoria…).
    # Es del evento, no de las personas: no toca los horarios ni el resto de sus
    # eventos. Fechas ISO (AAAA-MM-DD) en la zona del dueño del evento, la misma
    # que usa el límite de reservas del evento. Ver `dias_bloqueados`.
    fechas_bloqueadas = models.JSONField(
        default=list, blank=True,
        verbose_name='Días bloqueados',
        help_text='Fechas AAAA-MM-DD en las que este evento no ofrece horas, aunque los '
                  'organizadores estén disponibles. Cuentan en la zona del dueño del evento.',
    )

    mostrar_caja_comentarios = models.BooleanField(
        default=True,
        verbose_name='Caja de comentarios',
        help_text="Muestra el campo 'Notas (opcional)' en el formulario de reserva, tanto en la página pública como en los funnels.",
    )

    permite_doble_reserva = models.BooleanField(
        default=False,
        verbose_name='¿Permite doble reserva?',
        help_text=(
            'Permite solapar reservas sin depender del título. Máximo dos reservas '
            'por organizador con la misma hora de inicio. Sustituye las reglas por palabras.'
        ),
    )
    gcal_palabras_ignorar = models.TextField(
        blank=True,
        default='',
        verbose_name='Palabras/emojis que liberan el horario',
        help_text=(
            "Reglas free/busy: si un evento de Google Calendar contiene alguna de "
            "estas palabras o emojis en su título, NO bloqueará los horarios (se "
            "podrá agendar encima). Una por línea. Si se le quita la palabra al "
            "evento en Google Calendar, vuelve a bloquear. Solo aplica a hosts con "
            "sincronización de calendario activa. Para que las reservas de ESTE "
            "tipo de evento se puedan pisar entre sí, pon la palabra en el nombre "
            "del tipo de evento (la app nunca la añade sola al título)."
        ),
    )

    # Quién puede llegar a reservar este tipo de evento. Los dos modos son
    # excluyentes y el defecto es PUBLICO, así que los tipos que ya existen se
    # comportan exactamente igual que antes de existir este campo.
    #
    #   'publico'  -> cualquiera con el enlace, como hasta ahora;
    #   'academia' -> solo quien llegue con un token firmado por el LMS. Se usa
    #                 para embeber la página de reserva en la academia por
    #                 iframe: el LMS firma quién es el alumno y esta app se
    #                 limita a verificar la firma. Aquí NO hay copia de los
    #                 alumnos ni sincronización con el LMS; si al alumno se le
    #                 retira el acceso, el LMS deja de emitirle token y esto se
    #                 corta solo.
    #                 `transicion` es el paso intermedio: la página ya se puede
    #                 embeber en la academia, pero el enlace público sigue
    #                 funcionando. Sirve para que el LMS despliegue su iframe sin
    #                 dejar fuera a nadie; cerrar es luego cambiar a `academia`.
    ACCESO_PUBLICO = 'publico'
    ACCESO_TRANSICION = 'transicion'
    ACCESO_ACADEMIA = 'academia'
    ACCESO_CHOICES = [
        (ACCESO_PUBLICO, 'Público — cualquiera con el enlace'),
        (ACCESO_TRANSICION, 'Público, y además embebible en la academia'),
        (ACCESO_ACADEMIA, 'Solo alumnos — requiere acceso desde la academia'),
    ]
    acceso = models.CharField(
        max_length=20,
        choices=ACCESO_CHOICES,
        default=ACCESO_PUBLICO,
        verbose_name='Quién puede reservar',
        help_text=(
            "«Solo alumnos» restringe la reserva a quien entre desde la academia: "
            "la página deja de ser accesible por su enlace directo. La opción "
            "intermedia permite el embebido sin cerrar todavía el enlace, para "
            "poder hacer el cambio en dos pasos."
        ),
    )

    fecha_creacion = models.DateTimeField(auto_now_add=True)
    fecha_actualizacion = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'event_types'
        ordering = ['host_id', 'nombre']
        verbose_name = 'tipo de evento'
        verbose_name_plural = 'tipos de evento'
        constraints = [
            models.UniqueConstraint(
                fields=['host', 'nombre'],
                name='uq_event_type_host_nombre',
            ),
            models.UniqueConstraint(
                fields=['host', 'slug'],
                name='uq_event_type_host_slug',
            ),
        ]
        indexes = [
            models.Index(fields=['host', 'activo'], name='ix_event_type_host_activo'),
        ]

    @property
    def titulo_publico(self):
        return self.nombre_publico.strip() or self.nombre

    def puede_ver_titulo_privado(self, user):
        return bool(
            user and user.is_authenticated
            and (getattr(user, 'es_admin', False) or self.host_id == user.pk)
        )

    def titulo_para(self, user=None):
        """Solo el administrador y el creador pueden ver los dos títulos."""
        if self.puede_ver_titulo_privado(user):
            if self.nombre_publico.strip():
                return f'{self.nombre} (público: {self.nombre_publico.strip()})'
            return self.nombre
        return self.titulo_publico

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.nombre) or 'evento'
            self.slug = base
            i = 2
            while EventType.objects.exclude(pk=self.pk).filter(host=self.host, slug=self.slug).exists():
                self.slug = f'{base}-{i}'
                i += 1
        super().save(*args, **kwargs)

    def clean(self):
        if (self.ampliar_disponibilidad and self.rango_tipo == self.RANGO_ROLLING
                and self.aviso_maximo_dias is not None and self.ampliacion_dias is not None
                and self.aviso_maximo_dias + self.ampliacion_dias > 365):
            raise ValidationError({
                'ampliacion_dias': 'El rango normal más la ampliación no puede superar 365 días.',
            })
        if self.precio is not None and self.precio < 0:
            raise ValidationError({'precio': 'El precio no puede ser negativo.'})
        if self.rango_tipo == self.RANGO_FECHAS:
            errores = {}
            if not self.rango_fecha_inicio:
                errores['rango_fecha_inicio'] = 'Indica desde qué día se puede reservar.'
            if not self.rango_fecha_fin:
                errores['rango_fecha_fin'] = 'Indica hasta qué día se puede reservar.'
            if (self.rango_fecha_inicio and self.rango_fecha_fin
                    and self.rango_fecha_fin < self.rango_fecha_inicio):
                errores['rango_fecha_fin'] = 'La fecha final no puede ser anterior a la inicial.'
            if errores:
                raise ValidationError(errores)
        if (self.limite_reservas is None) != (self.limite_reservas_dias is None):
            campo = 'limite_reservas_dias' if self.limite_reservas_dias is None else 'limite_reservas'
            raise ValidationError({
                campo: 'Para limitar las reservas hacen falta los dos datos: cuántas y cada cuántos días.',
            })
        if self.limite_cancelacion_horas is not None and self.limite_reservas is None:
            raise ValidationError({
                'limite_cancelacion_horas': 'Solo tiene sentido con un límite de reservas por invitado.',
            })
        if (self.limite_evento is None) != (self.limite_evento_dias is None):
            campo = 'limite_evento_dias' if self.limite_evento_dias is None else 'limite_evento'
            raise ValidationError({
                campo: 'Para limitar las reservas hacen falta los dos datos: cuántas y cada cuántos días.',
            })
        self._validar_sms()

    def _validar_sms(self):
        from calendario.bookings.sms import validar_plantilla

        if self.sms_mensaje.strip():
            try:
                validar_plantilla(self.sms_mensaje)
            except ValidationError as exc:
                raise ValidationError({'sms_mensaje': exc.messages})
        if not self.sms_activo or self.sms_usar_horas_correo:
            return
        horas = [self.sms_recordatorio_1_horas, self.sms_recordatorio_2_horas]
        if not any(horas):
            raise ValidationError({
                'sms_recordatorio_1_horas': 'Indica cuántas horas antes se envía al menos un SMS.',
            })
        if horas[0] and horas[0] == horas[1]:
            raise ValidationError({
                'sms_recordatorio_2_horas': 'Los dos SMS no pueden salir a la misma hora.',
            })

    @property
    def tiene_limite_reservas(self):
        return bool(self.limite_reservas and self.limite_reservas_dias)

    @property
    def tiene_limite_evento(self):
        return bool(self.limite_evento and self.limite_evento_dias)

    @property
    def dias_bloqueados(self):
        """Los días bloqueados como fechas. Ignora lo que no sea una fecha
        válida: un valor roto metido a mano en el admin no puede tumbar el
        cálculo de huecos."""
        dias = set()
        for valor in self.fechas_bloqueadas or []:
            try:
                dias.add(date.fromisoformat(str(valor)))
            except ValueError:
                continue
        return dias

    @property
    def solo_alumnos(self):
        """La reserva exige un token firmado por el LMS de la academia."""
        return self.acceso == self.ACCESO_ACADEMIA

    @property
    def embebible(self):
        """La página se puede pintar dentro del iframe de la academia.

        Es más ancho que `solo_alumnos` a propósito: durante la transición el
        iframe tiene que funcionar mientras el enlace público sigue abierto.
        """
        return self.acceso in (self.ACCESO_ACADEMIA, self.ACCESO_TRANSICION)

    @property
    def usa_rango_de_fechas(self):
        """El evento está limitado a un rango fijo y lo tiene bien configurado.

        Las dos fechas son obligatorias en ese modo (lo valida `clean`), pero se
        comprueban igual: un objeto construido a mano o una fila vieja no deben
        acabar en una ventana a medias.
        """
        return (self.rango_tipo == self.RANGO_FECHAS
                and self.rango_fecha_inicio is not None
                and self.rango_fecha_fin is not None)

    def ventana_reservas(self, hoy_local):
        """Primer y último día reservables (ambos inclusive), en fechas locales.

        Único sitio donde se decide la ventana: lo usan tanto el cálculo de slots
        como las vistas públicas, para que el calendario no ofrezca días que
        después se rechazarían al reservar.

        Con el rango fijo el pasado se recorta igual (no se reserva ayer aunque el
        rango empiece antes), y si el rango ya terminó devuelve una ventana vacía
        —el último día cae antes que el primero—, que los consumidores traducen a
        "no hay horas".
        """
        if self.usa_rango_de_fechas:
            return max(hoy_local, self.rango_fecha_inicio), self.rango_fecha_fin
        dias = self.aviso_maximo_dias
        if self.ampliar_disponibilidad and self.rango_tipo == self.RANGO_ROLLING:
            from calendario.bookings.services import debe_ampliar_disponibilidad
            if debe_ampliar_disponibilidad(self):
                dias += self.ampliacion_dias
        return hoy_local, hoy_local + timedelta(days=dias)

    @property
    def gcal_palabras_ignorar_lista(self):
        """Reglas antiguas activas; vacía si se usa la doble reserva explícita.

        Cada línea es una regla independiente. Se ignoran líneas vacías. El
        match contra el título del evento es 'includes' (substring) e
        insensible a mayúsculas; ver `titulo_libera_horario` en services.
        """
        if self.permite_doble_reserva:
            return []
        return [
            linea.strip()
            for linea in (self.gcal_palabras_ignorar or '').splitlines()
            if linea.strip()
        ]

    def __str__(self):
        return f"{self.nombre} ({self.duracion_minutos} min)"


class EventTypeXHost(models.Model):
    # Prioridad en el reparto round-robin. Rango cerrado 0..3, donde 0 es el valor
    # centinela «excluido»: el organizador sigue en el pool y en el formulario, pero
    # no recibe reservas ni aporta sus horas a los slots que se ofrecen, hasta que
    # se le vuelva a poner un número >= 1.
    # De 1 a 3 es prioridad real: todos los organizadores nacen en PRIORIDAD_DEFECTO,
    # así que mientras nadie la toque el criterio es constante y no desempata nada
    # (el reparto se comporta exactamente igual que antes de existir este campo).
    PRIORIDAD_EXCLUIDO = 0
    PRIORIDAD_MIN = 0
    PRIORIDAD_MAX = 3
    PRIORIDAD_DEFECTO = 1

    event_type = models.ForeignKey(
        EventType,
        on_delete=models.CASCADE,
        related_name='hosts_pool',
    )
    host = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='event_types_round_robin',
    )
    prioridad = models.PositiveSmallIntegerField(
        default=PRIORIDAD_DEFECTO,
        validators=[
            MinValueValidator(PRIORIDAD_MIN),
            MaxValueValidator(PRIORIDAD_MAX),
        ],
        verbose_name='Prioridad en el round-robin',
        help_text=(
            "De 1 a 3, donde 3 es la más alta. Cuando varios organizadores están "
            "libres a la misma hora, la reserva se asigna al de mayor prioridad; a "
            "igualdad de prioridad decide el reparto de carga de siempre. "
            "0 lo deja fuera de este evento: no recibe reservas ni ofrece sus horas "
            "hasta que se le ponga un número mayor que 0."
        ),
    )
    horario = models.ForeignKey(
        'availability.Horario',
        on_delete=models.SET_NULL,
        related_name='event_types_x_hosts',
        null=True,
        blank=True,
        verbose_name='Horario que usa en este evento',
        help_text=(
            'Sin nada seleccionado usa el horario por defecto del organizador. '
            'Al asignar uno concreto, ese sustituye al de por defecto solo para '
            'este tipo de evento.'
        ),
    )
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    @property
    def excluido(self):
        """El organizador está en el pool pero apartado del reparto (prioridad 0)."""
        return self.prioridad == self.PRIORIDAD_EXCLUIDO

    class Meta:
        db_table = 'event_types_x_hosts'
        ordering = ['event_type_id', 'id']
        verbose_name = 'host de round-robin'
        verbose_name_plural = 'hosts de round-robin'
        constraints = [
            models.UniqueConstraint(
                fields=['event_type', 'host'],
                name='uq_etxh_event_type_host',
            ),
        ]
        indexes = [
            models.Index(fields=['event_type'], name='ix_etxh_event_type'),
            models.Index(fields=['host'], name='ix_etxh_host'),
        ]

    def __str__(self):
        return f"{self.event_type.nombre} ↔ {self.host.username}"


class EnlaceUnico(models.Model):
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    event_type = models.ForeignKey(
        EventType,
        on_delete=models.CASCADE,
        related_name='enlaces_unicos',
    )
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='enlaces_unicos_creados',
    )
    creado_en = models.DateTimeField(auto_now_add=True)
    usado = models.BooleanField(default=False)
    usado_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'event_type_enlaces_unicos'
        ordering = ['-creado_en']
        verbose_name = 'enlace único'
        verbose_name_plural = 'enlaces únicos'
        indexes = [
            models.Index(fields=['token'], name='ix_enlace_unico_token'),
        ]

    def __str__(self):
        return f"EnlaceUnico({self.token}) → {self.event_type.nombre}"
