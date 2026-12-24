from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('leads', '0008_lead_marketing_permitido')]
    operations = [
        migrations.AddField(model_name='lead', name='alta_email',
                            field=models.CharField(max_length=32, null=True, editable=False)),
    ]
