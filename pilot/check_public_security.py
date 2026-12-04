"""Collect browser security observations from a list of public page URLs."""

import argparse
import csv
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Browser, Error, TimeoutError, sync_playwright


FIELDS = (
    "line", "requested_url", "final_url", "checked_at_utc", "http_status",
    "check", "result", "evidence",
)
COOKIE_NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
NETWORK_ERROR = re.compile(r"net::ERR_[A-Z0-9_]+")
MIXED_RESULTS = {
    "MixedContentBlocked": "blocked",
    "MixedContentAutomaticallyUpgraded": "upgraded",
    "MixedContentWarning": "warning",
}


def report_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return ""
    return parts._replace(netloc=parts.netloc.rsplit("@", 1)[-1], query="", fragment="").geturl()


def header_observations(headers: dict[str, str], https: bool) -> list[tuple[str, str, str]]:
    findings = []
    if https:
        hsts = headers.get("strict-transport-security", "")
        max_age = re.search(r'(?:^|;)\s*max-age\s*=\s*"?(\d+)"?\s*(?:;|$)', hsts, re.I)
        state = "missing" if not hsts else "not_enabled"
        if max_age and max_age[1].lstrip("0"):
            state = "present"
        findings.append(("hsts", state, "Strict-Transport-Security"))

    csp = headers.get("content-security-policy", "")
    xfo = headers.get("x-frame-options", "").strip().lower()
    frame_ancestors = re.search(r"(?:^|[;,])\s*frame-ancestors\s+[^\s;,]", csp, re.I)
    csp_state = "present" if csp else "missing"
    if not csp and headers.get("content-security-policy-report-only"):
        csp_state = "report_only"
    findings.append(("csp_header", csp_state, "Content-Security-Policy"))
    frame_control = "CSP frame-ancestors" if frame_ancestors else ""
    if not frame_control and xfo in {"sameorigin", "deny"}:
        frame_control = "X-Frame-Options"
    findings.append(("frame_protection_header", "present" if frame_control else "missing",
                     frame_control or "CSP frame-ancestors / X-Frame-Options: DENY or SAMEORIGIN"))
    nosniff = headers.get("x-content-type-options", "").strip().lower()
    findings.append(("nosniff_header", "present" if nosniff == "nosniff" else "missing",
                     "X-Content-Type-Options: nosniff"))
    return findings


def cookie_evidence(header: str) -> str | None:
    pair, *attributes = header.split(";")
    name, separator, _ = pair.strip().partition("=")
    if not separator or not COOKIE_NAME.fullmatch(name):
        return None
    flags = {key.strip().lower(): value.strip().lower()
             for attribute in attributes for key, _, value in [attribute.partition("=")]}
    same_site = flags.get("samesite", "unspecified")
    if same_site not in {"strict", "lax", "none", "unspecified"}:
        same_site = "invalid"
    return (f"name={name}, Secure={'secure' in flags}, HttpOnly={'httponly' in flags}, "
            f"SameSite={same_site}")


def observe(browser: Browser, url: str, timeout_ms: int, settle_ms: int):
    findings = []
    mixed = {}
    final_url = ""
    status = ""
    with browser.new_context(service_workers="block", accept_downloads=False) as context:
        # Inspect ordinary document loads. Block write requests and WebSockets.
        context.route("**/*", lambda route: route.continue_()
                      if route.request.method in {"GET", "HEAD"} else route.abort())
        context.route_web_socket("**/*", lambda route: route.close())
        page = context.new_page()
        cdp = context.new_cdp_session(page)

        def capture_issue(event):
            details = event["issue"]["details"].get("mixedContentIssueDetails")
            if details:
                result = MIXED_RESULTS.get(details["resolutionStatus"], "observed")
                resource = report_url(details["insecureURL"]) or "HTTP resource"
                source = report_url(details["mainResourceURL"])
                mixed[result, resource, source] = None

        cdp.on("Audits.issueAdded", capture_issue)
        cdp.send("Audits.enable")
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        except TimeoutError:
            findings.append(("navigation", "timeout", "DOMContentLoaded timeout"))
        except Error as error:
            match = NETWORK_ERROR.search(error.message)
            code = match[0] if match else "Browser navigation failed"
            check = "tls" if code.startswith(("net::ERR_CERT_", "net::ERR_SSL_")) else "navigation"
            findings.append((check, "error", code))
        else:
            final_url = report_url(response.url) if response else ""
            if response and final_url:
                status = response.status
                findings.append(("navigation", "loaded", f"HTTP {status}"))
                https = urlsplit(final_url).scheme == "https"
                findings.append(("https", "https" if https else "http", final_url))
                if urlsplit(url).scheme == "http" and https:
                    findings.append(("http_to_https", "ends_on_https", final_url))
                findings.extend(header_observations(response.headers, https))
                document = response.request
                while document is not None:
                    document_response = document.response()
                    if document_response:
                        for header in document_response.header_values("set-cookie"):
                            if evidence := cookie_evidence(header):
                                source = report_url(document_response.url)
                                findings.append(("set_cookie", "observed", f"{source} | {evidence}"))
                    document = document.redirected_from
                if settle_ms:
                    page.wait_for_timeout(settle_ms)
            else:
                findings.append(("navigation", "no_response", "No HTTP document response"))

        findings.extend(("mixed_content", result, f"{source} | {resource}" if source else resource)
                        for result, resource, source in mixed)
        if final_url.startswith("https://") and not mixed:
            findings.append(("mixed_content", "not_observed", "During the browser observation window"))
    return final_url, status, findings


def public_url(raw: str) -> bool:
    try:
        parts = urlsplit(raw)
        return (parts.scheme in {"http", "https"} and bool(parts.hostname)
                and parts.username is None and (parts.port is None or parts.port > 0))
    except ValueError:
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("urls", type=Path, help="UTF-8 text file with one full public URL per line")
    parser.add_argument("output", type=Path, help="Output CSV path")
    args = parser.parse_args()
    if args.urls.resolve() == args.output.resolve():
        parser.error("The input and output paths must differ")

    seen = set()
    with (args.urls.open(encoding="utf-8-sig") as source, sync_playwright() as playwright,
          playwright.chromium.launch(chromium_sandbox=True) as browser,
          args.output.open("w", encoding="utf-8-sig", newline="") as output):
        writer = csv.writer(output)
        writer.writerow(FIELDS)
        for line, raw in enumerate(source, start=1):
            url = raw.strip()
            if not url or url.startswith("#") or url in seen:
                continue
            checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            if not public_url(url):
                writer.writerow((line, "", "", checked_at, "", "input", "invalid_url", "Expected HTTP(S) URL"))
                continue
            if seen:
                time.sleep(1)
            seen.add(url)
            try:
                final_url, status, findings = observe(browser, url, timeout_ms=15000, settle_ms=1500)
            except Error:
                final_url, status = "", ""
                findings = [("browser", "error", "Browser could not complete observation")]
            for check, result, evidence in findings:
                writer.writerow((line, report_url(url), final_url, checked_at, status, check, result, evidence))
            output.flush()
    print(f"CSV: {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
