"""Read-only local HTTP server; never serves the checkout or accepts orders."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

WEB = Path(__file__).parent / "web"
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


def handler_for(report):
    class MonitorHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/api/report":
                self.send_report()
            elif path in ASSETS:
                name, content_type = ASSETS[path]
                try:
                    body = (WEB / name).read_bytes()
                except OSError:
                    self.send_error(503, "Monitor assets unavailable")
                else:
                    self.send_body(200, content_type, body)
            else:
                self.send_error(404)

        def send_report(self):
            try:
                body = report.read_bytes()
                if not isinstance(json.loads(body), dict):
                    raise TypeError("Expected a JSON object")
            except FileNotFoundError:
                self.report_error(
                    404, "Отчёт ещё не создан. Запустите исторический тест."
                )
            except OSError:
                self.report_error(503, "Сервер не смог прочитать файл отчёта.")
            except (TypeError, ValueError):
                self.report_error(
                    422, "Файл отчёта повреждён. Повторите исторический тест."
                )
            else:
                self.send_body(200, "application/json", body)

        def report_error(self, status, message):
            self.send_body(
                status, "application/json", json.dumps({"error": message}).encode()
            )

        def log_message(self, format, *args):
            try:
                super().log_message(format, *args)
            except (OSError, ValueError):
                # BaseHTTPRequestHandler writes the access log before the response headers.
                # The monitor must still reply if its launcher has closed stderr.
                pass

        def send_body(self, status, content_type, body):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy", "default-src 'self'; frame-ancestors 'self'"
            )
            self.end_headers()
            self.wfile.write(body)

    return MonitorHandler


def serve(host, port, report):
    with ThreadingHTTPServer((host, port), handler_for(report)) as server:
        print(f"AI Trading Lab listening on {host}:{server.server_port}", flush=True)
        server.serve_forever()
