#!/usr/bin/env python3
"""
AI-native CLI for web fetch — render any URL as clean markdown.

Examples:
  python webfetch.py https://example.com                        # stdout: markdown
  python webfetch.py https://docs.python.org/3/ --json          # structured JSON
  python webfetch.py https://arxiv.org/abs/2312.00752 -o paper.md -q  # file mode
  cat urls.txt | xargs -I{} python webfetch.py {} --json        # agent pipeline
"""
import os
import sys
import json
import re
import argparse
import ipaddress
import socket
from pathlib import Path
from urllib.parse import urlparse

try:
    import loguru
    loguru.logger.remove()
    loguru.logger.add(sys.stderr, level="ERROR", format="<red>[webfetch]</red> {message}")
except ImportError:
    pass

MAX_CHARS = 50_000
TIMEOUT = 30.0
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
    return None — the fetch itself will then fail naturally.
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


class WebFetchCLI:
    def __init__(self):
        self.quiet = False

    def log(self, msg: str):
        if not self.quiet:
            print(f"[webfetch] {msg}", file=sys.stderr)

    def fail(self, code: str, reason: str):
        print(json.dumps({"ok": False, "err": code, "msg": reason}, ensure_ascii=False))
        sys.exit(1)

    # ── fetch ──────────────────────────────────────────────

    def fetch(self, url: str, raw: bool = False) -> dict:
        import ipaddress
        from urllib.parse import urlparse

        # Validate
        try:
            parsed = urlparse(url)
            hostname = parsed.hostname or ""
        except Exception:
            self.fail("BAD_URL", f"Invalid URL: {url}")

        if not hostname:
            self.fail("BAD_URL", "URL has no hostname")

        # SSRF guard (IP literals + DNS-resolved addresses)
        reason = ssrf_reason(hostname)
        if reason:
            self.fail("SSRF_BLOCKED", reason)

        self.log(f"Fetching {url}")

        try:
            import httpx
            resp = httpx.get(url, headers={"User-Agent": USER_AGENT},
                           timeout=TIMEOUT, follow_redirects=True)
            resp.raise_for_status()
        except ImportError:
            self.fail("DEP_MISSING", "httpx not installed — run: pip install httpx")
        except Exception as e:
            self.fail("FETCH_FAILED", f"{url}: {e}")

        final_url = str(resp.url)
        html = resp.text
        self.log(f"Got {len(html):,} bytes (final: {final_url})")

        # Re-check after redirects — the final host may differ from the requested one
        reason = ssrf_reason(urlparse(final_url).hostname or "")
        if reason:
            self.fail("SSRF_BLOCKED", f"redirect target blocked: {reason}")

        # Render to markdown
        title, content = "", ""
        try:
            import bs4
            import markdownify
            parser = "lxml" if self._has("lxml") else "html.parser"
            soup = bs4.BeautifulSoup(html, parser)

            t = soup.find("title")
            if t:
                title = t.get_text(strip=True)

            for tag in soup.find_all(["script", "style", "nav", "footer", "header", "aside"]):
                tag.decompose()
            main = soup.find("main") or soup.find("article") or soup.find("body")
            source = str(main) if main else str(soup)
            content = markdownify.markdownify(source, heading_style="ATX", strip=["img", "video"])
        except ImportError:
            # Bare fallback — strip HTML tags
            m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
            title = m.group(1).strip() if m else ""
            content = re.sub(r"<[^>]+>", "", html)
            content = re.sub(r"\n{3,}", "\n\n", content)
            self.log("bs4/markdownify missing — install for quality output: pip install beautifulsoup4 markdownify")

        if len(content) > MAX_CHARS:
            content = content[:MAX_CHARS] + f"\n\n[... truncated at {MAX_CHARS:,} chars ...]"

        return {
            "u": final_url,
            "t": title,
            "c": content.strip(),
            "ct": resp.headers.get("content-type", ""),
            "s": len(html),
            # Only populated when raw=True; run() pops it before emit so the
            # --json / -o payloads stay token-efficient.
            "raw_html": html if raw else None,
        }

    @staticmethod
    def _has(pkg: str) -> bool:
        try:
            __import__(pkg)
            return True
        except ImportError:
            return False

    # ── output ─────────────────────────────────────────────

    def emit(self, result: dict, args):
        md = f"# [{result['t']}]({result['u']})\n\n{result['c']}"

        if args.output:
            out_path = Path(args.output)
            ext = out_path.suffix.lower()
            if ext == ".json":
                payload = {"ok": True, **result, "markdown": md}
                out_path.write_text(json.dumps(payload, ensure_ascii=False),
                                    encoding="utf-8")
            else:
                out_path.write_text(md, encoding="utf-8")

            pointer = {"ok": True, "file": self._short_path(out_path),
                      "size": out_path.stat().st_size, "raw_size": result["s"]}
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
            description="AI-native web fetch — render URLs as clean markdown",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog="""Examples:
  python webfetch.py https://example.com
  python webfetch.py https://docs.python.org/3/ --json
  python webfetch.py https://arxiv.org/abs/2312.00752 -o paper.md -q
  python webfetch.py https://blog.langchain.dev/ -o post.json""")
        parser.add_argument("url", type=str, help="URL to fetch and render as markdown")
        parser.add_argument("-o", "--output", type=str, metavar="FILE",
            help="Write markdown to FILE (stdout gets a pointer JSON)")
        parser.add_argument("--json", action="store_true",
            help="Structured JSON output for agent consumption")
        parser.add_argument("--raw", action="store_true",
            help="Return raw HTML instead of markdown (for debugging)")
        parser.add_argument("-q", "--quiet", action="store_true",
            help="Suppress progress messages on stderr")
        args = parser.parse_args()

        if not args.quiet and not sys.stdout.isatty():
            args.quiet = True
        self.quiet = args.quiet

        result = self.fetch(args.url, raw=args.raw)
        raw_html = result.pop("raw_html", None)
        if args.raw:
            result["c"] = raw_html if raw_html is not None else result["c"]
        self.emit(result, args)


if __name__ == "__main__":
    WebFetchCLI().run()
