from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('leads', '0007_lead_crm_lead_register_id')]
    operations = [
        migrations.AddField(model_name='lead', name='marketing_permitido',
                            field=models.BooleanField(null=True)),
    ]
