from django.db import migrations


def publish_optimal(apps, schema_editor):
    plans = apps.get_model("hotspot", "Plan").objects.using(schema_editor.connection.alias)
    base = plans.filter(title="Базовый").values("sms", "sms_limit").first()
    plans.get_or_create(
        title="Оптимальный",
        defaults={
            "monthly": 69900,
            "hotspots": 1,
            "protected": 1,
            "mesh": True,
            "point_limit": 2,
            "conditions": "Расширьте гостевую сеть на второй зал. Подключите точку доступа к маршрутизатору по кабелю или Wi-Fi.",
            **(base or {}),
        },
    )


class Migration(migrations.Migration):
    dependencies = [("hotspot", "0021_basic_plan")]
    operations = [migrations.RunPython(publish_optimal, migrations.RunPython.noop)]
