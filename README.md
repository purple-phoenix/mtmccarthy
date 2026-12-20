# Personal Website

A modern, professional personal website built with Flask featuring a blog, projects showcase, interactive study tools, and resume.

## Features

- 🏠 **Homepage**: Beautiful landing page with hero section and featured content
- 📝 **Blog**: Markdown-based blog system with syntax highlighting and category filter pages
- 🧠 **Study Tools**: Self-contained browser exercises with private, instant answer checking
- 🚀 **Projects**: Showcase your work with detailed project cards
- 📄 **Resume**: Professional resume with timeline view
- 📱 **Responsive Design**: Mobile-first design using Tailwind CSS
- 🎨 **Modern UI**: Polished interface with smooth animations and gradients
- 🔍 **SEO**: Per-page meta descriptions, canonical URLs, Open Graph/Twitter tags, JSON-LD structured data, plus dynamically generated `/sitemap.xml`, `/robots.txt`, and `/feed.xml` (RSS)

## Tech Stack

- **Backend**: Python 3.10+, Flask
- **Frontend**: HTML5, Tailwind CSS, JavaScript
- **Content**: Markdown for blog posts, JSON for projects
- **Icons**: Font Awesome

## Installation

1. **Clone the repository**
   ```bash
   git clone https://github.com/purple-phoenix/mtmccarthy.git
   cd mtmccarthy
   ```

2. **Create a virtual environment**
   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```

3. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

4. **Run the application**
   ```bash
   python app.py
   ```

   The app reads its Flask session key from the `SECRET_KEY` environment
   variable. When running locally with `python app.py` you can leave it
   unset and an ephemeral key is generated for you. In production (Vercel imports
   `app.py`'s `app`) it is required; the app refuses to start without it:
   ```bash
   export SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
   ```

5. **Visit the website**
   Open your browser and navigate to `http://localhost:8000`

## Running Tests

Install the dev dependencies, then run pytest:

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest -m "not e2e"   # fast unit/integration tests (no network needed)
```

The browser suite needs a Playwright browser and the pinned axe-core script:

```bash
python -m playwright install chromium
npm ci
pytest -m e2e         # smoke tests and a desktop/mobile axe audit of the sitemap
pytest                # everything
```

All tests are offline and deterministic: external HTTP (Chess.com, Lichess)
is mocked in the unit tests, and the smoke tests stub CDN requests. CI
(`.github/workflows/ci.yml`) runs both suites on every pull request and on
pushes to `main`.

The axe audit checks initial page states at mobile and desktop widths and fails
on serious or critical findings. The offline run covers the chess empty state
and blocks third-party resources. The audit includes the interactive demos
without exceptions. Browser tests also cover the skip link on both page layouts,
keyboard use of the desktop Interests menu, keyboard focus preservation across
redraws in the exam-scheduling stepper (including moving focus to Reset when
Step or Run All disables itself on completion, and ignoring auto-repeated
Enter so a held key cannot reset the finished run), and text contrast in the
revealed min-cut result.

## Project Structure

```
.
├── app.py                 # Main Flask application
├── requirements.txt       # Python dependencies
├── requirements-dev.txt   # Test dependencies (pytest, Playwright, Pillow, pypdfium2)
├── pytest.ini             # Pytest configuration (e2e marker)
├── README.md             # This file
├── DEPLOYMENT.md          # Deployment and preview runbook
├── AGENTS.md / CLAUDE.md  # Contributor guidance for coding agents
├── package.json           # Tailwind CLI tooling
├── package-lock.json      # Locked tooling dependencies
├── tailwind.config.js     # Tailwind content globs
├── .github/
│   └── workflows/
│       └── ci.yml       # CI: unit + Playwright smoke tests
├── assets/
│   └── css/
│       └── tailwind.css # Tailwind source + site-wide custom CSS
├── content/
│   ├── blog/            # Published Markdown posts
│   ├── drafts/          # Unpublished posts excluded from the site
│   ├── projects.json    # Projects data
│   └── travel.json      # Trips for the /travel map (photos under static/images/travel/)
├── scripts/             # Travel import tools and offline place data
├── templates/           # Jinja2 pages, shared partials, sitemap.xml, and feed.xml
├── static/
│   ├── audio/           # Interview recordings
│   ├── css/             # Committed Tailwind build (main.css)
│   ├── images/          # Blog hero images and other assets
│   ├── js/              # Browser scripts and interactive visualizations
│   └── vendor/          # Vendored libraries
└── tests/               # Pytest suite (tests/e2e/ = browser smoke tests)
```

## Customization

### Adding Blog Posts

Create a new markdown file in `content/blog/` with the following front matter:

```markdown
---
title: "Your Blog Post Title"
date: "2024-01-15"
category: "Category Name"
excerpt: "Short description of the post"
read_time: "5"
---

Your blog content here in markdown...
```

CI checks all five required fields. Use a valid calendar date in `YYYY-MM-DD` format.
A post with a missing or invalid date is hidden on the live site and logged as a warning. A valid future date passes validation and the post still appears.
Posts are ordered newest first. Posts with the same date are ordered by slug
from A to Z, using the filename without `.md` as the slug.

The `category` gives the post a filterable category page at `/blog/category/<slug>` (the slug is derived automatically from the name, e.g. `AI & Machine Learning` → `ai-machine-learning`) — categories come entirely from post front matter, so there is no separate list to maintain.

The search meta description uses `search_description` when provided and falls back to `excerpt`. If a new post's excerpt exceeds 160 characters, provide an override of 160 characters or fewer using complete sentences from the excerpt. If no complete sentence fits, edit the excerpt to include a shorter summary sentence. Social-share (Open Graph and Twitter) descriptions and the RSS summary use the full excerpt.

The RSS feed (`/feed.xml`) sets channel `<lastBuildDate>` to the newest published post's `date` at `00:00:00 +0000`, falling back to the current UTC time when no valid posts are published. Editing an existing post's excerpt, title, category, or body without changing the newest `date` leaves `<lastBuildDate>` and item `<pubDate>` values unchanged even when the feed XML changes.

The sitemap description test checks every sitemap route for sentence-ending punctuation and a description of 160 characters or fewer. A few existing routes have recorded ceilings above 160 characters and can use any shorter description.

An optional `image_url` supplies a hero image and must point to a real file under `static/images/`. A non-SVG hero image also becomes the post's social-share image.

Before committing a photo, apply its EXIF orientation, resize it to at most 1,600 pixels on the long edge, and save a fresh copy with the capture metadata stripped. With Pillow from `requirements-dev.txt`, use `ImageOps.exif_transpose(image)`, call `thumbnail((1600, 1600), Image.Resampling.LANCZOS)`, clear `image.info` on the resulting image, and save without passing any metadata to the encoder. For travel photos, the importer below does this for you.

Run `python -m pytest tests/test_image_assets.py` before committing. The test checks for capture metadata and caps each image at 500,000 bytes, with named ceilings for existing larger files. For photos of screens, check that the important text stays legible after resizing.

### Adding Projects

Edit `content/projects.json` to add or modify projects:

```json
{
  "slug": "project-name",
  "title": "Project Name",
  "description": "Project description",
  "tags": ["Tag1", "Tag2"],
  "status": "Active",
  "featured": true,
  "github_url": "https://github.com/username/repo",
  "demo_url": "https://demo-url.com",
  "paper_url": "https://example.com/paper.pdf",
  "blog_url": "/blog/related-post",
  "image_url": "/static/images/project-feature.png",
  "highlights": [
    "Feature 1",
    "Feature 2"
  ]
}
```

The `slug` creates the detail page at `/projects/<slug>`. Link fields are optional, including `github_url`, `demo_url`, `paper_url`, and `blog_url`; omit any that are not public. If provided, `image_url` must point to a real file under `static/images/`.

The search meta description uses `search_description` when provided and falls back to `description`. If a new project's description exceeds 160 characters, provide an override of 160 characters or fewer using complete sentences from the description. If no complete sentence fits, edit the description to include a shorter summary sentence. Social-share descriptions use the full project description.

`repo_visibility` (`public`, `private`, or `local`) records whether the code can be linked: `github_url` is only allowed when it is `public` (check with `gh repo view <owner/repo> --json visibility`). `related` is an optional list of other project slugs shown at the bottom of the detail page.

**Case studies.** Adding a `case_study` object turns a project into a case study: it moves to the top of `/projects`, gets the case-study layout on its detail page, and its `featured` flag puts it on the home page. Required: `strengths` (keys of `CASE_STUDY_STRENGTHS` in `app.py`), `summary`, and non-empty string lists `problem`, `constraints`, `built`, `verification`, `results`. Optional: `timeline`, `repo_note` (shown for private repos), `metrics` (`[{"value": "128", "label": "tests ..."}]`), `delivery` (how coding agents were used), and `todos`, which appear in an amber TODO box only in Flask debug mode (`python app.py`). Use only numbers you can trace to a repo, CI run, or doc; anything else goes in `todos`. `load_projects()` validates every entry and raises on a malformed one, so `pytest` catches it.

### Adding Trips (Travel page)

`/travel` shows an interactive map (vendored Leaflet + OpenStreetMap tiles) built from `content/travel.json`; clicking a marker or trip card opens that trip's photo gallery. Photos are **copies committed in this repo** under `static/images/travel/<slug>/` — Google Photos can't be read by a website any more, so you export the photos you want and the site serves resized, metadata-free copies itself. No API keys.

**One trip at a time** (`pip install -r requirements-dev.txt` first, for Pillow):

1. In [Google Photos](https://photos.google.com), select the photos for the trip, open the ⋮ menu → **Download** (unzip if needed).
2. Run the script with the photo files in the order you want them to appear. Every path must point to a regular file. If a file is missing or you pass a directory, the script lists all invalid paths and stops before reading EXIF or staging photos. The gallery and `content/travel.json` stay unchanged. Correct the paths and rerun the full batch.

   ```bash
   python scripts/add_trip.py --slug lisbon-2025 --name "Lisbon" --country "Portugal" \
       --lat 38.72 --lng -9.14 --start 2025-05-10 --end 2025-05-17 \
       --summary "A week of tiled streets and pastéis de nata." \
       --album-url "https://photos.app.goo.gl/..." ~/Downloads/lisbon/*.jpg
   ```

   It resizes each photo to a 1600px WebP plus a 400px thumbnail, **strips all EXIF/GPS/camera metadata**, writes them to `static/images/travel/lisbon-2025/`, and appends (or replaces, by slug) the entry in `content/travel.json`. `--lat/--lng` default to the first photo's EXIF GPS and `--start/--end` to the EXIF capture dates. `--album-url` is optional and shows as "See the full album". Re-running with the same slug replaces that trip's photos, which is how you replace the shipped `"sample": true` placeholder trips (Boston, Lisbon).

   Replacements validate `content/travel.json` first, stage new WebP files in a sibling temporary directory, swap the gallery directory in place, and commit by atomically replacing `content/travel.json` while holding an exclusive advisory lock on the target `--root` (serializing concurrent `add_trip.py` runs across threads and processes). Handled errors before the atomic manifest replacement restore the prior gallery and manifest first and remove temporary staging and manifest files on a best-effort basis; if post-commit backup cleanup fails, the newly committed gallery and manifest are kept and the hidden `.<slug>.backup-*` directory can be removed manually. Crash recovery limit: because POSIX cannot combine a directory rename and a separate file replacement into one kernel transaction, an abrupt kill (`SIGKILL`) or power loss between the gallery swap and the manifest replacement cannot run rollback; restore `static/images/travel/.<slug>.backup-*` or re-run `add_trip.py` to recover. The advisory lock only coordinates `add_trip.py` invocations, not manual edits to `content/travel.json`.
3. Optionally edit `alt`/`caption` text per photo in `content/travel.json`, then run `pytest -m "not e2e"` — the static-reference test fails if any referenced photo is missing — and commit the JSON and the new images.

**Many trips at once from a Google Takeout export** (grouping is automatic):

Set grouping limits when creating the proposal in step 2. Both `--max-km` and `--gap-days` accept finite, non-negative numbers, including fractions. For example, `--gap-days 0.5` allows up to 12 hours between photos. Use `--max-km 0` for identical locations or `--gap-days 0` for identical capture times. Invalid limits stop the import before it scans photos or writes a proposal.

1. At [takeout.google.com](https://takeout.google.com) deselect all, select **Google Photos**, export, download, and unzip.
2. `python scripts/import_takeout.py ~/Downloads/Takeout/Google\ Photos` reads each photo's capture time and GPS from verified Takeout JSON sidecars (falling back to EXIF), reverse-geocodes **offline** against the bundled `scripts/places.json`, clusters photos into trips (same place within 150 km, gaps over 5 days start a new trip), skips photos with no location or time, and writes `content/travel-proposal.json` (git-ignored).

   The importer tries `<photo>.json`, then `<photo>.supplemental-metadata.json`, then `<stem>.json`. A missing title is allowed for the first two and for a stem with no other possible owner. Otherwise it looks for one usable JSON file starting literally with the first 40 stem characters (the whole stem if shorter). This last search requires a matching title and skips other photos' exact sidecars. Conflicting titles, symlinks and unreadable files are skipped. Invalid `geoDataExif` does not erase valid time or `geoData`.

   Titles are compared case-insensitively in Unicode NFC. Each exported `_` can match one punctuation mark or symbol in the title (for example `'`, `%`, `#` or `&`). It cannot replace a letter, digit or space. The importer treats `.jpg` and `.jpeg` as equivalent. For example, `IMG_1234.jpg` can use `IMG_1234.jpeg.json` with a matching title only if `IMG_1234.jpeg` is absent.

   For a 46- or 47-character exported stem, the title can be longer if its beginning matches the entire stem. Count characters before any trailing copy number such as `(1)`. A numbered photo needs the same number on the JSON, even when the JSON stem is shorter. The title may omit that number for long stems or for either exact sidecar form (for example `IMG_1(1).jpg.json` titled `IMG_1.jpg`). Only the two exact forms allow a title without an extension. Neither `IMG_1.jpg(1).json` nor `IMG_1.jpg.supplemental-metadata(1).json` is supported. Originals that export to identical names can still be indistinguishable.

3. Review the proposal: fix names/slugs, write a `summary` for each trip, delete trips you don't want, trim `photos` lists.
4. `python scripts/import_takeout.py --apply` runs `add_trip.py` for every remaining trip. Tune with `--max-km` / `--gap-days`.

Trip fields: `slug`, `name`, `country`, `lat`, `lng`, `date_start`, optional `date_end`, `summary`, `photos` (`src`, optional `thumb`, `alt`, `caption`, relative to `static/`), optional `album_url`, optional `sample`. The file is validated on load (ranges, ISO dates, slug format, non-empty photos).

### Customizing Personal Information

1. **About Page**: Edit `templates/about.html`
2. **Resume**: Edit `templates/resume.html`
3. **Contact Info**: Update links in `templates/base.html` footer
4. **Navigation**: Modify the navigation menu in `templates/base.html`

### Styling

The website uses Tailwind CSS compiled ahead of time with the Tailwind CLI into `static/css/main.css` (committed — the server never runs Node). To customize colors, gradients, or styles:

- Modify `gradient-text` and the other custom CSS in `assets/css/tailwind.css`
- Update Tailwind utility classes in templates
- Then rebuild the stylesheet and commit the result:

```bash
npm install        # once
npm run build:css  # or: npm run watch:css while developing
```

New Tailwind classes must appear in the content globs in `tailwind.config.js` (templates, `static/js/`, blog markdown, `content/projects.json`) or they will be purged from the build.

## Deployment

The app refuses to start in production without the `SECRET_KEY` environment
variable (see step 4 of Installation) — set it on whichever platform you use.

### Deploying to Vercel (Production)

Production runs on the Vercel Hobby project `matt-mccarthys-projects/mtmccarthy`, Git-linked to this repository. Pushes to `main` deploy to production; other branches get previews behind Vercel Authentication. The **Flask** Framework Preset runs `app.py`'s `app` with dependencies from `requirements.txt`, without a `vercel.json` or gunicorn start command. Set `SECRET_KEY` as a sensitive variable for Production + Preview in the project's Settings → Environment Variables. See [DEPLOYMENT.md](DEPLOYMENT.md) for domains, preview checks, and rollback instructions.

Absolute URLs (canonicals, OG tags, sitemap, RSS feed) are built from `SITE_URL`, which defaults to `https://mattmccarthy.dev` — set the `SITE_URL` environment variable if the site is served from a different origin.

### Deploying to PythonAnywhere

1. Upload your files to PythonAnywhere
2. Set up a web app using Flask
3. Point it to your `app.py` file
4. Reload the web app

### Deploying to VPS

1. Install dependencies on your server
2. Use a WSGI server like Gunicorn:
   ```bash
   pip install gunicorn
   gunicorn -w 4 -b 0.0.0.0:8000 app:app
   ```
3. Set up nginx as a reverse proxy
4. Configure SSL with Let's Encrypt

## License

This project is open source and available under the MIT License.

## Contact

Feel free to reach out if you have questions or suggestions!

- Email: matttmccarthy66@gmail.com
- GitHub: [@purple-phoenix](https://github.com/purple-phoenix)
- LinkedIn: [Matt McCarthy](https://www.linkedin.com/in/matt-mccarthy-96b64598/)

---

Built with ❤️ using Flask and Tailwind CSS

