from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('bookings', '0036_reserva_es_reagendamiento')]
    operations = [
        migrations.AddField(
            model_name='reserva', name='meta_directo',
            field=models.CharField(max_length=12, null=True, blank=True),
        ),
    ]
