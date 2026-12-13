from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('bookings', '0038_reserva_marketing_permitido')]
    operations = [
        migrations.AddField(model_name='reserva', name='visitor_ip',
                            field=models.GenericIPAddressField(null=True, editable=False)),
    ]
