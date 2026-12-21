---
status: accepted
---

# Server-rendered pages, no separate frontend build

The web UI is server-rendered: Flask routes render Jinja templates, and actions are plain form posts that redirect back to a page. There is no React app, no Node toolchain and no frontend build step. This follows [0004](0004-sqlite-default-portable-by-construction.md): one process, one package.

## Decisions

- **Pages are rendered on the server** from templates shipped in the package. State changes are form posts followed by a redirect, so every screen is a plain, bookmarkable page.
- **Small enhancements are allowed, a client-side framework is not.** A few lines of plain JavaScript or htmx may be added where a full-page reload hurts (live progress on a grab, polling a long move, replacing one row after an action). htmx is the one library named here: a form or link says what to request and what to replace, and the server answers with an HTML fragment, so no JSON API is needed. It is vendored in the package, never loaded from a CDN, so the app works offline on a NAS.
- **A versioned JSON API exists alongside the pages (0009).** The pages do not depend on it: they are rendered on the server and call the same service layer. The endpoints htmx uses for fragments exist only where a page needs one and are not part of the API.
- **The screens are the same either way.** This choice fixes how they are built, not what they show; screen detail stays in the configuration-surface fog.

## Considered Options

- **React over a JSON API.** Rejected: it adds a second toolchain, a build step and a second place for logic to live, in a one-process, one-package app run by a household. The prototype of the bulk-move preview with undo (`research/frontend-approach`) showed the same flow in both; the React version bought nothing the household needed, and the server-rendered version's full-page reload was acceptable. Re-evaluate if a screen proves to need rich client state.

## Consequences

- Contributors need only Python to work on the UI, and there is nothing to build before shipping.
- Heavily interactive screens (the bulk preview with many selections, live progress) are shaped by what forms and light enhancement can do. If one cannot, that screen can adopt a small client-side widget without changing the rest.
- Moving to a separate frontend later means rebuilding the screens; the JSON API of [0009](0009-api-mcp-and-agent-integration.md) would already exist, which is why this is recorded.
- `docs/ARCHITECTURE.md` (React) is already slated for removal by the first implementation tickets; this ADR is another reason it contradicts the decisions.
