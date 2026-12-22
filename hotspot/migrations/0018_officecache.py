from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hotspot', '0017_order_workflow'),
    ]

    operations = [
        migrations.CreateModel(
            name='OfficeCache',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('account', models.CharField(max_length=64)),
                ('code', models.PositiveBigIntegerField()),
                ('shipment', models.PositiveBigIntegerField()),
                ('address', models.TextField()),
                ('city', models.TextField()),
                ('checked', models.DateTimeField()),
                ('seen', models.DateTimeField()),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('account', 'code'), name='unique_ozon_office')],
            },
        ),
    ]
