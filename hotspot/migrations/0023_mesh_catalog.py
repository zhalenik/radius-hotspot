from django.db import migrations, models

from hotspot.catalog_data import CATALOG_V1, HIGHLIGHTS_V2, NEW_MODELS_V2


def refresh_catalog(apps, schema_editor):
    db = schema_editor.connection.alias
    products = apps.get_model("hotspot", "Product").objects.using(db)
    Spec = apps.get_model("hotspot", "ProductSpec")
    specs = Spec.objects.using(db)

    def add_specs(product, highlights, details=()):
        specs.bulk_create([
            Spec(product=product, position=i if i <= len(highlights) else i * 10,
                 text=text, key=i <= len(highlights))
            for i, text in enumerate(highlights + details, 1)
        ])

    # Never reset prices edited in the back office, promotions, photos or stock.
    for model, _, old_price, original, _ in CATALOG_V1:
        product = products.filter(model=model).first()
        if not product:
            continue
        products.filter(pk=product.pk, mesh_band="").update(mesh_band="2.4")
        price, highlights = HIGHLIGHTS_V2[model]
        products.filter(pk=product.pk, price=old_price).update(price=price)
        previous = specs.filter(product=product, key=True)
        if tuple(previous.values_list("text", flat=True)) == original:
            previous.update(key=False)
            notes = {
                "RB951Ui-2nD": (
                    "Для USB-модема нужны совместимая модель и отдельная настройка RouterOS",
                    "Чувствительность приёмника при MCS7 −71 дБм",
                ),
                "RB951Ui-2HnD": ("Чувствительность приёмника при MCS7 −78 дБм, у hAP −71 дБм",),
            }
            add_specs(product, highlights)
            for i, text in enumerate(notes.get(model, ())):
                specs.create(product=product, text=text, position=200 + i)

    for model, title, slug, price, band, box, highlights, details in NEW_MODELS_V2:
        grams, length, width, height = box
        item, created = products.get_or_create(model=model, defaults=dict(
            title=title, url=f"https://mikrotik.com/product/{slug}", price=price,
            mesh_band=band, stock=1, grams=grams, length_cm=length, width_cm=width, height_cm=height,
        ))
        if created:
            add_specs(item, highlights, details)


class Migration(migrations.Migration):
    dependencies = [("hotspot", "0022_optimal_plan")]
    operations = [
        migrations.AddField(
            model_name="product", name="mesh_band",
            field=models.CharField(blank=True, default="", max_length=4, verbose_name="Mesh Эфира",
                                   choices=[("", "Не заявлено"), ("2.4", "Кабель или Wi-Fi 2,4 ГГц"),
                                            ("5", "Кабель или Wi-Fi 5 ГГц")]),
        ),
        migrations.RunPython(refresh_catalog, migrations.RunPython.noop),
    ]
