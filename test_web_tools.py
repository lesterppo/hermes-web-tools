#!/usr/bin/env python3
"""AI-agent-native test suite for websearch/webfetch/webcrawl. Emits a single JSON verdict.

Set WEBTOOLS_PYTHON to point at a Python with ddgs, httpx, bs4, markdownify.
Defaults to scanning PATH for a suitable python3.
"""
import json, subprocess, sys, os, time, tempfile, shutil

ROOT = os.path.dirname(os.path.abspath(__file__))
TMP  = tempfile.mkdtemp(prefix="webtest_")
PASS, FAIL, SKIP = "pass", "fail", "skip"
results = []

PYTHON3 = os.environ.get("WEBTOOLS_PYTHON", shutil.which("python3") or sys.executable)

def run(cmd, timeout=60):
    t0 = time.time()
    try:
        p = subprocess.run([PYTHON3] + cmd, capture_output=True, text=True,
                           timeout=timeout, cwd=ROOT)
        elapsed = round((time.time() - t0) * 1000)
        return {"ok": True, "stdout": p.stdout, "stderr": p.stderr,
                "code": p.returncode, "ms": elapsed}
    except subprocess.TimeoutExpired:
        return {"ok": False, "stdout": "", "stderr": "timeout",
                "code": -1, "ms": timeout * 1000}
    except Exception as e:
        return {"ok": False, "stdout": "", "stderr": str(e),
                "code": -1, "ms": round((time.time() - t0) * 1000)}

def check(label, condition, detail=""):
    verdict = PASS if condition else FAIL
    results.append({"test": label, "verdict": verdict, "detail": str(detail)[:200]})
    return condition

# ── websearch ───────────────────────────────────────────────────────────

r = run(["websearch.py", "Python async patterns", "--json", "-q"])
d = json.loads(r["stdout"]) if r["ok"] and r["stdout"].strip() else {}
check("websearch --json ok", d.get("ok") is True,
      "err=%s results=%s" % (d.get("err"), len(d.get("results", []))))

check("websearch --json >=3 results", len(d.get("results", [])) >= 3,
      "got %s" % len(d.get("results", [])))

o = os.path.join(TMP, "search_out.json")
r = run(["websearch.py", "AI safety 2026", "-o", o, "-q"])
ptr = json.loads(r["stdout"]) if r["ok"] and r["stdout"].strip() else {}
check("websearch -o pointer ok", ptr.get("ok") is True,
      "got: %s" % json.dumps(ptr)[:120])
check("websearch -o pointer has file+size+results",
      all(k in ptr for k in ("file", "size", "results")),
      "keys: %s" % sorted(ptr.keys()))

r = run(["websearch.py", "Rust language", "-q"])
check("websearch markdown stdout", "## 1." in r["stdout"] and len(r["stdout"]) > 500,
      "len=%s" % len(r["stdout"]))

# ── webfetch ────────────────────────────────────────────────────────────

r = run(["webfetch.py", "https://example.com", "-q"])
check("webfetch markdown stdout", "Example Domain" in r["stdout"],
      "len=%s" % len(r["stdout"]))

r = run(["webfetch.py", "https://httpbin.org/json", "--json", "-q"])
d = json.loads(r["stdout"]) if r["ok"] and r["stdout"].strip() else {}
check("webfetch --json ok", d.get("ok") is True)
check("webfetch --json content", "slideshow" in d.get("c", ""),
      "c_len=%s" % len(d.get("c", "")))

o = os.path.join(TMP, "fetch_out.md")
r = run(["webfetch.py", "https://example.com", "-o", o, "-q"])
ptr = json.loads(r["stdout"]) if r["ok"] and r["stdout"].strip() else {}
check("webfetch -o pointer ok", ptr.get("ok") is True)
check("webfetch -o pointer keys", all(k in ptr for k in ("file", "size", "raw_size")),
      "keys: %s" % sorted(ptr.keys()))

# ── webcrawl ────────────────────────────────────────────────────────────

r = run(["webcrawl.py", "https://httpbin.org", "-n", "3", "-q"])
check("webcrawl markdown stdout", "# Crawl: httpbin.org" in r["stdout"],
      "len=%s" % len(r["stdout"]))

r = run(["webcrawl.py", "https://httpbin.org", "-n", "2", "--json", "-q"])
d = json.loads(r["stdout"]) if r["ok"] and r["stdout"].strip() else {}
check("webcrawl --json ok", d.get("ok") is True)
check("webcrawl --json >=1 page", d.get("crawled", 0) >= 1,
      "crawled=%s visited=%s" % (d.get("crawled"), d.get("visited")))

o = os.path.join(TMP, "crawl_out.json")
r = run(["webcrawl.py", "https://httpbin.org", "-n", "2", "-o", o, "-q"])
ptr = json.loads(r["stdout"]) if r["ok"] and r["stdout"].strip() else {}
check("webcrawl -o pointer ok", ptr.get("ok") is True)
check("webcrawl -o pointer keys", all(k in ptr for k in ("file", "size", "pages")),
      "keys: %s" % sorted(ptr.keys()))

# ── Pipeline ────────────────────────────────────────────────────────────

o1 = os.path.join(TMP, "pipeline_search.json")
o2 = os.path.join(TMP, "pipeline_fetch.md")
run(["websearch.py", "site:docs.python.org functools cached_property",
     "-o", o1, "-q"])
with open(o1, encoding="utf-8") as fh:
    d = json.load(fh)
top_url = d["results"][0]["u"]
r = run(["webfetch.py", top_url, "-o", o2, "-q"])
ptr = json.loads(r["stdout"]) if r["ok"] and r["stdout"].strip() else {}
with open(o2, encoding="utf-8") as fh:
    content = fh.read().lower()
check("pipeline: search->fetch", "cached_property" in content,
      "url=%s content_len=%s file_size=%s" % (top_url[:60], len(content), ptr.get("size")))

# ── Verdict ─────────────────────────────────────────────────────────────

passed = sum(1 for r in results if r["verdict"] == PASS)
failed = sum(1 for r in results if r["verdict"] == FAIL)
skipped = sum(1 for r in results if r["verdict"] == SKIP)

verdict = {
    "ok": failed == 0,
    "passed": passed,
    "failed": failed,
    "skipped": skipped,
    "results": results,
    "tmp": TMP,
}

print(json.dumps(verdict, ensure_ascii=False))
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(0 if failed == 0 else 1)
