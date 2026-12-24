<div align="center">

# 📸 PID Bangladesh UploadBot

**Every press photo the Bangladesh government publishes, archived on Wikimedia Commons, automatically.**

The bot scrapes the [Press Information Department](https://pressinform.gov.bd/pages/daily-photos) every hour. It cuts each photo away from its printed Bengali caption, OCRs and translates the caption, writes a Commons-compliant filename, and uploads the result with bilingual metadata. It also saves every source page to the Wayback Machine.

![Python](https://img.shields.io/badge/python-3.x-3776AB?logo=python&logoColor=white)
![Runs on Toolforge](https://img.shields.io/badge/runs%20on-Toolforge-990000?logo=wikimedia-commons&logoColor=white)
![Uploads to Commons](https://img.shields.io/badge/uploads%20to-Wikimedia%20Commons-006699?logo=wikimedia-commons&logoColor=white)
![Gemini](https://img.shields.io/badge/translation-Gemini-8E75B2?logo=googlegemini&logoColor=white)
![Schedule](https://img.shields.io/badge/schedule-%40hourly-success)

</div>

---

## ✨ What it does

PID publishes each photo as one composite JPEG: the photograph on top and a printed Bengali caption underneath.

```
   pressinform.gov.bd                                  commons.wikimedia.org
┌──────────────────────────┐                        ┌──────────────────────────┐
│                          │      crop at the       │                          │
│      press photograph    │  ───  separator   ───▶ │      press photograph    │
│                          │                        │                          │
├──────────────────────────┤                        └──────────────────────────┘
│ প্রধান উপদেষ্টা আজ ...      │  ───  OCR → Gemini ──▶  {{bn|…}} {{en|The Chief Adviser today …}}
└──────────────────────────┘                        "Chief Adviser … , 2026-12-15.jpg"
```

The bot turns that into a clean photo with structured, bilingual metadata. It needs no human in the loop and never uploads the same picture twice.

## 🔄 The pipeline

```mermaid
flowchart TD
    A([⏰ Toolforge cron · hourly]) --> B[Scrape PID daily-photos archive]
    B -->|URL already in ledger| X1[skip]
    B --> C{In local upload log?}
    C -->|yes| L[Record URL in ledger, skip]
    C -->|no| W[[Submit to Wayback Machine]]
    W --> D[Download image<br/><sub>Wayback fallback on 404</sub>]
    D --> E{MD5 already in ledger?}
    E -->|yes| L
    E -->|no| F[Find separator · crop photo / caption]
    F --> G[OCR caption via Google Drive]
    G --> H[Clean OCR · translate bn → en]
    H --> I[Generate Commons filename]
    I --> J{SHA-1 already on Commons?}
    J -->|yes| L
    J -->|no| K[⬆️ Upload with wikitext]
    K --> M[(Batch-append PIDDateData ledger)]
    M --> N[(Write daily run log)]
```

Up to **5 images are processed in parallel**. AI calls run concurrently, while uploads and ledger edits are serialised behind one lock so they never conflict.

## 🚀 Quick start

```bash
git clone https://github.com/Tausheef-Hassan/PID-Bangladesh-UploadBot
cd PID-Bangladesh-UploadBot
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Next, put the [credential files](#-credentials) next to `main.py` and run:

```bash
python main.py
```

One run means one pass: scrape, process, upload, log, exit. The bot has no internal loop because scheduling is Toolforge's job.

## 🔑 Credentials

Credentials are read from `$TOOL_DATA_DIR` on Toolforge and from the directory of `main.py` locally. All of them are git-ignored.

| File | Required | What it is |
|---|:---:|---|
| `user-config.py` | ✅ | Pywikibot site config for the bot account |
| `user-password.py` | ✅ | Pywikibot bot password |
| `gemini.key` | ✅ | One line: `GEMINI_API_KEY=…` (Gemini AI Studio, free tier) |
| `JSON.json` | ✅ | Google Cloud service-account key, used for Vertex AI and Cloud Translate. Can be replaced by the env var `GOOGLE_APPLICATION_CREDENTIALS_JSON`, which holds the same JSON |
| `drive_token.json` | ✅ | OAuth2 *authorized-user* token (with refresh token) for the Drive API, scope `drive.file`. Drive does the OCR. The bot refreshes this file itself when it expires |
| `ia.key` | — | Internet Archive S3 keys, as `IA_ACCESS_KEY=…` and `IA_SECRET_KEY=…` lines ([get them here](https://archive.org/account/s3.php)). Without them, archiving falls back to unauthenticated Save Page Now |

> **Note:** the token generator that `drive_token.json`'s error message mentions (`generate_token.py`) is not in this repo. Create the token once with any OAuth installed-app flow, using the `drive.file` scope.

## 🧠 How the clever bits work

<details>
<summary><b>🛡️ Five layers of duplicate protection</b></summary>

<br>

Re-uploading is the worst failure mode for a Commons bot, so the bot checks for duplicates at every stage. The cheap checks run before any paid AI call.

| # | When | Check | On match |
|---|---|---|---|
| 1 | Scraping | Source URL in the **PIDDateData ledger** (current and previous year) | Never queued |
| 2 | Before download | Source URL in the **local upload log** (`upload_log.jsonl`) | URL written to the ledger, no OCR/AI |
| 3 | After download | **MD5** of the raw bytes in the ledger | URL written to the ledger, no OCR/AI |
| 4 | Before upload | **SHA-1** of the final file in the local log, then on Commons (`allimages?sha1=`) | Skipped, existing filename recorded |
| 5 | Ledger write | URL already on this month's ledger page | Not appended again |

The bot fails safe. If the ledger can't be read, the run **aborts** instead of treating every photo as new. If the Commons SHA-1 lookup fails, the upload is skipped.

</details>

<details>
<summary><b>💸 Free first, paid only when needed: the translation chain</b></summary>

<br>

Translation and filename generation both go through the same four slots. Each slot retries transient errors (429, 5xx, timeouts) up to 5 times with exponential backoff, then hands over to the next slot.

1. **AI Studio** · `gemini-3.1-flash-lite` (free)
2. **Vertex AI** · `gemini-3.1-flash-lite` (paid)
3. **AI Studio** · `gemini-3.5-flash` (free)
4. **Vertex AI** · `gemini-3.5-flash` (paid)

**Google Cloud Translate** is not a fallback for failed Gemini calls. It is a cleanup pass that only runs when Gemini's answer still contains Bengali script.

PID's signature at the end of the caption ("-পিআইডি", "-PID" and misread forms) is removed first, with the rule in `caption_fix/rule.py`. Before translation, OCR text goes through `translation_replacements.tsv`. Each line is a find/replace pair separated by `|||`, and lines starting with `#` are comments. On Toolforge the tool's replacements webservice edits the copy in `$TOOL_DATA_DIR`, and that copy takes precedence over the one next to `main.py`. The longest name wins and only whole words count.

People who are not in that list are then looked up on Wikidata (`src/name_resolver.py`): if a 2–5 word phrase is the Bangla label or alias of a person, and the English label sounds like it, the English label goes into the text. This reads the Toolforge copy of Wikidata; if that is down, translation goes on without it.

Generated filenames are checked in three ways:
- they must be ≤ 240 bytes, or the model is asked again;
- a date in the filename that is more than 7 days off the scraped date is replaced with the scraped date;
- the original extension is kept.

</details>

<details>
<summary><b>✂️ Finding the line between photo and caption</b></summary>

<br>

`find_white_separator()` in `src/image_processor.py` does not look for a white band. It looks for **where the flat page colour below the photo stops being flat**.

**Pass 1: edge columns.** Eight columns are sampled: `x = 1…4` and `x = w-5…w-2`. Each one walks up from `h - 6` and keeps going while each pixel stays within 2% of the running mean. It stops early if it reaches the 40% height floor. Using only the outer edges avoids the caption text, which never reaches the margins.

**Pass 2: agreement.** For every left/right pair whose run heights differ by ≤ 4 px, the lower boundary row is scanned across. The row counts if ≥ 98% of its pixels are within 2% of the row's own mean. The cut is the highest agreed row. If no pair agrees, the highest single-column boundary is used.

**Pass 3: fallback.** If the cut lands in the 38–42% height band, the columns ran all the way up to the floor without finding an edge. In that case the bot scans down from 75% height for a run of rows that are ≥ 98% page background (`#ffffff` or `#faf9fb`). The required run length scales with image height:

```python
required = round((4 / math.log(3100 / 670)) * math.log(height / 670) + 5)   # 5 px @ 670 → 9 px @ 3100
```

The fallback also trims white side margins from the image.

**Offset.** A log-scaled offset (2 px at 670 px tall, about 5 px at 3100 px) is subtracted from the cut so the photo's bottom edge survives. The caption crop starts twice that offset lower, so the separator strip never reaches the OCR.

If no separator is found at all, the bot uploads the full image and OCRs its bottom 40%.

> **Known limitation:** the highest candidate row wins, so one edge column that leaks up into the photo pulls the whole cut up with it. Failures are therefore always cuts that are too high, never too low. The maintainers measured this at about 0.3% of images.

</details>

<details>
<summary><b>🏛️ Wayback archiving that never blocks the run</b></summary>

<br>

Each image URL and detail-page URL is submitted to Save Page Now on a background worker. The submission is **fire-and-forget**, because waiting for a capture can cost 90 s per URL and would keep the hourly job alive.

Submitted URLs are stored in `wayback_pending.json`. The next run checks them first, with one cheap availability lookup each, inside a 600-second wall-clock budget. Anything left over stays queued for the following run.

</details>

## 📚 What lands on Commons

Every upload gets this page:

```wikitext
=={{int:filedesc}}==
{{Information
 |description = {{bn|1=<OCR'd Bengali caption>}}{{en|1=<translation>{{Auto-translated PID English description}}}}
 |date = {{Date-PID|2026-12-15 10:30:00}}
 |source = {{Source-PID | url=<original image URL> | 2=<photo page URL>}}
 |author = {{Institution:Press Information Department}}
}}
=={{int:license-header}}==
{{PD-BDGov-PID}}
[[Category: Uploaded with pypan]]
```

The bot also maintains these pages in its user space:

| Page | Purpose |
|---|---|
| `User:PID-Bangladesh-UploadBot/PIDDateData/YYYY-MM.json` | **Upload ledger**: url, date, MD5, id and filename for every photo. One page per month keeps each page under the 2 MiB page limit. The legacy `YYYY.json` pages are still read but no longer written. |
| `User:PID-Bangladesh-UploadBot/Log/YYYY-MM-DD.json` | **Run log**: per-image status for every run that had work. One page per day. |

At the start of every run, it also creates any missing category pages for the current day, month and year (for example `Category:PID-BD images from December 2026`).

## ☁️ Deploying on Toolforge

The bot runs on [Wikimedia Toolforge](https://wikitech.wikimedia.org/wiki/Help:Toolforge) as an hourly job built with the Build Service:

```bash
ssh login.toolforge.org
become pid-bangladesh-uploadbot

toolforge build start https://github.com/Tausheef-Hassan/PID-Bangladesh-UploadBot
toolforge jobs load toolforge/job.yaml     # registers "pid-bot": run-bot, @hourly, 2Gi
toolforge jobs restart pid-bot             # trigger a run now
toolforge jobs list                        # check status
```

- Put the credential files in the tool's home directory (`$TOOL_DATA_DIR`). The job mounts it with `mount: all`.
- Instead of `JSON.json`, you can store the service-account key with the Envvars service: `toolforge envvars create GOOGLE_APPLICATION_CREDENTIALS_JSON < JSON.json`.
- The bot forces IPv4 at import time to avoid IPv6 trouble on Toolforge's Kubernetes cluster.

> ⚠️ **Never run `toolforge webservice buildservice start` on this image.** The webservice runs the first Procfile entry, which is the bot. Kubernetes would keep restarting it, producing an extra run every few minutes on top of the hourly job.

## 🧪 Tests

Both test files are plain `assert` scripts, with no pytest.

```bash
python test_pipeline.py              # 16 offline checks: ledger, logs, dedup, Wayback budget
python test_processor_cv.py --demo   # offline: separator detection on a synthetic image
```

`test_processor_cv.py` **without** `--demo` hits the live PID archive. It runs the real separator detection on actual photos, writes annotated debug crops and a detection-rate report to `test_output/`, and accepts `--pages N`, `--page-start P` and `--out DIR`.

## 🗂️ Project layout

```
├── main.py                  # orchestrator: wires the stages together, 5 worker threads
├── config.py                # constants, model names, prompts, retrying HTTP session, IPv4 patch
├── credentials.py           # loads the credential files above
├── src/
│   ├── scraper.py           # PID archive scraper + ledger reader
│   ├── image_processor.py   # download, separator detection, crop, Drive OCR
│   ├── translator.py        # replacements, Gemini/Translate chain, filename generation
│   ├── uploader.py          # pywikibot login, SHA-1 check, upload, ledger writes, categories
│   ├── upload_log.py        # local append-only SHA-1 registry
│   ├── commons_log.py       # daily JSON run log on Commons
│   └── wayback.py           # Save Page Now, pending queue, 404 snapshot recovery
├── toolforge/job.yaml       # hourly job definition
├── Procfile                 # run-bot: python main.py
├── test_pipeline.py
└── test_processor_cv.py
```

Files the bot creates while running (all git-ignored):

| File | Location | Purpose |
|---|---|---|
| `upload_log.jsonl` + `upload_log_YYYY.jsonl` | creds dir | Append-only record of every upload attempt, keyed by SHA-1 |
| `wayback_pending.json` | creds dir | Archive submissions awaiting confirmation |
| `wayback.log` | `$TOOL_DATA_DIR`, else the current directory | Every Wayback success and failure, with timestamps |

## ⚙️ Tuning

Most settings live in `config.py`:

- **Models:** `PRIMARY_MODEL`, `FALLBACK_MODEL`, `VERTEX_LOCATION`
- **Prompts:** `TRANSLATION_PROMPT`, `TITLE_PROMPT`
- **Retries:** `MAX_RETRIES`, `HTTP_RETRIES`, `API_RETRIES`

Stopping rules live in `src/scraper.py`. The scraper stops after 3 consecutive pages that are fully uploaded already, or when it reaches a fixed December 2024 image that marks the start of the backfill.
