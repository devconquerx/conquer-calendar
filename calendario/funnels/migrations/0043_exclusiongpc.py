from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('funnels', '0042_retirar_welcome')]
    operations = [
        migrations.CreateModel(name='ExclusionGPC', fields=[
            ('clave', models.CharField(max_length=64, primary_key=True, serialize=False)),
            ('creada', models.DateTimeField(auto_now_add=True)),
        ]),
    ]
