from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('event_types', '0045_eventtype_fechas_bloqueadas'),
    ]

    operations = [
        migrations.AlterField(
            model_name='eventtype',
            name='nombre',
            field=models.CharField(max_length=150, verbose_name='Título privado'),
        ),
        migrations.AddField(
            model_name='eventtype',
            name='nombre_publico',
            field=models.CharField(
                max_length=150, blank=True, default='', verbose_name='Título público',
                help_text='Si está vacío, se muestra el título privado.',
            ),
        ),
    ]
