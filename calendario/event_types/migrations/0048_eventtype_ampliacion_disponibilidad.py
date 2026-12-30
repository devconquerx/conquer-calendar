from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('event_types', '0047_eventtype_permite_doble_reserva'),
    ]

    operations = [
        migrations.AddField(
            model_name='eventtype',
            name='ampliar_disponibilidad',
            field=models.BooleanField(
                default=False,
                verbose_name='Abrir más días si queda poca disponibilidad',
            ),
        ),
        migrations.AddField(
            model_name='eventtype',
            name='ampliacion_umbral_slots',
            field=models.PositiveIntegerField(
                default=0,
                verbose_name='Ampliar cuando queden estos slots o menos',
                help_text='Horarios distintos disponibles en el rango normal, no plazas por organizador.',
            ),
        ),
        migrations.AddField(
            model_name='eventtype',
            name='ampliacion_dias',
            field=models.PositiveSmallIntegerField(
                default=3,
                validators=[MinValueValidator(1), MaxValueValidator(365)],
                verbose_name='Días adicionales que se abren',
                help_text='Se añaden una sola vez al rango normal, aunque no aporten suficientes slots.',
            ),
        ),
    ]
