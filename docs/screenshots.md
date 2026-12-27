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
  phone/NN-<id>.png             390x844 at 2x, touch, full page
  desktop/NN-<id>.png           1280x800 at 1x, full page
```

Hand the folder to a reviewer in one call, for example
`gemini -p "Review these screens" @screenshots/latest/` from the repository root.

## Why two runs give the same bytes

- **Fixed data.** For each viewport it starts the real server on a free port with a new, empty data directory
  (`LIBRARYASSEMBLER_HOME`), reads the one-time setup code from the console, and makes the admin Avery and the member
  Blake through the pages themselves. Names and passwords are made up in the script. Nothing is read from a real library.
- **Fixed clock.** `page.clock.set_fixed_time` pins the browser's `Date`. No page shows a server time yet; when one
  does, pin it or mask it here.
- **Nothing moving.** `animations="disabled"`, `caret="hide"`, reduced motion, no service worker, fonts awaited,
  locale `en-US`, time zone New York, light scheme, fixed viewports. The app serves its own CSS and htmx, so there is
  no network to vary.
- **Masked.** The footer version line changes with the build, so it is painted over (the magenta bar).

Add a page in the `SHOTS` list in `capture.py`: one decorated function that gets the page there, and the text that
must show before the picture is taken. The Add page (the empty search and the by-hand form) is in the set; its results need a metadata provider, which
the run does not have (it never reaches out), so a results page is not pictured. The release results page (and the Wanted list) need an indexer and something wanted, which the run does not set up, so they are not pictured either; the phone layout of their tables is checked by rendering the page and taking it at 390 px (#227). The real library screens are in the menu but
not built yet; add them as they are.
