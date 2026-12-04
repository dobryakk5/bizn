"""SEO и загрузка проходят через обычный scan_company."""

from app.scanner import site_audit
from app.scanner.runner import scan_company
from tests.fixture_server import FixtureHandler, FixtureServer


class AuditHandler(FixtureHandler):
    def end_headers(self) -> None:
        if getattr(self, "path", "") == "/contacts/":
            self.send_header("Link", '</present.html>; rel="canonical"')
            self.send_header("X-Robots-Tag", "Googlebot: noindex, nofollow")
        super().end_headers()


async def test_scan_reports_seo_and_speed_without_submitting(browser_pool, tmp_path, monkeypatch) -> None:
    (tmp_path / "index.html").write_text("""
        <html><head><link rel="canonical" href="/missing-canonical">
        <meta name="robots" content="noindex, follow"></head><body>
        <a href="/gone">Broken</a>
        <a href="/present.html">Present</a>
        <a href="/checkout?add=1">Заказать звонок</a>
        <a href="/missing.html?action=order">Заказать звонок</a>
        <a href="/contacts/">Contacts</a>
        <form action="/checkout" method="post"><button>Order</button></form>
        </body></html>
    """)
    (tmp_path / "present.html").write_text("OK")
    (tmp_path / "contacts").mkdir()
    (tmp_path / "contacts" / "index.html").write_text("""
        <html><head><link rel="canonical" href="/contacts/"></head><body>Contacts</body></html>
    """)
    (tmp_path / "robots.txt").write_text("""
        User-agent: *
        Disallow: /*
        Allow: /contacts/$
        User-agent: Googlebot
        Allow: /
        User-agent: Yandex
        Allow: /
        User-agent: YandexBot
        Disallow: /*
        Allow: /contacts/$
    """)
    # Низкий порог делает проверку реального браузерного замера воспроизводимой.
    monkeypatch.setitem(site_audit.SPEED_LIMITS_MS, "dom_content_loaded_ms", 0)

    with FixtureServer(tmp_path, AuditHandler) as server:
        result = await scan_company(browser_pool, company_id=1, scan_id=704, url=f"{server.base_url}/")
        assert not server.received_posts
        assert not any("checkout" in page.url or "action=" in page.url for page in result.pages)
        assert {issue.evidence["target"] for issue in result.issues if issue.issue_type == "BROKEN_LINK"} == {
            f"{server.base_url}/gone",
        }
        by_type = {issue.issue_type: issue for issue in result.issues}
        assert by_type["CANONICAL_TARGET"].evidence["target"] == f"{server.base_url}/missing-canonical"
        assert by_type["CANONICAL_CONFLICT"].page_url == f"{server.base_url}/contacts/"
        noindex = {
            issue.page_url: issue.evidence["directives"]
            for issue in result.issues if issue.issue_type == "PAGE_NOINDEX"
        }
        assert noindex == {
            f"{server.base_url}/": {"robots": ["meta"]},
            f"{server.base_url}/contacts/": {"googlebot": ["X-Robots-Tag"]},
        }
        assert by_type["ROBOTS_DISALLOW"].evidence["bots"] == {"yandex": "/*"}
        assert by_type["SLOW_PAGE"].evidence["timings_ms"]["dom_content_loaded_ms"] > 0
