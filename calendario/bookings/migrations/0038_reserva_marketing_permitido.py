from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('bookings', '0037_reserva_meta_directo')]
    operations = [
        migrations.AddField(model_name='reserva', name='marketing_permitido',
                            field=models.BooleanField(null=True)),
    ]
