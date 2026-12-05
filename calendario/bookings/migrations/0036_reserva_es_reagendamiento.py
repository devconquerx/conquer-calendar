from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('bookings', '0035_bloqueo_telefono')]
    operations = [
        migrations.AddField(
            model_name='reserva',
            name='es_reagendamiento',
            field=models.BooleanField(default=False),
        ),
    ]
