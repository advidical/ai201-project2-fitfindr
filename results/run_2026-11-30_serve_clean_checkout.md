# Run record — serve.py from a clean checkout

- Checkout: `git clone` of the repository at commit `c676168` (Tested new code logging)
- Python: 3.12.7 (Windows, `python -m venv`)
- Command: `python serve.py` with `PORT=5071`
- Dependencies: `pip install -r requirements.txt`
- Model calls: none in this run (both requests stop before a model call)
- Date: 2026-11-30

## Install

```
$ python -m venv .venv
$ .venv/Scripts/python.exe -m pip install -r requirements.txt
...exit 0

Flask==3.1.3
google-genai==1.75.0
gunicorn==23.0.0
mcp==1.30.0
nltk==3.10.4
python-dotenv==1.1.1
```

## Start

```
$ PORT=5071 python serve.py

FitFindr is listening on http://localhost:5071
It runs one request at a time — a second one waits for the first.
 * Serving Flask app 'serve'
```

## Requests

```
GET  /health
  HTTP 200  {"status":"ok"}

POST /ask  {"query": "designer ballgown size XXS under $5"}
  HTTP 200
  run_id:      run_0cbf5839f944
  error:       No items matched 'designer ballgown' in size XXS under $5.0. Try a broader description, a different size, or a higher price cap.
  timing_ms:   search_listings 1631.5, total 1632.4
  confidence:  0.0 (low) — no listings matched

POST /ask  {}
  HTTP 400  {"error": "Send JSON with a 'query' field, e.g. {\"query\": \"vintage graphic tee under $30\"}"}
```

## Log (`python report.py`)

```
run_0cbf5839f944  2026-11-30T09:14:00.564+00:00  status=stopped  total=1632.4 ms  confidence=0.0 (low)
  query:      designer ballgown size XXS under $5
  step:       search_listings        1631.5 ms  status=ok     confidence=0.0 (low)
              note: branch: empty, stopping
  why:        weakest step: 0.0 (low)
  why:        no listings matched

── summary ──
runs:         1  stopped=1
total time:   p50=1632 ms  p95=1632 ms  min=1632 ms  max=1632 ms
confidence:   mean=0.00  min=0.00  max=0.00
model calls:  0 logged  (0 from cache, 0 failed, 0 rate-limit retries)
http:         2 requests, 1 with an error status
```

## Server output

```
127.0.0.1 - - [30/Nov/2026 04:14:00] "GET /health HTTP/1.1" 200 -
127.0.0.1 - - [30/Nov/2026 04:14:02] "POST /ask HTTP/1.1" 200 -
127.0.0.1 - - [30/Nov/2026 04:14:02] "POST /ask HTTP/1.1" 400 -
```

## Not covered by this run

- The model path (a query that reaches `suggest_outfit` and `create_fit_card`) was not run through the server here. It was run through the CLI earlier.
- `gunicorn serve:app` was not run. It cannot start on Windows (no `fcntl`). It is pending WSL.
