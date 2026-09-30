#!/usr/bin/env python3
"""
AI-native CLI for web search — DuckDuckGo via ddgs (free, no API key).

Examples:
  python websearch.py "Python async patterns"              # stdout: markdown results
  python websearch.py "AI safety" --limit 5                # 5 results
  python websearch.py "GPT-5 release" --json               # structured JSON for agents
  python websearch.py "AI safety" -o results.json -q       # write file, emit pointer
  python websearch.py "site:github.com langgraph"          # operator passthrough
  python websearch.py "AI safety" -b brave,bing             # pin ddgs backends
  WEBSEARCH_BACKEND=brave,bing python websearch.py "AI safety"  # same via env
"""
import os
import sys
import json
import argparse
import time
from pathlib import Path

try:
    import loguru
    loguru.logger.remove()
    loguru.logger.add(sys.stderr, level="ERROR", format="<red>[websearch]</red> {message}")
except ImportError:
    pass

MAX_RESULTS = 20
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class WebSearchCLI:
    def __init__(self):
        self.quiet = False

    def log(self, msg: str):
        if not self.quiet:
            print(f"[websearch] {msg}", file=sys.stderr)

    def fail(self, code: str, reason: str):
        print(json.dumps({"ok": False, "err": code, "msg": reason}, ensure_ascii=False))
        sys.exit(1)

    # ── search ─────────────────────────────────────────────

    def search(self, query: str, limit: int, backend: str) -> list[dict]:
        try:
            from ddgs import DDGS
        except ImportError:
            self.fail("DEP_MISSING", "ddgs package not installed — run: pip install ddgs")

        safe_limit = max(1, min(int(limit), MAX_RESULTS))
        self.log(f"Searching: '{query}' (limit {safe_limit}, backend {backend})")

        results: list[dict] = []
        last_err: Exception | None = None
        for attempt in range(1, 4):
            try:
                with DDGS() as client:
                    batch = []
                    for i, hit in enumerate(client.text(query, max_results=safe_limit,
                                                       backend=backend)):
                        if i >= safe_limit:
                            break
                        batch.append({
                            "t": str(hit.get("title", "")),
                            "u": str(hit.get("href") or hit.get("url", "")),
                            "d": str(hit.get("body", "")),
                            "p": i + 1,
                        })
                results = batch
                last_err = None
                break
            except Exception as e:
                last_err = e
                self.log(f"attempt {attempt}/3 failed: {e}")
                time.sleep(2)
        if last_err is not None:
            self.fail("SEARCH_FAILED", str(last_err))

        self.log(f"Got {len(results)} results")
        return results

    # ── output ─────────────────────────────────────────────

    def format_markdown(self, results: list[dict]) -> str:
        lines = []
        for r in results:
            lines.append(f"## {r['p']}. [{r['t']}]({r['u']})")
            lines.append(r["d"])
            lines.append("")
        return "\n".join(lines)

    def emit(self, results: list[dict], args):
        md = self.format_markdown(results)

        if args.output:
            out_path = Path(args.output)
            ext = out_path.suffix.lower()
            if ext == ".json":
                payload = {"ok": True, "query": args.query,
                          "results": results, "markdown": md}
                out_path.write_text(json.dumps(payload, ensure_ascii=False),
                                    encoding="utf-8")
            else:
                out_path.write_text(md, encoding="utf-8")

            pointer = {"ok": True, "file": self._short_path(out_path),
                      "size": out_path.stat().st_size, "results": len(results)}
            print(json.dumps(pointer, ensure_ascii=False))

        elif args.json:
            print(json.dumps({"ok": True, "query": args.query,
                             "results": results, "markdown": md},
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
            description="AI-native web search — DuckDuckGo, token-efficient output",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog="""Examples:
  python websearch.py "Python async patterns"
  python websearch.py "AI safety 2026" --limit 5
  python websearch.py "site:github.com langgraph" --json
  python websearch.py "GPT-5" -o results.json -q""")
        parser.add_argument("query", type=str, help="Search query (operators like site:, -term ok)")
        parser.add_argument("-n", "--limit", type=int, default=5,
            help="Max results (default: 5, max: 20)")
        parser.add_argument("-b", "--backend", type=str,
            default=os.environ.get("WEBSEARCH_BACKEND", "auto"),
            help="ddgs backend: 'auto' (default) or comma-delimited list, "
                 "e.g. brave,bing. Env WEBSEARCH_BACKEND overrides the default.")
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

        results = self.search(args.query, args.limit, args.backend)
        self.emit(results, args)


if __name__ == "__main__":
    WebSearchCLI().run()
