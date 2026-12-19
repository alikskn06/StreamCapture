"""Yerel köprü HTTP sunucusu (127.0.0.1:8765).

Chrome eklentisinden gelen istekleri dinler ve on_add callback'ine iletir.
Sadece Python standart kütüphanesi kullanılır.
"""

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Allow-Private-Network": "true",
}


class _BridgeHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _make_handler(on_add, on_formats, on_focus, log):
    class BridgeHandler(BaseHTTPRequestHandler):
        server_version = "StreamCaptureBridge/2.0"
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            # Konsolsuz (--noconsole) modda stderr olmayabilir; sessiz kal.
            pass

        def _respond(self, code, payload=None):
            body = b""
            if payload is not None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(code)
                for key, value in CORS_HEADERS.items():
                    self.send_header(key, value)
                if payload is not None:
                    self.send_header(
                        "Content-Type", "application/json; charset=utf-8"
                    )
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body:
                    self.wfile.write(body)
            except Exception:
                pass

        def do_OPTIONS(self):
            self._respond(204)

        def do_GET(self):
            path = urlsplit(self.path).path.rstrip("/") or "/"
            if path == "/health":
                self._respond(
                    200,
                    {
                        "status": "ok",
                        "app": "StreamCapture",
                        "version": "2.0.0",
                    },
                )
                return
            self._respond(404, {"error": "Bulunamadi"})

        def do_POST(self):
            path = urlsplit(self.path).path.rstrip("/") or "/"
            if path not in ("/add", "/formats", "/focus"):
                self._respond(404, {"error": "Bulunamadi"})
                return
            if path == "/focus":
                if callable(on_focus):
                    try:
                        on_focus()
                    except Exception as exc:
                        log(f"Odak isteği işlenemedi: {exc}", "error")
                self._respond(200, {"status": "focused"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                length = 0
            if length <= 0 or length > 1024 * 1024:
                self._respond(400, {"error": "Gecersiz govde"})
                return
            try:
                raw = self.rfile.read(length)
                payload = json.loads(raw.decode("utf-8", errors="replace"))
            except Exception:
                self._respond(400, {"error": "Gecersiz JSON"})
                return
            if not isinstance(payload, dict):
                self._respond(400, {"error": "Gecersiz JSON"})
                return
            url = str(payload.get("url") or "").strip()
            if not url or not (
                url.startswith("http://") or url.startswith("https://")
            ):
                self._respond(400, {"error": "Gecersiz URL"})
                return
            payload["url"] = url

            # Eklentiden gelen opsiyonel çıktı tercihleri: boş/geçersizse
            # temizlenir ve config varsayılanı uygulanır.
            container_mode = str(
                payload.get("containerMode") or ""
            ).strip().lower()
            if container_mode not in ("auto", "mp4_first", "force_mp4", "mkv"):
                container_mode = ""
            payload["containerMode"] = container_mode
            audio_format = str(payload.get("audioFormat") or "").strip().lower()
            if audio_format not in ("auto", "m4a", "mp3"):
                audio_format = ""
            payload["audioFormat"] = audio_format

            if path == "/formats":
                log(f"Kalite isteği alındı: {url}", "info")
                if not callable(on_formats):
                    self._respond(500, {"error": "Format servisi yok"})
                    return
                try:
                    sonuc = on_formats(payload)
                except Exception as exc:
                    log(f"Kalite isteği işlenemedi: {exc}", "error")
                    self._respond(500, {"error": str(exc) or "Sunucu hatasi"})
                    return
                if isinstance(sonuc, dict):
                    self._respond(200, sonuc)
                else:
                    self._respond(500, {"error": "Gecersiz yanit"})
                return

            payload["format"] = str(payload.get("format") or "").strip()
            payload["formatLabel"] = str(payload.get("formatLabel") or "").strip()
            log(f"Eklentiden istek alındı: {url}", "info")
            if callable(on_add):
                try:
                    on_add(payload)
                except Exception as exc:
                    log(f"İstek işlenemedi: {exc}", "error")
                    self._respond(500, {"error": "Sunucu hatasi"})
                    return
            self._respond(200, {"status": "queued"})

    return BridgeHandler


class BridgeServer:
    """Eklenti köprüsü. start() hata durumunda çökmeden False döner."""

    def __init__(
        self,
        host="127.0.0.1",
        port=8765,
        on_add=None,
        on_log=None,
        on_formats=None,
        on_focus=None,
    ):
        self.host = host
        self.port = port
        self.on_add = on_add
        self.on_log = on_log
        self.on_formats = on_formats
        self.on_focus = on_focus
        self._server = None
        self._thread = None

    def _log(self, text, level="info"):
        if callable(self.on_log):
            try:
                self.on_log(text, level)
            except Exception:
                pass

    def _port_in_use(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.5)
        try:
            return sock.connect_ex((self.host, self.port)) == 0
        except Exception:
            return False
        finally:
            try:
                sock.close()
            except Exception:
                pass

    def start(self):
        if self._server is not None:
            return True
        if self._port_in_use():
            self._log(
                f"Köprü portu {self.host}:{self.port} zaten kullanımda "
                "(uygulama ikinci kez açık olabilir).",
                "error",
            )
            return False
        try:
            handler = _make_handler(
                self.on_add, self.on_formats, self.on_focus, self._log
            )
            server = _BridgeHTTPServer((self.host, self.port), handler)
        except OSError as exc:
            self._log(
                f"Köprü sunucusu {self.host}:{self.port} başlatılamadı: {exc}",
                "error",
            )
            return False
        except Exception as exc:
            self._log(f"Köprü sunucusu başlatılamadı: {exc}", "error")
            return False
        self._server = server
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return True

    def _serve(self):
        server = self._server
        if server is None:
            return
        try:
            server.serve_forever(poll_interval=0.3)
        except Exception:
            pass

    def stop(self):
        server = self._server
        self._server = None
        if server is None:
            return
        try:
            server.shutdown()
        except Exception:
            pass
        try:
            server.server_close()
        except Exception:
            pass
