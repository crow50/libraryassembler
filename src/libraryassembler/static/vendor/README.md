# Vendored browser assets

Everything the browser loads ships inside the package and is served from `/static/` (ADR 0005: nothing loads from a CDN, so the app works offline on a NAS). Each library sits in its own folder with its licence file beside it.

| Folder | Library | Version | Licence | Taken from |
|---|---|---|---|---|
| `htmx/` | [htmx](https://htmx.org) | 2.0.11 | 0BSD | `dist/htmx.min.js` and `LICENSE` of the npm package `htmx.org@2.0.11` |
| `pico/` | [Pico CSS](https://picocss.com) | 2.1.1 | MIT | `css/pico.min.css` and `LICENSE.md` (kept here as `LICENSE`, like the others) of the npm package `@picocss/pico@2.1.1` |

The files are byte for byte what the npm packages contain (the packages' registry integrity hashes were checked before copying; for Pico the `npm pack` tarball's sha512 equals the registry's `dist.integrity`). SHA-256 of the copies:

    d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717  htmx/htmx.min.js
    fbc9a63fc9fc9f72d12fd7fc9806e11fa9f77ae4f9cad146b27003a1119ba3db  pico/pico.min.css

To upgrade one, download the new release the same way, replace its folder, update this table and the hashes, and let `tests/test_static_assets.py` confirm nothing in the package points at another host. Upgrade deliberately, not automatically.

Pico replaced water.css in #172 (the visual design pass). `static/app.css` sits on top of it: it keeps every colour in two token blocks (light, and dark following the device) and maps them onto Pico's variables, and `tests/test_theme_contrast.py` checks the pairs.
