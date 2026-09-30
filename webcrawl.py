#!/usr/bin/env python3
"""
AI-native CLI for web crawl — explore a domain, following same-domain links.

Examples:
  python webcrawl.py https://docs.python.org/3/                   # 10 pages, stdout: markdown
  python webcrawl.py https://pypi.org/project/httpx/ -n 5         # 5 pages max
  python webcrawl.py https://example.com --json                   # structured JSON
  python webcrawl.py https://news.ycombinator.com -o crawl.json -q  # file mode
"""
import os
import sys
import json
import argparse
import ipaddress
import socket
from pathlib import Path
from urllib.parse import urljoin, urlparse

try:
    import loguru
    loguru.logger.remove()
    loguru.logger.add(sys.stderr, level="ERROR", format="<red>[webcrawl]</red> {message}")
except ImportError:
    pass

MAX_PAGES = 10
TIMEOUT = 15.0
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def ssrf_reason(hostname: str) -> str | None:
    """Return a block reason if this hostname must not be fetched (SSRF guard).

    Always blocks IP literals in private/loopback/link-local ranges and
    localhost names. With WEBTOOLS_STRICT_SSRF=1, hostnames are also
    DNS-resolved and blocked if they point at such addresses (a literals-only
    check is bypassed by any hostname pointing at a private IP). Strict mode
    is opt-in because DNS-intercepting egress proxies (this sandbox included)
    resolve every public hostname to proxy-internal addresses, which would
    block all fetching.
    Returns None when the host looks public; unresolvable hostnames also
    return None — the fetch itself will then fail naturally and the page is
    skipped.
    """
    if not hostname:
        return "empty hostname"
    host = hostname.strip().lower().rstrip(".")
    if host in ("localhost", "0.0.0.0", "::1"):
        return f"localhost blocked: {hostname}"

    addrs: list = []
    try:
        addrs.append(ipaddress.ip_address(host))
    except ValueError:
        pass
    strict = os.environ.get("WEBTOOLS_STRICT_SSRF", "").strip().lower() in (
        "1", "true", "yes")
    if not addrs and strict:
        try:
            for _fam, _typ, _proto, _canon, sockaddr in socket.getaddrinfo(host, None):
                try:
                    addrs.append(ipaddress.ip_address(sockaddr[0]))
                except ValueError:
                    pass
        except Exception:
            return None  # DNS failed — let the fetch fail naturally

    for addr in addrs:
        if (addr.is_private or addr.is_loopback or addr.is_link_local
                or addr.is_multicast or addr.is_reserved or addr.is_unspecified):
            return f"private/internal address blocked: {hostname} -> {addr}"
    return None


class WebCrawlCLI:
    def __init__(self):
        self.quiet = False

    def log(self, msg: str):
        if not self.quiet:
            print(f"[webcrawl] {msg}", file=sys.stderr)

    def fail(self, code: str, reason: str):
        print(json.dumps({"ok": False, "err": code, "msg": reason}, ensure_ascii=False))
        sys.exit(1)

    # ── crawl ──────────────────────────────────────────────

    def crawl(self, start_url: str, max_pages: int) -> dict:
        try:
            import httpx
            import bs4
        except ImportError as e:
            self.fail("DEP_MISSING", str(e))

        try:
            parsed_start = urlparse(start_url)
            domain = parsed_start.hostname or ""
        except Exception:
            self.fail("BAD_URL", f"Invalid URL: {start_url}")

        if not domain:
            self.fail("BAD_URL", "URL has no hostname")

        # SSRF guard on the seed domain (discovered links are same-host by
        # construction; redirect targets are re-checked per page below)
        reason = ssrf_reason(domain)
        if reason:
            self.fail("SSRF_BLOCKED", reason)

        self.log(f"Crawling {domain} (max {max_pages} pages)")

        parser = "lxml" if self._has("lxml") else "html.parser"
        visited: set[str] = set()
        to_visit: list[str] = [start_url]
        pages: list[dict] = []

        while to_visit and len(pages) < max_pages:
            url = to_visit.pop(0)
            if url in visited:
                continue
            visited.add(url)

            try:
                resp = httpx.get(url, headers={"User-Agent": USER_AGENT},
                               timeout=TIMEOUT, follow_redirects=True)
                resp.raise_for_status()
            except Exception:
                self.log(f"  skip: {url}")
                continue

            # Re-check after redirects — the final host may differ
            reason = ssrf_reason(urlparse(str(resp.url)).hostname or "")
            if reason:
                self.log(f"  skip (blocked redirect target): {url}")
                continue

            html = resp.text
            soup = bs4.BeautifulSoup(html, parser)

            t = soup.find("title")
            title = t.get_text(strip=True) if t else ""

            for tag in soup.find_all(["script", "style", "nav", "footer", "header"]):
                tag.decompose()
            body = soup.find("body")
            text = body.get_text(separator="\n", strip=True) if body else ""
            text = "\n".join(l for l in text.splitlines() if l.strip())

            pages.append({
                "u": str(resp.url),
                "t": title,
                "cs": text[:2000],   # content summary
                "cl": len(text),     # content length
            })

            self.log(f"  {len(pages)}/{max_pages}: {title[:60]} ({len(text):,} chars)")

            # Discover same-domain links
            links: set[str] = set()
            for a in soup.find_all("a", href=True):
                href = urljoin(url, a["href"])
                p = urlparse(href)
                if p.hostname == domain and p.scheme in ("http", "https"):
                    clean = f"{p.scheme}://{p.hostname}{p.path}"
                    if clean not in visited:
                        links.add(clean)
            to_visit.extend(links - visited)

        self.log(f"Done: {len(pages)} pages from {len(visited)} visited")
        return {"domain": domain, "pages": pages, "crawled": len(pages), "visited": len(visited)}

    @staticmethod
    def _has(pkg: str) -> bool:
        try:
            __import__(pkg)
            return True
        except ImportError:
            return False

    # ── output ─────────────────────────────────────────────

    def format_markdown(self, result: dict) -> str:
        lines = [f"# Crawl: {result['domain']} ({result['crawled']} pages, {result['visited']} visited)\n"]
        for page in result["pages"]:
            lines.append(f"## [{page['t'] or 'Untitled'}]({page['u']})")
            lines.append(f"*{page['cl']:,} chars*")
            lines.append("")
            lines.append(page["cs"])
            lines.append("")
        return "\n".join(lines)

    def emit(self, result: dict, args):
        md = self.format_markdown(result)

        if args.output:
            out_path = Path(args.output)
            ext = out_path.suffix.lower()
            if ext == ".json":
                out_path.write_text(json.dumps({"ok": True, **result, "markdown": md},
                                               ensure_ascii=False), encoding="utf-8")
            else:
                out_path.write_text(md, encoding="utf-8")

            pointer = {"ok": True, "file": self._short_path(out_path),
                      "size": out_path.stat().st_size, "pages": result["crawled"]}
            print(json.dumps(pointer, ensure_ascii=False))

        elif args.json:
            print(json.dumps({"ok": True, **result, "markdown": md},
                            ensure_ascii=False))
        else:
            print(md)

    @staticmethod
    def _short_path(p: Path) -> str:
        try:
            rel = p.resolve().relative_to(Path.cwd())
            return "./" + str(rel).replace("\\", "/")
        except ValueError:
            return str(p.resolve())

    # ── main ───────────────────────────────────────────────

    def run(self):
        if hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')

        parser = argparse.ArgumentParser(
            description="AI-native web crawl — explore a domain via same-domain links",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog="""Examples:
  python webcrawl.py https://docs.python.org/3/
  python webcrawl.py https://pypi.org/project/httpx/ -n 5
  python webcrawl.py https://example.com --json
  python webcrawl.py https://news.ycombinator.com -o crawl.json -q""")
        parser.add_argument("url", type=str, help="Starting URL (same-domain links only)")
        parser.add_argument("-n", "--max-pages", type=int, default=MAX_PAGES,
            help=f"Max pages to crawl (default: {MAX_PAGES}, max: 20)")
        parser.add_argument("-o", "--output", type=str, metavar="FILE",
            help="Write results to FILE (stdout gets a pointer JSON)")
        parser.add_argument("--json", action="store_true",
            help="Structured JSON output for agent consumption")
        parser.add_argument("-q", "--quiet", action="store_true",
            help="Suppress progress messages on stderr")
        args = parser.parse_args()

        if not args.quiet and not sys.stdout.isatty():
            args.quiet = True
        self.quiet = args.quiet

        max_p = max(1, min(args.max_pages, 20))
        result = self.crawl(args.url, max_p)
        self.emit(result, args)


if __name__ == "__main__":
    WebCrawlCLI().run()
