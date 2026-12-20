"""Fetch the pinned offline QR reader and preserve its Apache license in the image."""
import base64,hashlib,io,tarfile,urllib.request
from pathlib import Path
payload=urllib.request.urlopen('https://registry.npmjs.org/jsqr/-/jsqr-1.4.0.tgz',timeout=40).read()
if base64.b64encode(hashlib.sha512(payload).digest()).decode()!='dxLob7q65Xg2DvstYkRpkYtmKm2sPJ9oFhrhmudT1dZvNFFTlroai3AWSpLey/w5vMcLBXRgOJsbXpdN9HzU/A==':
    raise ValueError('Invalid jsQR package')
with tarfile.open(fileobj=io.BytesIO(payload)) as tg:
    dest=Path('static/vendor')
    dest.mkdir(exist_ok=True,parents=True)
    for name,file in [('dist/jsQR.js','jsQR.js'),('LICENSE','jsQR.LICENSE')]:
        (dest/file).write_bytes(tg.extractfile('package/'+name).read())
