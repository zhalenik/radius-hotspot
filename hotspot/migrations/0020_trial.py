from django.db import migrations, models


def publish_trial(apps, schema_editor):
    plans=apps.get_model('hotspot','Plan').objects.using(schema_editor.connection.alias)
    plans.filter(title='Старт',monthly=0).update(promo=True)
    paid=plans.filter(monthly__gt=0,archived=False,promo=False,hotspots__gt=0)
    source=paid.filter(title='Хотспот').first() or paid.order_by('monthly','pk').first()
    fields=('hotspots','protected','point_limit','mesh','sms_limit','sms','conditions')
    limits={field:getattr(source,field) for field in fields} if source else {}
    title='Пробный период'
    suffix=1
    while plans.filter(title=title).exists():
        suffix+=1
        title=f'Пробный период · {suffix}'
    plans.create(title=title,monthly=0,promo=True,trial=True,**limits)


class Migration(migrations.Migration):
    dependencies=[('hotspot','0019_hotspot_subscription')]
    operations=[
        migrations.AddField(model_name='plan',name='trial',field=models.BooleanField(
            verbose_name='Пробный период',default=False,editable=False)),
        migrations.AddConstraint(model_name='plan',constraint=models.UniqueConstraint(
            fields=['trial'],condition=models.Q(trial=True),name='one_trial_plan')),
        migrations.AddConstraint(model_name='plan',constraint=models.CheckConstraint(
            condition=models.Q(trial=False)|models.Q(promo=True,monthly=0),name='trial_is_free_and_hidden')),
        migrations.RunPython(publish_trial,migrations.RunPython.noop),
    ]
