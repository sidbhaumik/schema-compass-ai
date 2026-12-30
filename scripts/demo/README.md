# Walkthrough video

`record.mjs` records the Schema Compass walkthrough: a narrated, captioned tour of the app for data and business analysts, about six minutes long. It covers:
- creating a project from a sample
- finding a source, and the evidence behind it
- recording decisions and bulk mapping
- tracking progress
- value mappings, data quality rules and table rules
- draft load SQL
- sign-off and the S2T export
- the dbt project for engineers
- data checks on the loaded table
- importing metadata from Unity Catalog, and refreshing it
- notifications to a Slack or Teams channel
- adapting the app to your own migration
- backing up a project, restoring it, and bringing back a deleted one

It runs the app on a temporary, empty project folder, drives it in headless Chrome, and draws the captions and highlights on the page. It narrates each scene with the macOS `say` voice and joins everything with ffmpeg. Nothing is downloaded, and your own projects are never touched.

The sample's target tables don't exist in Databricks, so for the data checks scene `serve.py` starts the app with a stand-in warehouse: it runs the app's own query on made-up rows in an in-memory SQLite table. The narration and caption say the data is made up. For the Unity Catalog import, it lists the sample's own target tables.

## Requirements

- macOS, for the `say` narration
- Google Chrome
- ffmpeg, built with libx264
- Node 22 or newer, for its built-in WebSocket and fetch
- The project's Python environment (`.venv`), as for running the app

## Run it

```bash
node scripts/demo/record.mjs
```

The output goes to `demo-out/`, which git ignores:

| File | What it is |
|---|---|
| `schema-compass-demo.mp4` | The video, 1920 × 1080 |
| `schema-compass-demo.srt` | Subtitles of the narration |
| `chapters.txt` | Chapter timestamps, ready to paste into a video description |
| `narration.md` | The script |
| `frames/` | Every captured screen |

Options:
- `--frames-only` captures the screens without narrating or encoding, for a quick look.
- `--voice Daniel --rate 170` changes the narration voice and speed (`say -v '?'` lists the voices).
- `--out <folder>` writes somewhere else.
- `--python <path>` runs the app with another Python, for example a virtualenv outside an iCloud-synced folder, where offloaded files make startup slow.
- `--port 8765` sets the app's port; Chrome uses the next one.

## Change it

Each scene in `scenes.mjs` has a title, its narration, and the steps that set up the page and capture shots:
- `s.click(selector)`, `s.type(selector, text)` and `s.scroll(selector)` drive the page. A selector can end in ` :: text` to pick the element containing that text.
- `s.shot(caption, { highlight, weight })` captures the screen with a caption, outlines the `highlight` elements, and takes a `weight` share of the scene's narration time.
- `s.api(path, body)` and `s.upload(path, fields, file)` call the app's API, which is how `seed()` fills in a team's earlier work.

A scene lasts as long as its narration, plus a short pause. To show the walkthrough on your own domain, change the sample in the `project` scene and the tables and fields the later scenes open.
