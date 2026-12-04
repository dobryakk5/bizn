"""Локальный «битый» сайт для проверки детекторов.

Даёт детерминированную мишень: заведомо известные формы, JS-ошибка,
AJAX-эндпоинт с HTTP 500 и типичный шум, который сканер обязан
проигнорировать. Так детекторы проверяются без интернета и без нагрузки
на чужие сайты.
"""
import functools
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SITE_ROOT = Path(__file__).parent / "fixtures" / "site"

# Спецэндпоинты: путь -> (HTTP-статус, тело, content-type)
SPECIAL_ROUTES: dict[str, tuple[int, bytes, str]] = {
    # реальная поломка бэкенда формы — высокий приоритет (ТЗ §17)
    "/api/prices": (500, b'{"error":"internal"}', "application/json"),
    "/ajax/order.php": (500, b'{"error":"internal"}', "application/json"),
    # типичный шум, который не должен становиться issue (ТЗ §56)
    "/favicon.ico": (404, b"", "image/x-icon"),
}


class FixtureHandler(SimpleHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 — имя задано базовым классом
        path = self.path.split("?", 1)[0]
        route = SPECIAL_ROUTES.get(path)
        if route is not None:
            status, body, content_type = route
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        """Если сюда что-то пришло — сканер нарушил запрет из ТЗ §15."""
        self.server.received_posts.append(self.path)  # type: ignore[attr-defined]
        self.send_response(500)
        self.end_headers()

    def log_message(self, *args: object) -> None:
        """Молчим, чтобы не засорять вывод тестов."""

    def handle_one_request(self) -> None:
        # Chromium штатно рвёт соединение — это не ошибка фикстуры.
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True


class FixtureServer:
    """Поднимает сайт-фикстуру на случайном порту."""

    def __init__(self, root: Path = SITE_ROOT, handler_class: type[FixtureHandler] = FixtureHandler) -> None:
        handler = functools.partial(handler_class, directory=str(root))
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._httpd.received_posts = []  # type: ignore[attr-defined]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}"

    @property
    def received_posts(self) -> list[str]:
        """POST-запросы, дошедшие до сервера. Должен всегда оставаться пустым."""
        return self._httpd.received_posts  # type: ignore[attr-defined]

    def __enter__(self) -> "FixtureServer":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)


if __name__ == "__main__":
    with FixtureServer() as server:
        print(f"фикстура: {server.base_url}")
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
