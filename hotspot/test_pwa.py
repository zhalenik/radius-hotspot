from io import BytesIO

from django.test import TestCase
from PIL import Image


class ManagerAppTests(TestCase):
    path='/desk/fulfillment/'

    def test_public_manifest_and_icons(self):
        manifest=self.client.get(self.path+'app.webmanifest')
        self.assertEqual(manifest['Content-Type'],'application/manifest+json')
        data=manifest.json()
        self.assertEqual(data['scope'],self.path)
        self.assertEqual(data['start_url'],self.path)
        self.assertEqual(data['display'],'standalone')
        self.assertEqual({i['sizes'] for i in data['icons']},{'192x192','512x512'})
        for icon in data['icons']:
            with self.subTest(icon=icon['src']):
                response=self.client.get(icon['src'])
                self.assertEqual(response['Content-Type'],'image/png')
                image=Image.open(BytesIO(response.content))
                self.assertEqual(image.format,'PNG')
                self.assertEqual('x'.join(map(str,image.size)),icon['sizes'])
                image.verify()
        self.assertEqual(self.client.get(self.path+'icon/999999.png').status_code,404)

    def test_worker_no_session_or_order_cache(self):
        worker=self.client.get(self.path+'sw.js')
        self.assertEqual(worker.status_code,200)
        self.assertIn('javascript',worker['Content-Type'])
        self.assertIn('no-cache',worker['Cache-Control'])
        self.assertFalse(worker.cookies)
        self.assertNotContains(worker,'caches.open')
        self.assertContains(worker,'notificationclick')
        self.assertContains(worker,'?open=')
        self.assertContains(worker,'Нет подключения')
        self.assertEqual(self.client.post(self.path+'sw.js').status_code,405)
