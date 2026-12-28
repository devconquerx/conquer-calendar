"""Retira el copy heredado sin modificar los textos publicados ni los experimentos."""
import json
from pathlib import Path

from django.db import migrations


def retirar_welcome(apps, schema_editor):
    formularios = apps.get_model('funnels', 'FunnelForm').objects.using(schema_editor.connection.alias)
    semillas = Path(__file__).resolve().parents[1] / 'seed_data'
    for f in formularios.select_for_update():
        cfg = f.config or {}
        landing = cfg.get('landing') or {}
        video = cfg.get('video') or {}
        if not landing.get('title'):
            continue
        cambio = 'welcome' in cfg
        cfg.pop('welcome', None)
        # Solo durante la migración: fijar los rótulos que antes aportaba
        # el tema. GE usa el texto inglés de su propia página de registro.
        faltan = [k for k in ('title', 'subtitle') if not video.get(k)]
        if faltan:
            archivo = semillas / (f.slug.replace('-', '_') + '.json')
            if f.slug == 'languages-ge':
                origen = landing
            elif archivo.is_file():
                origen = json.loads(archivo.read_text(encoding='utf-8'))['config'].get('video', {})
                if not video and origen:
                    video = dict(origen)
            else:
                origen = {}
            for clave in faltan:
                if origen.get(clave):
                    video[clave] = origen[clave]
                    cfg['video'] = video
                    cambio = True
        if cambio:
            f.save(update_fields=['config'])


class Migration(migrations.Migration):
    dependencies = [('funnels', '0041_codigos_pruebas_landing')]
    operations = [migrations.RunPython(retirar_welcome, migrations.RunPython.noop)]
