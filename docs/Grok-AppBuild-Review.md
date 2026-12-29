# Grok AppBuild review — WebPageKeep inspiration notes

## Executive summary

The supplied Grok AppBuild ZIP is a web application, not a Windows/PySide6 desktop application. Its UI is built with React 19, TanStack Router/Start, Vite, and TypeScript. Page capture runs in a server-side Playwright/Chromium service; the browser-based app keeps recent captures in IndexedDB.

The ZIP is useful as a product and capture-pipeline reference, but its application shell is not a suitable base for this project. WebPageKeep remains a native PySide6 application with a local Playwright capture engine.

## What is worth keeping as inspiration

- **Observe browser responses during rendering.** The capture code listens to successful Playwright responses and retains eligible response bodies. Reusing these bodies avoids a second request for resources that Chromium has already loaded and can preserve authenticated/session-dependent assets.
- **Treat CSS as a dependency graph.** The prototype follows `@import` rules and rewrites CSS `url(...)` references, rather than only embedding the first stylesheet.
- **Make resource use bounded.** It limits individual asset size, aggregate output size, and the number of fallback fetches. The numerical limits are product-specific and should not be copied without testing desktop-page sizes.
- **Separate capture from the interface.** The server-side capture and archive logic is distinct from the React components. This reinforces our own `domain` / `services` / `ui` boundary.
- **Make recent captures discoverable.** Its “shelf” concept is a useful later product idea. In a desktop app, persistent local history can eventually use SQLite or another local store rather than browser IndexedDB.
- **Keep the interface focused.** The URL-first layout, a clearly separated advanced script option, a strong primary action, and a saved-items area are useful visual/product cues.

## Important gaps relative to WebPageKeep's goal

- **Different deployment model.** A server-hosted web app has server routing, deployment, and network-security concerns that a local desktop application does not share. Its React/TanStack/Vercel scaffolding, app-builder metadata, and web authentication/PWA pieces are not needed here.
- **Its preview is post-capture.** The archive screen previews an already-created HTML document in an iframe. It does not let the user select page sections before the final archive is written.
- **No content-region picker.** The supplied build does not implement hover-to-highlight DOM selection, include/exclude rules, or a user-controlled iframe picker.
- **Iframe documents are not archived.** The prototype makes iframe URLs absolute, but does not reconstruct the contents of those child documents.
- **CSS parsing is regex-oriented.** Its CSS URL/import handling is a useful proof of approach, but regular expressions are fragile around escapes, nested syntax, quoted URLs, and complex CSS. WebPageKeep uses `tinycss2` tokenization instead.
- **Site-specific lazy loading is incomplete.** The prototype does not provide the WP Rocket `data-rocket-src` handling needed by the MobiDev test case.
- **The static fallback is not equivalent to browser rendering.** A simple HTTP fetch fallback may return useful HTML, but it cannot promise the rendered appearance that defines WebPageKeep.
- **Its default resource budgets are tight for desktop archiving.** The supplied limits are suitable to that hosted product's constraints, not necessarily to large articles and media-rich pages on a user's own PC.

## Decisions for WebPageKeep 0.2

The 0.2 capture-engine work adopts the ideas, not the Grok source code or its web-app architecture:

1. Collect image, font, stylesheet, and optional script response bodies during the real Chromium render.
2. Reuse captured response bodies during HTML rewriting; fetch only missing referenced assets through the browser context request client.
3. Parse CSS with `tinycss2`, recursively processing `@import` and nested `url(...)` resources.
4. Recognize common lazy attributes and WP Rocket's deferred external script attributes.
5. Bound response-cache and fallback-fetch memory/traffic, and report resources that could not be embedded.
6. Keep the core independent of PySide6; run the capture service outside the UI thread.

The response collector also deduplicates redirect aliases and overlapping response events so a response body is not counted twice against the cache budget.

## Decisions for later milestones

- **0.3 Preview & Selection:** Open the already-rendered Playwright page in a pre-save selection workflow. Hovering highlights DOM candidates; users include/exclude sections and choose whether to retain individual iframe/embed regions. The final capture is generated from that selection.
- **0.4 Frame archival:** Reconstruct selected iframe documents as part of the single-file archive where technically possible; keep clear warnings for inaccessible, sandboxed, or state-dependent frames.
- **0.5 Reading mode:** Offer an automatic article-focused selection profile, but always allow manual correction before saving.
- **0.6 Batch/history/notes:** Add orchestration and local archive metadata after the single-page capture workflow is stable.

## Security and trust boundaries

The Grok server app includes protections against requests to local/private network destinations (SSRF). Such protection is important for a public multi-user capture service. A local desktop tool has a different trust boundary: a user may legitimately want to archive a local development server or an intranet page. We should not blindly block all private addresses, but we should validate schemes, avoid unsafe redirects where appropriate, and make any restricted-network policy explicit if a future hosted mode is introduced.

The optional “keep scripts” feature also remains an explicit opt-in. Embedding a script makes it portable; it does not make it safe or self-sufficient offline. Active saved scripts may still call external APIs or use server-side state.

## Bottom line

Grok's strongest contribution is the browser-response collection and bounded resource-processing idea. Its application architecture and after-the-fact preview do not match our product. WebPageKeep should stay native, local-first, and selection-before-save, with a more robust CSS parser and an explicit path toward selectable DOM regions and iframe archiving.
