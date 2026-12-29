from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('event_types', '0046_eventtype_nombre_publico'),
    ]

    operations = [
        migrations.AddField(
            model_name='eventtype',
            name='permite_doble_reserva',
            field=models.BooleanField(
                default=False,
                verbose_name='¿Permite doble reserva?',
                help_text=(
                    'Permite solapar reservas sin depender del título. Máximo dos reservas '
                    'por organizador con la misma hora de inicio. Sustituye las reglas por palabras.'
                ),
            ),
        ),
    ]
