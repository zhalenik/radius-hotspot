from io import BytesIO

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from PIL import Image, ImageOps


MAX_PHOTO_BYTES = 5 * 1024 * 1024


def product_photo(data):
    """Keep only a resized, opaque JPEG. Never expose uploaded bytes directly."""
    if len(data) > MAX_PHOTO_BYTES:
        raise ValidationError("Размер фото не должен превышать 5 МБ.")
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as image:
            if image.width * image.height > 16_000_000 or getattr(image, "is_animated", False):
                raise ValidationError("Выберите одно фото до 16 мегапикселей.")
            image.thumbnail((1600, 1200), Image.Resampling.LANCZOS)
            rgb = ImageOps.exif_transpose(image).convert("RGBA")
            clean = Image.new("RGB", rgb.size, "white")
            clean.paste(rgb, mask=rgb.getchannel("A"))
            result = BytesIO()
            clean.save(result, "JPEG", quality=90, optimize=True)
            return result.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValidationError("Не удалось открыть фото. Загрузите JPEG, PNG или WebP.") from exc


class Product(models.Model):
    title = models.CharField("Название в карточке", max_length=140)
    model = models.CharField("Модель", max_length=96, unique=True)
    url = models.URLField("Страница на сайте производителя", max_length=500)
    photo = models.BinaryField(null=True, blank=True)
    mesh_band = models.CharField("Mesh Эфира", max_length=4, blank=True, default="", choices=[
        ("", "Не заявлено"), ("2.4", "Кабель или Wi-Fi 2,4 ГГц"), ("5", "Кабель или Wi-Fi 5 ГГц"),
    ])
    price = models.PositiveIntegerField("Цена, ₽", validators=[MinValueValidator(1)])
    stock = models.PositiveIntegerField("Остаток, шт.", default=0)
    arrival = models.DateField("Дата поступления", blank=True, null=True)
    discount = models.PositiveSmallIntegerField("Скидка, %", default=0, validators=[MaxValueValidator(99)])
    promo_start = models.DateField("Начало акции", blank=True, null=True)
    promo_end = models.DateField("Конец акции включительно", blank=True, null=True)
    active = models.BooleanField("Показывать в каталоге", default=True)
    grams = models.PositiveIntegerField("Вес, г", blank=True, null=True, validators=[MinValueValidator(1)])
    length_cm = models.PositiveSmallIntegerField("Длина, см", blank=True, null=True, validators=[MinValueValidator(1)])
    width_cm = models.PositiveSmallIntegerField("Ширина, см", blank=True, null=True, validators=[MinValueValidator(1)])
    height_cm = models.PositiveSmallIntegerField("Высота, см", blank=True, null=True, validators=[MinValueValidator(1)])

    class Meta:
        ordering = ["price", "pk"]
        verbose_name = "устройство"
        verbose_name_plural = "Устройства"
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gt=0, discount__lt=100), name="product_price_valid"),
            models.CheckConstraint(condition=models.Q(promo_start__lte=models.F("promo_end")), name="product_promo_dates"),
        ]

    def __str__(self):
        return self.title

    def clean(self):
        if self.promo_start and self.promo_end and self.promo_end < self.promo_start:
            raise ValidationError({"promo_end": "Дата окончания акции раньше даты начала."})
        if self.url and not self.url.lower().startswith(("https://", "http://")):
            raise ValidationError({"url": "Укажите адрес страницы производителя."})

    @property
    def active_discount(self):
        today = timezone.localdate()
        if self.promo_start and self.promo_start > today or self.promo_end and self.promo_end < today:
            return 0
        return self.discount

    @property
    def current_price(self):
        return max(1, (self.price * (100 - self.active_discount) + 50) // 100)


class ProductSpec(models.Model):
    product = models.ForeignKey(Product, related_name="specs", on_delete=models.CASCADE)
    text = models.CharField("Характеристика", max_length=280)
    key = models.BooleanField("Ключевое преимущество", default=False)
    position = models.PositiveSmallIntegerField("Порядок", default=0)

    class Meta:
        ordering = ["position", "pk"]
        verbose_name = "характеристика"
        verbose_name_plural = "Характеристики"

    def __str__(self):
        return self.text
