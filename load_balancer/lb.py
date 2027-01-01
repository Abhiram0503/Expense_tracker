from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import itertools
import threading
import time
import urllib.error
import urllib.request

BACKENDS = [
    "http://127.0.0.1:5000",
    "http://127.0.0.1:5050",
]
healthy_backends = list(BACKENDS)
backend_index = 0
backend_lock = threading.Lock()

HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


opener = urllib.request.build_opener(NoRedirectHandler)

def health_check_loop(interval=5):
    global healthy_backends
    while True:
        alive = []
        for url in BACKENDS:
            try:
                with urllib.request.urlopen(f"{url}/login", timeout=2) as response:
                    if response.status == 200:
                        alive.append(url)
            except Exception:
                pass

        with backend_lock:
            if alive != healthy_backends:
                print(f"[health] healthy backends: {alive}")
            healthy_backends = alive

        time.sleep(interval)

def next_backend():
    global backend_index
    with backend_lock:
        if not healthy_backends:
            return None
        backend = healthy_backends[backend_index % len(healthy_backends)]
        backend_index += 1
        return backend


class Server(BaseHTTPRequestHandler):
    def _forward(self, method):
        backend = next_backend()
        if backend is None:
            self.send_error(503, "Service Unavailable: no healthy backends")
            return

        print(f"[{backend}] {method} {self.path} from {self.client_address[0]}")
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length) if content_length > 0 else None

        headers = {
            key: value
            for key, value in self.headers.items()
            if key.lower() not in HOP_BY_HOP_HEADERS and key.lower() != "host"
        }

        target_url = f"{backend}{self.path}"
        req = urllib.request.Request(
            target_url, data=body, headers=headers, method=method
        )

        try:
            resp = opener.open(req)
            status = resp.status
            resp_headers = resp.headers.items()
            resp_body = resp.read()
            resp.close()
        except urllib.error.HTTPError as err:
            status = err.code
            resp_headers = err.headers.items()
            resp_body = err.read()
            err.close()
        except Exception as err:
            self.send_error(502, f"Bad Gateway ({backend}): {err}")
            return

        self.send_response(status)
        for key, value in resp_headers:
            lower_key = key.lower()
            if lower_key in HOP_BY_HOP_HEADERS or lower_key == "content-length":
                continue
            self.send_header(key, value)
        self.send_header("X-Backend-Server", backend)
        self.send_header("Content-Length", str(len(resp_body)))
        self.end_headers()
        self.wfile.write(resp_body)

    def do_GET(self):
        self._forward("GET")

    def do_POST(self):
        self._forward("POST")


if __name__ == "__main__":
    checker = threading.Thread(target=health_check_loop, daemon=True)
    checker.start()

    server = ThreadingHTTPServer(("", 5555), Server)
    print(f"Round-robin proxy on http://127.0.0.1:5555 -> {BACKENDS}")
    server.serve_forever()

