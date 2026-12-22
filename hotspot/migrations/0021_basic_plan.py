from django.db import migrations


def basic_plan(apps, schema_editor):
    plans=apps.get_model('hotspot','Plan').objects.using(schema_editor.connection.alias)
    public=plans.filter(title='Хотспот',archived=False,promo=False,trial=False,monthly__gt=0)
    limits=dict(hotspots=1,protected=1,point_limit=1,mesh=False)
    if public.exists() and plans.filter(title='Базовый').exists():
        raise RuntimeError('Название «Базовый» уже занято. Переименуйте конфликтующий тариф перед миграцией.')
    public.update(title='Базовый',**limits)
    plans.filter(trial=True).update(**limits)


class Migration(migrations.Migration):
    dependencies=[('hotspot','0020_trial')]
    operations=[migrations.RunPython(basic_plan,migrations.RunPython.noop)]
