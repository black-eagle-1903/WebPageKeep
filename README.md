# WebPageKeep

WebPageKeep captures a web page with headless Chromium and writes a single HTML file. Version 0.2.0 provides a PySide6 desktop interface and a separated asynchronous Playwright capture service. It collects successful visual-resource responses observed during the real browser render, reuses those responses during embedding, and falls back to authenticated context requests for references that were not observed in the browser network log.

## Current 0.2.0 scope

- Enter one `http` / `https` URL and choose an output `.html` file.
- Render with Playwright's headless Chromium at a 1440 × 1000 viewport.
- Embed common page resources as Base64 data URIs: stylesheets, CSS imports and `url(...)` resources (including fonts and background images), images, lazy-image attributes, `srcset`, video posters, and selected link resources such as icons/preloads.
- Collect successful image, font, stylesheet, and (when scripts are retained) JavaScript responses while Chromium renders the page. Reuse captured response bodies instead of unnecessarily downloading the same resources a second time; fetch any remaining referenced resources through the same browser context so navigation cookies remain available.
- Parse CSS with `tinycss2` so quoted URLs, nested CSS blocks, and CSS `@import` rules can be processed without relying on the previous regular-expression-only parser.
- Recognize common delayed script attributes such as WP Rocket's `data-rocket-src` and restore `data-rocket-type` before attempting to inline classic scripts.
- Reuse redirected and concurrently observed browser responses without double-counting or double-storing their bodies; response collection and fallback fetching have independent safety budgets.
- By default remove `<script>` elements, inline event-handler attributes (`onclick`, etc.), `javascript:` URLs, and `<noscript>` blocks from the saved document.
- Optional advanced mode keeps scripts and attempts to inline externally referenced classic scripts. External modules/import maps are left as absolute references with a warning because moving module code inline changes the base URL used for relative imports.
- Run browser work outside the GUI thread so the window remains responsive.

## Requirements

- Python 3.15 is the target development environment for this project.
- Windows 11 (the current development platform); the application architecture remains portable.
- A working internet connection for the initial package and Chromium installation.
- PySide6 currently advertises Python 3.15 support. Playwright's package metadata currently allows Python 3.10+, but its published Python classifiers do not yet explicitly list 3.15; validate installation and runtime on the target interpreter.

## Setup on Windows 11 (PowerShell)

This project is intended to use the existing global Python installation. **Do not create or activate a virtual environment.** Open the project folder in VS Code, then run these commands in its integrated terminal:

First verify that `python` resolves to the intended Python 3.15 installation:

```powershell
python --version
python -c "import sys; print(sys.executable)"
```

Then install the project and its development dependencies into that interpreter:

```powershell
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m playwright install chromium
```

The `-e` option installs WebPageKeep in editable mode into the global interpreter, so code changes in the project directory are picked up without reinstalling it. Because this modifies the shared Python environment, dependency conflicts with other globally installed packages are possible.

Run the application:

```powershell
python -m webpagekeep
```

Or, after editable installation:

```powershell
webpagekeep
```

Run tests:

```powershell
python -m pytest
```

## Project layout

```text
WebPageKeep/
├── pyproject.toml
├── requirements.txt
├── LICENSE
├── README.md
├── docs/
│   └── Grok-AppBuild-Review.md
├── src/
│   └── webpagekeep/
│       ├── __main__.py
│       ├── app.py
│       ├── domain/
│       │   ├── models.py
│       │   └── url_utils.py
│       ├── services/
│       │   ├── asset_embedder.py
│       │   ├── capture_service.py
│       │   └── response_collector.py
│       └── ui/
│           ├── capture_worker.py
│           └── main_window.py
└── tests/
    ├── test_asset_embedder.py
    ├── test_response_collector.py
    └── test_url_utils.py
```

## Related design notes

- [Grok AppBuild review and adopted ideas](docs/Grok-AppBuild-Review.md)

## Architecture boundaries

- `domain`: capture options/results and input validation; no Qt or Playwright dependency.
- `services`: browser navigation, waiting, HTML processing, and resource embedding; no UI widgets.
- `ui`: PySide6 widgets and a `QThread` adapter that invokes the async capture service.
- `app.py`: application composition and startup.

This leaves room to add a batch coordinator, notes/metadata, reading mode, capture profiles, and persistence without putting those concerns into the current window or browser service.

## Capture Engine 0.2 notes

This milestone takes inspiration from the Grok AppBuild prototype's useful capture-engine concepts—collecting browser response bodies during the render, recursively processing imported CSS, bounding resource use, and separating the capture pipeline from the UI. The Grok artifact itself is a React/TanStack web application, not a PySide6 desktop project; its server-hosting scaffolding and post-capture-only preview are not part of this codebase.

- Browser-response collection is bounded to 50 MiB per resource, 150 MiB total response bodies, and 400 unique response bodies (redirect aliases do not consume extra slots). The on-demand fallback fetcher is separately bounded to 50 MiB per resource, 100 MiB of additional bytes, and 600 fetches. These limits prevent a page with very large media or a runaway request stream from consuming unbounded memory.
- Common lazy attributes (`data-src`, `data-lazy-src`, `data-original`, `data-rocket-lazy-src`, and related `srcset` attributes) are promoted to ordinary resource attributes before embedding. Site-specific lazy-loading conventions may still require additional adapters.
- WP Rocket's deferred external script references are recognized when scripts are retained. This does not guarantee that its loader, delayed execution behavior, or dependent remote APIs will work in the saved file.
- External JavaScript modules and import maps are intentionally not converted into inline scripts. Their relative import resolution and dependency graph can break if an external module is moved into the HTML document; the file is left with an absolute reference and a warning instead.

## Important limitations in this capture engine

A saved HTML file is a best-effort offline reconstruction, not a pixel-perfect browser snapshot. The current implementation does not fully archive iframe documents, canvas/WebGL output, shadow-DOM internals, service-worker state, media streams, or resources created only after later user interactions. Some sites also require authentication, APIs, or server-side state that cannot be made offline merely by embedding their initial assets.

The page's JavaScript is allowed to run inside the temporary Chromium session in both modes so that the page can reach its rendered state. With the default option, script elements and common script execution hooks are removed from the saved HTML. The advanced **keep scripts** option is intentionally opt-in. External classic scripts are fetched and inlined where possible, but scripts that depend on remote APIs, module imports, dynamically loaded chunks, cross-origin policies, or server state may not work offline. Treat saved active scripts as untrusted web content and open such files with care.

For a capture, the wait strategy is `domcontentloaded`, an initial bounded `networkidle` wait, a progressive scroll/image-decode/font-ready pass, and a second bounded `networkidle` wait. A site with long polling or continuous network traffic may trigger a timeout warning; the capture then proceeds with the current rendered state.

The next planned milestone is the pre-save Preview & Selection workflow. It is not part of version 0.2.0: users cannot yet choose DOM sections or iframe content before the final HTML is written.
