# hermes-web-tools

AI-native CLI tools for web search, fetch, and crawl — DuckDuckGo-powered, token-efficient output optimized for LLM agent consumption.

Derived from the [Hermes Agent](https://github.com/NousResearch/hermes-agent) web plugin architecture (7 backends, SSRF protection, URL sanitization). These are the standalone CLI tools extracted for use by any AI agent.

## Tools

| Tool | Command | Backend |
|------|---------|---------|
| **websearch** | `python websearch.py "query"` | DuckDuckGo (ddgs) — free, no API key |
| **webfetch** | `python webfetch.py URL` | httpx + bs4 + markdownify |
| **webcrawl** | `python webcrawl.py URL` | Same-domain link crawler |

## Design

Built for AI agents. Every tool has three output modes:

1. **Markdown stdout** (default) — human-readable, self-contained
2. **`--json`** — structured `{"ok": true, ...}` for agent parsing (~15 tokens to consume)
3. **`-o FILE -q`** — writes full output to disk, stdout gets a pointer JSON (`{"ok":true,"file":"./out.md","size":2445}`) — ~30 tokens

All tools auto-suppress stderr when stdout is not a TTY (`-q` is automatic in agent pipelines).

## Install

```bash
pip install ddgs httpx beautifulsoup4 markdownify lxml
```

## Usage

```bash
# Search the web
python websearch.py "Python async patterns"
python websearch.py "AI safety 2026" --json -o results.json -q

# Fetch and render any URL to clean markdown
python webfetch.py https://docs.python.org/3/

# Crawl a domain
python webcrawl.py https://docs.python.org/3/ -n 5

# Agent pipeline: search → fetch top result
python websearch.py "site:docs.python.org functools" --json -q | \
  python -c "import json,sys,subprocess; d=json.load(sys.stdin); subprocess.run(['python','webfetch.py',d['results'][0]['u']])"
```

## Test

```bash
python test_web_tools.py  # emits single JSON verdict
# {"ok": true, "passed": 16, "failed": 0, ...}
```

Set `WEBTOOLS_PYTHON` env var to point at a Python with the required packages.
