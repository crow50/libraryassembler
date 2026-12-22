# Vendored browser assets

Everything the browser loads ships inside the package and is served from `/static/` (ADR 0005: nothing loads from a CDN, so the app works offline on a NAS). Each library sits in its own folder with its licence file beside it.

| Folder | Library | Version | Licence | Taken from |
|---|---|---|---|---|
| `htmx/` | [htmx](https://htmx.org) | 2.0.11 | 0BSD | `dist/htmx.min.js` and `LICENSE` of the npm package `htmx.org@2.0.11` |
| `water.css/` | [water.css](https://watercss.kognise.dev) | 2.1.1 | MIT | `out/water.css` and `LICENSE.md` of the npm package `water.css@2.1.1` |

The files are byte for byte what the npm packages contain (the packages' registry integrity hashes were checked before copying). SHA-256 of the copies:

    d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717  htmx/htmx.min.js
    47073611dda0977c57c95d5bbda291084a589e5c7af197fa4d09822657249a0e  water.css/water.css

To upgrade one, download the new release the same way, replace its folder, update this table and the hashes, and let `tests/test_static_assets.py` confirm nothing in the package points at another host. Upgrade deliberately, not automatically.

The `water.css` stylesheet is the same file the landing page used to fetch from jsDelivr (`water.css@2/out/water.css`), so pages look the same.
