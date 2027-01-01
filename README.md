# WebPageKeep

WebPageKeep previews a page in a visible Playwright Chromium window, lets the user choose DOM sections to keep or remove, and writes the resulting page as a single offline HTML file. Version 0.3.2 improves CSS asset embedding and the pre-save Preview & Selection workflow in the PySide6 desktop application while retaining the separated asynchronous capture service and browser-response resource collection introduced in 0.2.0.

## Current 0.3.x scope

- Enter one `http` / `https` URL and choose an output `.html` file.
- Render with Playwright Chromium at a 1440 × 1000 viewport. A visible browser window is used for pre-save selection; the capture service can still run headless when `CaptureOptions.show_preview` is false.
- Embed common page resources as Base64 data URIs: stylesheets, CSS imports and `url(...)` resources (including fonts and background images), images, lazy-image attributes, `srcset`, video posters, and selected link resources such as icons/preloads.
- Collect successful image, font, stylesheet, and (when scripts are retained) JavaScript responses while Chromium renders the page. Reuse captured response bodies instead of unnecessarily downloading the same resources a second time; fetch any remaining referenced resources through the same browser context so navigation cookies remain available.
- Parse CSS with `tinycss2` so quoted URLs, nested CSS blocks, and CSS `@import` rules can be processed without relying on the previous regular-expression-only parser.
- Recognize common delayed script attributes such as WP Rocket's `data-rocket-src` and restore `data-rocket-type` before attempting to inline classic scripts.
- Reuse redirected and concurrently observed browser responses without double-counting or double-storing their bodies; response collection and fallback fetching have independent safety budgets.
- By default remove `<script>` elements, inline event-handler attributes (`onclick`, etc.), `javascript:` URLs, and `<noscript>` blocks from the saved document.
- Optional advanced mode keeps scripts and attempts to inline externally referenced classic scripts. External modules/import maps are left as absolute references with a warning because moving module code inline changes the base URL used for relative imports.
- Run browser work outside the GUI thread so the PySide6 window remains responsive.
- Before saving, show an in-page selection panel inside the same Playwright Chromium page. Hovering highlights DOM elements; clicking selects them. Shift+click selects the nearest parent container.
- Support two selection modes: keep only selected sections, or remove selected sections. Include mode keeps ancestor containers required to preserve page layout while removing unrelated sibling branches.
- List iframe/frame elements separately so they can be included or excluded even when their cross-origin content cannot receive pointer events from the parent document. Selected iframe elements remain iframe elements; their child documents are not yet embedded.
- Keep the preview panel and hover/selection decorations out of the saved HTML. The picker uses a Shadow DOM UI and removes its temporary styles/markers before HTML serialization.
- Stop safely when include mode has no selected items or when a selected element cannot be matched in the serialized document; do not silently fall back to saving the full page.
- Allow the user to cancel from the preview panel or by closing its Chromium window.
- Keep the selection panel's header and action footer visible while long selection and frame lists scroll independently.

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
│   ├── Grok-AppBuild-Review.md
│   └── Preview-Selection.md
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
│       │   ├── content_selection.py
│       │   ├── preview_selector.py
│       │   └── response_collector.py
│       └── ui/
│           ├── capture_worker.py
│           └── main_window.py
└── tests/
    ├── test_asset_embedder.py
    ├── test_content_selection.py
    ├── test_response_collector.py
    └── test_url_utils.py
```

## Related design notes

- [Grok AppBuild review and adopted ideas](docs/Grok-AppBuild-Review.md)
- [Preview & Selection design notes](docs/Preview-Selection.md)

## Architecture boundaries

- `domain`: capture options/results, selection models, and input validation; no Qt or Playwright dependency.
- `services`: browser navigation, interactive preview selection, HTML pruning, resource collection, and embedding; no PySide6 widgets.
- `ui`: PySide6 widgets and a `QThread` adapter that invokes the async capture service.
- `app.py`: application composition and startup.

This leaves room to add a batch coordinator, notes/metadata, reading mode, capture profiles, and persistence without putting those concerns into the current window or browser service.

## Capture Engine 0.2 notes

The 0.2 milestone took inspiration from the Grok AppBuild prototype's useful capture-engine concepts—collecting browser response bodies during the render, recursively processing imported CSS, bounding resource use, and separating the capture pipeline from the UI. The Grok artifact itself is a React/TanStack web application, not a PySide6 desktop project; its server-hosting scaffolding and post-capture-only preview are not part of this codebase.

- Browser-response collection is bounded to 50 MiB per resource, 150 MiB total response bodies, and 400 unique response bodies (redirect aliases do not consume extra slots). The on-demand fallback fetcher is separately bounded to 50 MiB per resource, 100 MiB of additional bytes, and 600 fetches.
- Common lazy attributes (`data-src`, `data-lazy-src`, `data-original`, `data-rocket-lazy-src`, and related `srcset` attributes) are promoted to ordinary resource attributes before embedding. Site-specific lazy-loading conventions may still require additional adapters.
- WP Rocket's deferred external script references are recognized when scripts are retained. This does not guarantee that its loader, delayed execution behavior, or dependent remote APIs will work in the saved file.
- External JavaScript modules and import maps are intentionally not converted into inline scripts. Their relative import resolution and dependency graph can break if an external module is moved into an inline script; the file is left with an absolute reference and a warning instead.

## Preview & Selection 0.3 notes

- The preview uses a visible Playwright Chromium window. The page is not copied to a second QtWebEngine or browser rendering surface; selection and capture operate on the same page instance.
- A small toolbar is injected into the page's Shadow DOM. It supports hover highlighting, click selection, Shift+click parent selection, selected-item removal, and a separately generated iframe/frame list.
- **Keep selected** mode retains selected nodes and the ancestor containers required to keep their layout context, while pruning unselected sibling branches. **Remove selected** mode removes the selected nodes from the document.
- The selector is built from the element's DOM path and is checked again against serialized HTML. If an include selection no longer matches, capture stops rather than unexpectedly saving the full page.
- The picker removes its host, highlight stylesheet, and temporary selection attributes before serializing HTML.
- Iframe elements can be selected or removed. Their child documents are not yet archived into the main HTML; this is a follow-up milestone.
- The selection panel is shown after the initial page load and before the lazy-load preparation pass. The user may scroll and inspect the page before confirming; the service then performs its bounded lazy-load pass. Selection reduces the saved HTML, but it does not yet avoid loading resources belonging to sections later excluded.

## 0.3.1 — Preview panel scrolling

The selection panel now constrains its central content area to the available viewport height. Long selection and iframe/frame lists scroll inside that area, while the heading and action footer remain visible. A Playwright browser test covers the long-list layout.

## 0.3.2 — CSS asset embedding reliability

CSS `url(...)` resources now use a recognized image/font file extension when the server reports a generic or plain-text MIME type. If a CSS asset cannot be embedded, its URL is made absolute instead of being left relative to the saved `file://` document, and a deduplicated warning is added to the capture result. This improves best-effort rendering and makes incomplete offline resources visible; an absolute fallback still requires network access when opened.

## Important limitations in this capture engine

A saved HTML file is a best-effort offline reconstruction, not a pixel-perfect browser snapshot. The current implementation does not fully archive iframe documents, canvas/WebGL output, shadow-DOM internals, service-worker state, media streams, or resources created only after later user interactions. Some sites also require authentication, APIs, or server-side state that cannot be made offline merely by embedding their initial assets.

The page's JavaScript is allowed to run inside the temporary Chromium session in both modes so that the page can reach its rendered state. With the default option, script elements and common script execution hooks are removed from the saved HTML. The advanced **keep scripts** option is intentionally opt-in. External classic scripts are fetched and inlined where possible, but scripts that depend on remote APIs, module imports, dynamically loaded chunks, cross-origin policies, or server state may not work offline. Treat saved active scripts as untrusted web content and open such files with care.

For a capture, the wait strategy is `domcontentloaded`, an initial bounded `networkidle` wait, a progressive scroll/image-decode/font-ready pass, and a second bounded `networkidle` wait. A site with long polling or continuous network traffic may trigger a timeout warning; the capture then proceeds with the current rendered state.

The next planned milestones are improved capture fidelity and user-directed page-layout editing. Full iframe-document archiving and an article-focused reading profile remain subsequent capabilities.
