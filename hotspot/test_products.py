from datetime import timedelta
from hashlib import sha256
from io import BytesIO, StringIO
from unittest.mock import patch

from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command, CommandError
from django.test import TestCase
from django.utils import timezone
from PIL import Image

from .catalog_data import PHOTO_SOURCES
from .products import Product, product_photo


def png():
    source = BytesIO()
    Image.new("RGBA", (40, 30), (10, 20, 30, 0)).save(source, "PNG")
    return source.getvalue()


class CatalogTests(TestCase):
    def test_seed(self):
        for model in PHOTO_SOURCES:
            product = Product.objects.get(model=model)
            product.full_clean()
            self.assertTrue(product.active)
            self.assertEqual(product.stock, 1)
            self.assertEqual(product.current_price, product.price)
            self.assertIn(product.specs.filter(key=True).count(), (2, 3))
            self.assertGreater(product.specs.count(), 10)

    def test_catalog_update_preserves_merchandising(self):
        from importlib import import_module
        from django.apps import apps
        from django.db import connection
        update = import_module("hotspot.migrations.0023_mesh_catalog").refresh_catalog
        self.assertEqual(dict(Product.objects.values_list("model", "price")), {
            "RB941-2nD": 3590, "RB951Ui-2nD": 5990, "RB951Ui-2HnD": 6290,
            "RBmAP2nD": 6490, "RBOmniTikPG-5HacD": 17190,
        })
        self.assertEqual(Product.objects.filter(mesh_band="2.4").count(), 4)
        self.assertEqual(Product.objects.get(mesh_band="5").model, "RBOmniTikPG-5HacD")
        for code in ("RB941-2nD", "RBmAP2nD"):
            item = Product.objects.get(model=code)
            k = item.specs.filter(key=True).first()
            k.text = "Своя характеристика"
            k.save()
            count = item.specs.count()
            Product.objects.filter(pk=item.pk).update(active=False, stock=0, discount=5, price=8001)
            update(apps, connection.schema_editor())
            item.refresh_from_db()
            self.assertEqual((item.active, item.stock, item.discount, item.price), (False, 0, 5, 8001))
            self.assertEqual(item.specs.count(), count)
            self.assertTrue(item.specs.filter(key=True, text=k.text).exists())

    def test_discount_boundaries(self):
        today = timezone.localdate()
        item = Product.objects.first()
        item.price = 101
        item.discount = 50
        item.promo_start = item.promo_end = today
        item.full_clean()
        self.assertEqual(item.current_price, 51)
        item.promo_end = None
        item.promo_start += timedelta(days=1)
        self.assertEqual(item.current_price, 101)
        item.promo_end = today - timedelta(days=1)
        with self.assertRaises(ValidationError):
            item.full_clean()
        item.promo_start = None
        self.assertEqual(item.current_price, 101)
        item.discount = 100
        with self.assertRaises(ValidationError):
            item.full_clean()

    def test_photo_conversion(self):
        with self.assertRaises(ValidationError):
            product_photo(b"<html>")
        jpeg = product_photo(png())
        with Image.open(BytesIO(jpeg)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.getpixel((1, 1)), (255, 255, 255))
        self.assertTrue(product_photo(jpeg).startswith(b"\xff\xd8"))

    @patch("hotspot.management.commands.catalog_photos.fetch_source")
    def test_command_digests_and_idempotence(self, fetch):
        body = png()
        product = Product.objects.first()
        fetch.return_value = body
        options = {"stdout": StringIO(), "stderr": StringIO()}
        with self.assertRaises(CommandError):
            call_command("catalog_photos", **options)
        self.assertFalse(Product.objects.exclude(photo=None).exists())
        with patch.dict(PHOTO_SOURCES, {product.model: ("test.webp", sha256(body).hexdigest())}, clear=True):
            fetch.reset_mock()
            call_command("catalog_photos", **options)
            call_command("catalog_photos", **options)
            self.assertEqual(fetch.call_count, 1)
        product.refresh_from_db()
        self.assertEqual(bytes(product.photo), product_photo(body))


class CatalogAdminTests(TestCase):
    root = "/system/hotspot/product/"

    def setUp(self):
        user = User.objects.create(username="catalog_admin", is_superuser=True, is_staff=True)
        self.client.force_login(user)

    def post_data(self, **overrides):
        data = {
            "title": "Router", "model": "ABC-12", "url": "https://example.com/abc",
            "price": "1200", "discount": "0", "stock": "2", "active": "on",
            "specs-TOTAL_FORMS": "1", "specs-INITIAL_FORMS": "0",
            "specs-0-text": "USB", "specs-0-key": "on", "specs-0-position": "10",
        }
        data.update(overrides)
        return data

    def test_create_edit_delete(self):
        self.assertEqual(self.client.get(self.root).status_code, 200)
        self.assertEqual(self.client.get(self.root + "add/").status_code, 200)
        response = self.client.post(self.root + "add/", self.post_data(
            image=SimpleUploadedFile("test.png", png(), content_type="image/png")
        ))
        self.assertEqual(response.status_code, 302)
        item = Product.objects.get(model="ABC-12")
        self.assertEqual(bytes(item.photo), product_photo(png()))
        link = self.root + str(item.pk) + "/"
        self.assertContains(self.client.get(link + "change/"), 'name="stock_snapshot" value="2"')
        spec = item.specs.get()
        values = self.post_data(**{"specs-INITIAL_FORMS": "1", "specs-0-id": str(spec.pk),
                                   "specs-0-text": "USB 3", "stock_snapshot": "2", "stock": "4"})
        self.assertEqual(self.client.post(link + "change/", values).status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.stock, 4)
        self.assertEqual(item.specs.get().text, "USB 3")
        self.assertEqual(bytes(item.photo), product_photo(png()))
        # A concurrent checkout consumed one item after opening the editor.
        Product.objects.filter(pk=item.pk).update(stock=3)
        values.update(stock_snapshot="4", price="1500")
        response = self.client.post(link + "change/", values)
        self.assertContains(response, "Остаток изменился")
        item.refresh_from_db()
        self.assertEqual((item.stock, item.price), (3, 1200))
        self.assertEqual(self.client.post(link + "delete/", {"post": "yes"}).status_code, 302)
        self.assertFalse(Product.objects.filter(pk=item.pk).exists())

    def test_maximum_three_highlights(self):
        data = self.post_data(**{"specs-TOTAL_FORMS": "4"})
        for n in range(1, 4):
            data.update({f"specs-{n}-text": str(n), f"specs-{n}-key": "on", f"specs-{n}-position": str(n)})
        response = self.client.post(self.root + "add/", data)
        self.assertContains(response, "не более трёх")
        self.assertFalse(Product.objects.filter(model="ABC-12").exists())

    def test_only_superusers_can_manage(self):
        staff = User.objects.create(username="catalog_staff", is_staff=True)
        staff.user_permissions.add(*Permission.objects.filter(content_type__model="product"))
        self.client.force_login(staff)
        self.assertEqual(self.client.get(self.root).status_code, 403)
        self.assertEqual(self.client.post(self.root + "add/", self.post_data()).status_code, 403)
