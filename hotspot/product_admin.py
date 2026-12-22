from django import forms
from django.contrib import admin
from django.db import models
from django.utils.html import format_html

from .products import MAX_PHOTO_BYTES, Product, ProductSpec, product_photo


class ProductForm(forms.ModelForm):
    image = forms.FileField(
        label="Загрузить фото",
        required=False,
        help_text="JPEG, PNG или WebP до 5 МБ.",
        widget=forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
    )
    stock_snapshot = forms.IntegerField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = Product
        fields = "__all__"
        widgets = {
            "stock": forms.NumberInput(attrs={"style": "width:8em"}),
            "discount": forms.NumberInput(attrs={"max": 99, "style": "width:6em"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["stock_snapshot"] = self.instance.stock

    def clean_image(self):
        uploaded = self.cleaned_data["image"]
        if uploaded:
            return product_photo(uploaded.read(MAX_PHOTO_BYTES + 1))

    def clean(self):
        data = super().clean()
        if self.instance.pk:
            # ModelAdmin.changeform_view holds an atomic transaction through save.
            stock = Product.objects.select_for_update().values_list("stock", flat=True).get(pk=self.instance.pk)
            if data.get("stock_snapshot") != stock:
                raise forms.ValidationError(
                    f"Остаток изменился. Сейчас на складе {stock} шт. Обновите страницу и проверьте количество."
                )
        if data.get("image"):
            self.instance.photo = data["image"]
        return data


class SpecSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        keys = [row for row in self.cleaned_data if row.get("key") and not row.get("DELETE")]
        if len(keys) > 3:
            raise forms.ValidationError("Отметьте не более трёх ключевых преимуществ.")


class SpecInline(admin.TabularInline):
    model = ProductSpec
    formset = SpecSet
    fields = ("position", "text", "key")
    extra = 1
    formfield_overrides = {
        models.CharField: {"widget": forms.TextInput(attrs={"style": "width:100%;min-width:16em"})},
        models.PositiveSmallIntegerField: {"widget": forms.NumberInput(attrs={"style": "width:5em"})},
    }


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    form = ProductForm
    inlines = [SpecInline]
    list_display = ("preview", "title", "model", "sale_price", "stock", "arrival", "active")
    list_display_links = ("preview", "title")
    list_filter = ("active", "mesh_band")
    search_fields = ("title", "model")
    readonly_fields = ("preview", "sale_price")
    fieldsets = (
        (None, {"fields": ("active", "title", "model", "mesh_band", "url", ("preview", "image"))}),
        ("Цена и наличие", {"fields": (("price", "sale_price"), ("stock", "arrival"), "stock_snapshot")}),
        ("Акция", {"fields": ("discount", ("promo_start", "promo_end"))}),
        ("Посылка с упаковкой", {
            "description": "Для расчёта доставки укажите вес и размеры одного устройства в упаковке.",
            "fields": ("grams", ("length_cm", "width_cm", "height_cm")),
        }),
    )

    @admin.display(description="Фото")
    def preview(self, obj):
        if not obj or not obj.pk or not obj.photo:
            return "—"
        return format_html(
            '<img src="/desk/store/photo/{}/" alt="{}" width="100" height="74" '
            'style="object-fit:contain;background:white;border-radius:8px">', obj.pk, obj.title
        )

    @admin.display(description="Цена со скидкой")
    def sale_price(self, obj):
        if not obj or not obj.price:
            return "—"
        return f"{obj.current_price:,} ₽".replace(",", " ")

    def has_module_permission(self, request, obj=None):
        return request.user.is_superuser

    has_add_permission = has_module_permission
    has_view_permission = has_module_permission
    has_change_permission = has_module_permission
    has_delete_permission = has_module_permission
