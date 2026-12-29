# WebPageKeep

WebPageKeep captures a web page with headless Chromium and writes a single HTML file. The first version provides a PySide6 desktop interface and a separated asynchronous Playwright capture service.

## Current first-version scope

- Enter one `http` / `https` URL and choose an output `.html` file.
- Render with Playwright's headless Chromium at a 1440 × 1000 viewport.
- Embed common page resources as Base64 data URIs: stylesheets, CSS imports and `url(...)` resources (including fonts and background images), images, `srcset`, video posters, and selected link resources such as icons/preloads.
- By default remove `<script>` elements, inline event-handler attributes (`onclick`, etc.), `javascript:` URLs, and `<noscript>` blocks from the saved document.
- Optional advanced mode keeps scripts and attempts to inline externally referenced script files.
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
├── src/
│   └── webpagekeep/
│       ├── __main__.py
│       ├── app.py
│       ├── domain/
│       │   ├── models.py
│       │   └── url_utils.py
│       ├── services/
│       │   ├── asset_embedder.py
│       │   └── capture_service.py
│       └── ui/
│           ├── capture_worker.py
│           └── main_window.py
└── tests/
    ├── test_asset_embedder.py
    └── test_url_utils.py
```

## Architecture boundaries

- `domain`: capture options/results and input validation; no Qt or Playwright dependency.
- `services`: browser navigation, waiting, HTML processing, and resource embedding; no UI widgets.
- `ui`: PySide6 widgets and a `QThread` adapter that invokes the async capture service.
- `app.py`: application composition and startup.

This leaves room to add a batch coordinator, notes/metadata, reading mode, capture profiles, and persistence without putting those concerns into the current window or browser service.

## Important limitations in this initial capture engine

A saved HTML file is a best-effort offline reconstruction, not a pixel-perfect browser snapshot. The current implementation does not fully archive iframe documents, canvas/WebGL output, shadow-DOM internals, service-worker state, media streams, or resources created only after later user interactions. Some sites also require authentication, APIs, or server-side state that cannot be made offline merely by embedding their initial assets.

The page's JavaScript is allowed to run inside the temporary Chromium session in both modes so that the page can reach its rendered state. With the default option, script elements and common script execution hooks are removed from the saved HTML. The advanced **keep scripts** option is intentionally opt-in. External classic scripts are fetched and inlined where possible, but scripts that depend on remote APIs, module imports, dynamically loaded chunks, cross-origin policies, or server state may not work offline. Treat saved active scripts as untrusted web content and open such files with care.

For an initial capture, wait strategy is `domcontentloaded` followed by a bounded `networkidle` wait. A site with long polling or continuous network traffic may trigger a timeout warning; the capture then proceeds with the current rendered state.
