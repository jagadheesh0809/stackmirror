Read 
Completed with input: {
  "path": "/Users/jagadheeshpolisetty/Downloads/stackmirror/README.md"
}

Copy the current README text from `README.md`:

````markdown
# StackMirror

StackMirror is a local Flask dashboard for statically comparing common
JavaScript/TypeScript frontend API calls with Spring MVC controller mappings.
It reports exact matches, compatible route-pattern matches, potential
mismatches, and calls that could not be verified from source. When explicitly
requested for a finding, it can also ask OpenAI for an evidence-based
explanation and suggested investigation steps.

The scanner remains **rule-based** and is the source of truth for detected
routes and findings. AI provides optional explanations only; it does not scan
the repository, add findings, change scanner status, apply code, or guarantee a
correct fix.

## Features

- Scans a selected local repository containing frontend files, backend files,
  or both.
- Detects common `fetch(...)`, `axios.<method>(...)`, and locally declared
  `axios.create({ baseURL: ... })` client calls.
- Resolves simple string constants and template-string path parameters such as
  `` `/users/${userId}` ``.
- Detects Spring `@RequestMapping`, `@GetMapping`, `@PostMapping`,
  `@PutMapping`, `@PatchMapping`, and `@DeleteMapping` with class-level and
  method-level paths, path arrays, and common method restrictions.
- Normalizes slash differences, compares methods, and compares routes with
  path variables against compatible concrete or variable segments.
- Honors common generated/dependency-directory exclusions and `.gitignore`
  patterns. It skips symbolic links and never runs repository code.
- Enforces configurable file-count and file-size limits; reports partial-scan
  warnings.
- Provides searchable dashboard results and downloadable standalone JSON and
  HTML reports.
- Offers optional, per-finding OpenAI explanations. AI calls happen only after
  you select **Explain with AI**; scanning and report exports work without an
  API key.
- Includes successful explanations in later report downloads without making
  new AI calls during export.

## Project structure

```text
stackmirror/
├── app.py                    # Flask UI, scan and report routes
├── scanner.py                # Bounded frontend and Spring source scanning
├── route_matching.py         # Route normalization and conservative matching
├── reports.py                # Sanitized JSON and standalone HTML reports
├── ai_service.py             # Optional OpenAI explanation and validation
├── requirements.txt
├── .env.example              # Placeholder AI configuration only
├── static/
│   ├── dashboard.js
│   └── style.css
├── templates/
│   └── index.html
├── demo_repo/                 # Intentionally mismatched sample
└── tests/
    ├── fixtures/phase3/       # Realistic frontend/backend test repository
    ├── test_app.py
    ├── test_phase3.py
    ├── test_ai_service.py    # Mocked AI validation and provider failures
    └── test_scanner.py
```

## Installation

Use Python 3.10 or later. A stable Python release is recommended; prerelease
interpreters can have incompatible compiled dependency extensions.

For example, on macOS with Python 3.14:

```bash
cd stackmirror
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

On Windows, activate the environment with `.venv\Scripts\activate` instead.
If an existing virtual environment uses an alpha, beta, or release-candidate
Python, create a new environment with a stable interpreter.

## Optional OpenAI explanations

Phase 4 uses the official OpenAI Python SDK. Create an API key in your OpenAI
account's API key settings; StackMirror does not create keys or require you to
paste credentials into source code. API usage may incur charges and is subject
to your provider account's quotas and rate limits.

Configure the key and optional model name in the **server process environment**.
For local macOS/Linux terminal use:

```bash
export OPENAI_API_KEY="your_api_key_here"
export OPENAI_MODEL="gpt-4o-mini"
python app.py
```

`.env.example` documents the variables but is not automatically loaded.
Alternatively, set these variables in your shell profile or deployment
environment. Never commit `.env` or paste a real key into source, browser code,
chat, or screenshots. The checked-in `.gitignore` excludes `.env` files.

If `OPENAI_API_KEY` is unset, scanning, the dashboard, and both report exports
continue to work; the explicit AI request shows a configuration message.

When you request an explanation, StackMirror sends only that finding's
redacted route/method/location evidence, scanner rationale, and short source
lines to OpenAI. This is an external disclosure of selected source evidence.
Do not request AI analysis for repositories you cannot share with the provider.
Likely API keys, bearer tokens, and credential assignments are redacted before
the request, but redaction is heuristic and is not a substitute for review.
The model is instructed to treat all source and scanner evidence as untrusted
data. Responses are schema-validated and displayed as text; suggested code is
illustrative, never executed or applied. AI confidence is a subjective estimate
and not a calibrated probability.

Each user action analyzes at most one finding. Calls have a 20-second timeout,
no automatic retries, bounded input/output, and successful results are cached
in memory for the current process when finding evidence and model are unchanged.
Rate limits and provider failures return safe retry messages.

## Start the application

```bash
python app.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Enter an absolute local
repository folder path and select **Scan repository**. The included demo
repository path is prefilled. The dashboard displays scan progress, files
scanned, actual route/call counts, status details, warnings, and report links.

## Example API workflow

Run a scan:

```bash
curl -X POST http://127.0.0.1:8000/api/scan \
  -H 'Content-Type: application/json' \
  -d '{"repo_path": "/absolute/path/to/stackmirror/demo_repo"}'
```

Retrieve the latest scan held by this Flask process:

```bash
curl http://127.0.0.1:8000/api/results
```

Download reports after a successful scan:

```bash
curl -OJ http://127.0.0.1:8000/api/reports/json
curl -OJ http://127.0.0.1:8000/api/reports/html
```

To request an AI explanation for an ID from the latest scan:

```bash
curl -X POST http://127.0.0.1:8000/api/ai/explain \
  -H 'Content-Type: application/json' \
  -d '{"finding_id": 1}'
```

The endpoint accepts only a finding ID, looks up the matching evidence in the
latest server-side scan, and does not accept browser-supplied prompts. Exact
matches are not eligible for explanation.

The HTML report is self-contained and does not need the Flask server after
download. The JSON report has schema version `1.0`. Reports use repository
labels and relative source paths, omit source-code excerpts, and redact common
API-key formats. Download endpoints use fixed filenames and do not accept
filesystem paths.

## Supported source patterns

Examples recognized by the static scanner include:

```javascript
fetch("/api/users");
fetch("/api/orders", { method: "POST" });

const API_BASE = "/api";
const apiClient = axios.create({ baseURL: API_BASE });
apiClient.get("/users");
axios.delete(`/api/users/${userId}`);
```

```java
@RestController
@RequestMapping("/api/users")
public class UserController {
    @GetMapping
    public Object getUsers() { return null; }

    @GetMapping("/{id}")
    public Object getUser() { return null; }
}
```

API constants and Axios instances are collected across scanned files when a
name has one unambiguous static definition. Static source imports are not
executed or resolved as a JavaScript module graph.

## How route matching works

- **Exact match:** normalized HTTP method and route are identical.
- **Pattern match:** methods match and same-length paths are compatible through
  route-variable segments, for example `/users/{id}` and `/users/123`.
- **Potential mismatch:** the scanner found no supported matching route, or a
  compatible route exists with a different HTTP method. This is a review
  signal, not a confirmed application bug.
- **Unverified:** the frontend route or backend method is unresolved, or a
  conventional `/api`/gateway prefix could explain the route difference but
  cannot be confirmed from source.

The scanner does not strip arbitrary prefixes to manufacture a match. API
gateway rewrites are not inferable unless they are represented in supported
source configuration.

The original `demo_repo` intentionally returns two potential mismatches:
`POST /api/orders` has only a `GET /api/orders` Spring mapping, and
`GET /api/products` has no exact backend route. A separate Phase 3 fixture
demonstrates an exact match and a path-variable pattern match.

For the demo scan, the summary values are:

```json
{
  "files_scanned_count": 3,
  "frontend_calls_count": 2,
  "backend_endpoints_count": 2,
  "exact_matches_count": 0,
  "pattern_matches_count": 0,
  "potential_mismatches_count": 2,
  "unverified_calls_count": 0
}
```

These are produced by the included repository scan; counts are not embedded
as dashboard demo data.

## Resource limits and exclusions

Default limits are 10,000 supported files, 1,000,000 bytes per file, and
20,000,000 bytes total. Adjust the Flask settings before serving:

```python
app.config["SCAN_MAX_FILES"] = 2_000
app.config["SCAN_MAX_FILE_SIZE"] = 500_000
app.config["SCAN_MAX_TOTAL_BYTES"] = 10_000_000
```

`scan_repository(...)` also accepts `max_files`, `max_file_size`, and
`max_total_bytes` keyword arguments. Generated and dependency directories such
as `.git`, `node_modules`, `dist`, `build`, `target`, `.venv`, and `__pycache__`
are excluded by default. Common `.gitignore` rules are applied; advanced
Git-specific negation edge cases may not exactly match Git's implementation.

## Security precautions

- The application binds to `127.0.0.1` by default. Do not expose it publicly
  without authentication, authorization, and suitable deployment controls.
- Only scan repositories you are authorized to inspect.
- StackMirror reads source text only; it does not run build scripts, install
  dependencies, or execute scanned application code.
- Symbolic links are skipped. File count and byte limits bound scanning work.
- The scanner and reports avoid returning absolute filesystem paths in reports.
  Reports omit code excerpts and redact common token formats. Do not treat
  reports as a substitute for secret scanning.
- Latest results are held in process memory and are not persisted across
  restarts.

## Tests

Run the complete offline test suite:

```bash
python -m unittest discover -s tests -v
```

Tests cover scan validation, exclusions, resource limits, frontend extraction,
Spring mappings, route matching, unverified cases, realistic fixtures,
report sanitization, HTML escaping, downloads, and mocked AI success/failure
responses. Run them without `OPENAI_API_KEY`; tests do not call the paid API.

## Known limitations

- This is a carefully tested static-analysis approach, not a complete
  JavaScript, TypeScript, or Java parser.
- Complex expressions, runtime-built URLs, imported constants outside the
  scanned repository, custom Axios wrappers, Spring custom annotations,
  inherited mappings, and complex gateway configuration may be missed.
- Exact source parsing can be ambiguous for unusual annotation layouts.
- A potential mismatch is not proof of a runtime defect; verify results against
  the application configuration and API contract.
- Runtime behavior, request/response schemas, authentication, and authorization
  are not tested.
- AI output can be inaccurate despite structured validation. Review all
  suggestions against the actual code and API contract before making changes.
- The API key must be configured in the environment of the process that starts
  Flask. A local `.env` file is not loaded automatically.
````
