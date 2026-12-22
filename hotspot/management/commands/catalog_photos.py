from hashlib import sha256
from pathlib import Path

import requests
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from hotspot.catalog_data import PHOTO_SOURCES
from hotspot.products import MAX_PHOTO_BYTES, Product, product_photo


def fetch_source(filename, directory):
    if directory:
        with (directory / filename).open("rb") as source:
            return source.read(MAX_PHOTO_BYTES + 1)
    url = f"https://cdn.mikrotik.com/web-assets/rb_images/{filename}"
    with requests.get(url, timeout=(5, 20), stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            raise OSError(f"HTTP {response.status_code}")
        result = bytearray()
        for chunk in response.iter_content(chunk_size=65536):
            result.extend(chunk)
            if len(result) > MAX_PHOTO_BYTES:
                raise OSError("Размер файла превышает 5 МБ.")
        return result


class Command(BaseCommand):
    help = "Добавить недостающие фото трёх исходных моделей MikroTik в каталог"

    def add_arguments(self, parser):
        parser.add_argument("--directory", type=Path, help="Папка с проверенными файлами WebP от производителя")

    def handle(self, *args, **options):
        failed = []
        added = 0
        for model, (filename, digest) in PHOTO_SOURCES.items():
            empty = Product.objects.filter(model=model, photo__isnull=True)
            if not empty.exists():
                continue
            try:
                raw = fetch_source(filename, options["directory"])
                if sha256(raw).hexdigest() != digest:
                    raise OSError("Файл отличается от проверенного оригинала.")
                added += empty.update(photo=product_photo(raw))
            except (OSError, ValidationError) as exc:
                self.stderr.write(f"{model} · {exc}")
                failed.append(model)
        self.stdout.write(f"Добавлено фотографий — {added}.")
        if failed:
            raise CommandError("Не удалось загрузить фото " + ", ".join(failed))
