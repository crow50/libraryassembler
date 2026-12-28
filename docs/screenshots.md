# Review screenshots

`e2e/screenshots/capture.py` takes the same fixed set of pictures every time, so a person, or a Gemini review (see
the workspace CLAUDE.md), can look at every page in one go and compare before with after.

## Run it

```bash
pip install -e ".[screenshots]"
python -m playwright install chromium      # once
python e2e/screenshots/capture.py                  # writes screenshots/latest/
python e2e/screenshots/capture.py --label before   # writes screenshots/before/, to keep one set while you change the UI
```

It is a script, not a test: pytest does not collect it, CI does not run it, and `pip install -e ".[dev]"` does not
pull in Playwright.

## What it writes

```
screenshots/<label>/            label defaults to "latest"; git-ignored
  manifest.json                 what each file is, the viewports, the clock
  phone/NN-<id>.png             390x844 at 2x, touch, full page, light
  phone-dark/NN-<id>.png        the same, with the device set to dark
  desktop/NN-<id>.png           1280x800 at 1x, full page
```

Hand the folder to a reviewer in one call, for example
`gemini -p "Review these screens" @screenshots/latest/` from the repository root.

## Why two runs give the same bytes

- **Fixed data.** For each viewport it starts the real server on a free port with a new data directory
  (`LIBRARYASSEMBLER_HOME`). `e2e/screenshots/seed.py` puts a made-up library in it first: nine books and audiobooks of
  invented authors, two series, wants, a download at 42%, a search due later, an upload that arrived with one item that
  needs a look, an indexer and a download client, and a cover for each ebook that the capture script draws as a title
  card (the covers folder is where the server keeps covers it fetched, so no network is needed). Then the script reads
  the one-time setup code from the console and makes the admin Avery and the member Blake through the pages themselves.
  Names and passwords are made up. Nothing is read from a real library, and Open Library is switched off in the data.
- **Fixed clock.** `page.clock.set_fixed_time` pins the browser's `Date` to 15 June 2030, and `seed.py` puts every moment
  relative to it. Times on the pages are `<time>` elements the browser rewrites in its own zone (New York here). The date is
  years ahead of the real clock on purpose: the server's background searcher uses the real clock and only touches a wanted
  book whose next search is already due, so with every seeded moment in the future it stamps nothing and two runs read the
  same. (If this ever needs to run after June 2030, move `NOW` forward.) A new page that shows an unseeded server time must
  pin or mask it here.
- **Same folder and port.** Each viewport's data directory is `<tmp>/libraryassembler-shots/<viewport>` and its port is
  fixed (when free), so the Settings pages that print them read the same. The seed also moves the provenance moments to
  the pinned time. The History page's times are masked (the admin and Blake are made through the pages, at the real time).
  Two runs on one commit draw identical pictures: that is checked by comparing the files.
- **Nothing moving.** `animations="disabled"`, `caret="hide"`, reduced motion, no service worker, fonts awaited,
  locale `en-US`, time zone New York, light scheme, fixed viewports. The app serves its own CSS and htmx, so there is
  no network to vary.
- **Masked.** The footer version line changes with the build, so it is painted over (the magenta bar).

Add a page in the `SHOTS` list in `capture.py`: one decorated function that gets the page there, and the text that
must show before the picture is taken. The Add page (the empty search and the by-hand form) is in the set; its results need a metadata provider, which
the run does not have (it never reaches out), so a results page is not pictured. The release results page (and the Wanted list) need an indexer and something wanted, which the run does not set up, so they are not pictured either; the phone layout of their tables is checked by rendering the page and taking it at 390 px (#227). The real library screens are in the menu but
not built yet; add them as they are.
