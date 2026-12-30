# Preview & Selection — design notes (introduced in 0.3.0; refined in 0.3.1)

## User flow

1. Enter a URL and output path in the PySide6 window.
2. Start **Preview and save**.
3. WebPageKeep opens a visible Playwright Chromium window and renders the page once.
4. The user selects a mode in the in-page toolbar:
   - **Keep only selected**: retain selected elements and the ancestor containers required for layout; prune unrelated sibling branches.
   - **Remove selected**: remove selected elements and preserve the rest of the page.
5. Click **Confirm selection and save**. The existing page instance is serialized and passed to the asset embedder.
6. The toolbar, hover overlay, highlight stylesheet, and temporary selection attributes are removed before serialization.

The user can click the page to select an element, use Shift+click to select its nearest parent container, remove a selected item from the panel, select iframe/frame elements from a dedicated list, or cancel the operation.

## Implementation boundaries

- `domain.models.ContentSelection` and `SelectionItem` contain the user selection without importing Qt or Playwright.
- `services.preview_selector` owns the in-page Shadow DOM picker and waits asynchronously for the user's decision.
- `services.content_selection` applies the selected CSS paths to serialized HTML using BeautifulSoup.
- `services.capture_service` owns the same Playwright page from navigation through selection and final capture.
- `ui.capture_worker` runs the async service away from the Qt GUI thread and reports cancellation separately from failure.

## Selector strategy

The picker generates a CSS path from the clicked element to `body`. Element IDs are escaped with `CSS.escape`; otherwise, same-tag siblings are disambiguated with `:nth-of-type()`. The path is resolved again against the serialized HTML. This is more stable than relying on positional indexes alone, but pages that rebuild their DOM after selection can still invalidate a path. Include mode fails closed when no selected element matches, rather than saving the full page unexpectedly.

## Iframe handling

Cross-origin iframe internals cannot be picked by the parent document's pointer handler, so the picker separately enumerates `iframe` and `frame` elements. Those frame elements can be selected or removed. In 0.3.0, selecting a frame retains its iframe element and URL; it does not yet inline the child document. The generated HTML includes a warning when iframe/frame elements remain.

## Panel scrolling (0.3.1)

The panel is a bounded flex column. Its header and footer do not shrink, and the central body has a viewport-relative maximum height, `min-height: 0`, and vertical overflow scrolling. This keeps the selection controls and confirmation actions reachable even when the selected-element or iframe/frame list is long. Horizontal overflow is clipped inside the body, and scroll chaining is contained there.

The browser-level regression test creates a long iframe list and verifies that the body overflows internally while the footer remains inside the visible panel.

## Known limitations

- The Chromium preview is a separate visible browser window with an injected selection toolbar, not an embedded Qt widget.
- The selection panel appears after the initial navigation/network wait and before the bounded lazy-load pass. The user can scroll while inspecting the page. After confirmation, the existing lazy-load pass still visits the full page, so resources from subsequently excluded sections may already have been downloaded.
- DOM elements inside a shadow root are represented by their host element; this picker does not traverse arbitrary shadow roots.
- Canvas/WebGL, media streams, service workers, and full iframe-document archiving remain outside this milestone.
- The in-page toolbar assumes the site does not deliberately interfere with its document-level pointer/click event handlers. A future isolated-world implementation may harden this boundary further.
