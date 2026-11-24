"""Prueba HTTP real Django -> Nginx, sin VPS, Redis ni datos de producción."""

import io
import shutil
import socket
import subprocess
import tempfile
import time
from datetime import date
from pathlib import Path
from unittest import skipUnless
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.test import LiveServerTestCase, override_settings
from django.urls import reverse
from PIL import Image
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Analisis, Muestra, Usuario
from .services.media_derivados import fuente, generar_derivados


@skipUnless(shutil.which("nginx"), "Requiere Nginx local (CI Linux)")
class NginxMediaTransportTests(LiveServerTestCase):
    def test_webp_real_through_production_proxy(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            media = raiz / "media"
            with override_settings(MEDIA_ROOT=media):
                owner = Usuario.objects.create_user("nginx-owner", "nginx-owner@example.com", "Pass123!")
                other = Usuario.objects.create_user("nginx-other", "nginx-other@example.com", "Pass123!")
                admin = Usuario.objects.create_superuser("nginx-admin", "nginx-admin@example.com", "Pass123!")
                muestra = Muestra.objects.create(fk_usuario=owner, codigo="NGINX",
                                                 punto_monitoreo="QA", fecha_colecta=date(2026, 11, 24))
                analisis = Analisis.objects.create(
                    fk_usuario=owner, fk_muestra=muestra, modelo_version="v1", canal_led="BLANCO",
                    estado="COMPLETADO", ruta_imagen_original="analisis/originales/qa.png",
                )
                original = Path(analisis.ruta_imagen_original.path)
                original.parent.mkdir(parents=True)
                with Image.new("RGB", (2400, 1200), "blue") as img:
                    img.save(original)
                _, huella = fuente(analisis, "original")
                self.assertTrue(generar_derivados(analisis.pk, "original", huella))

                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", 0))
                    port = sock.getsockname()[1]
                config = (Path(__file__).resolve().parents[2] / "docker/nginx.conf").read_text()
                # Solo sustituir la topología Docker por loopback y almacenamiento temporal.
                config = config.replace("listen 80 default_server;", f"listen 127.0.0.1:{port} default_server;")
                # proxy_pass con variable necesita resolver para nombres DNS;
                # el LiveServer local escucha IPv4, usar IP numérica sin DNS.
                config = config.replace("backend:8000", f"127.0.0.1:{self.server_thread.port}")
                config = config.replace("alias /var/www/media/;", f'alias "{media.as_posix()}/";')
                config = config.replace("resolver 127.0.0.11 valid=1s ipv6=off;", "")
                paths = "\n".join(f"{name}_temp_path {raiz.as_posix()}/{name};"
                                  for name in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"))
                conf = raiz / "nginx.conf"
                conf.write_text(
                    f"pid {raiz.as_posix()}/nginx.pid; error_log {raiz.as_posix()}/error.log; "
                    "daemon off; worker_processes 1; events {} http { "
                    "include /etc/nginx/mime.types; default_type application/octet-stream; "
                    f"access_log off; {paths}\n{config}\n}}",
                    encoding="utf-8",
                )
                cmd = ["nginx", "-p", str(raiz), "-c", str(conf)]
                subprocess.run([*cmd, "-t"], check=True, capture_output=True)
                process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    for _ in range(50):
                        try:
                            with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                                break
                        except OSError:
                            time.sleep(0.1)
                    else:
                        self.fail("Nginx no arrancó: " + (raiz / "error.log").read_text())

                    def get(path, user=None):
                        headers = {}
                        if user:
                            headers["Authorization"] = "Bearer " + str(RefreshToken.for_user(user).access_token)
                        req = Request(f"http://127.0.0.1:{port}{path}", headers=headers)
                        try:
                            response = urlopen(req, timeout=10)
                        except HTTPError as error:
                            response = error
                        except URLError as error:
                            self.fail(str(error))
                        with response:
                            return response.status, response.headers, response.read()

                    for variante, size in (("thumb", (480, 240)), ("preview", (1600, 800))):
                        url = reverse("analisis-private-media-derivado", args=[analisis.pk, "original", variante])
                        self.assertEqual(get(url)[0], 401)
                        self.assertEqual(get(url, other)[0], 404)
                        for user in (owner, admin):
                            status, headers, body = get(url, user)
                            self.assertEqual(status, 200)
                            self.assertEqual(headers["Content-Type"], "image/webp")
                            self.assertEqual(headers["X-Image-Width"], "2400")
                            self.assertEqual(headers["X-Image-Height"], "1200")
                            self.assertIn("no-store", headers["Cache-Control"])
                            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                            self.assertEqual(int(headers["Content-Length"]), len(body))
                            with Image.open(io.BytesIO(body)) as img:
                                self.assertEqual(img.format, "WEBP")
                                self.assertEqual(img.size, size)
                    url = reverse("analisis-private-media", args=[analisis.pk, "original"])
                    self.assertEqual(get(url, owner)[2], original.read_bytes())
                    self.assertEqual(get("/media/analisis/originales/qa.png", owner)[0], 403)
                    self.assertEqual(get("/_private_media/analisis/originales/qa.png", owner)[0], 404)
                finally:
                    process.terminate()
                    process.wait(timeout=10)
