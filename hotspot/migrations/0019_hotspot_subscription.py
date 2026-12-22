from django.db import migrations


def publish(apps, schema_editor):
    plans = apps.get_model('hotspot', 'Plan').objects.using(schema_editor.connection.alias)
    if not plans.filter(archived=False,promo=False,monthly__gt=0,hotspots__gt=0).exists():
        plans.get_or_create(title='Хотспот', defaults={
            'monthly':39900, 'hotspots':1, 'protected':2, 'point_limit':5, 'mesh':True,
            'conditions':'Вход по звонку или SMS, оформление гостевых страниц, расписание и отчёты.',
        })


class Migration(migrations.Migration):
    dependencies = [('hotspot','0018_officecache')]
    operations = [migrations.RunPython(publish, migrations.RunPython.noop)]
