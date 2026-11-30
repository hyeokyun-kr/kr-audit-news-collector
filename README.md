# KR Audit Monitor

[한국어](README.ko.md)

KR Audit Monitor collects Korean news articles and press releases about competition-law issues during the National Assembly's annual audit of government agencies (국정감사, *gukgam*). Each run searches Naver News with a fixed keyword list, reads new press releases from the Korea Fair Trade Commission (KFTC) and the National Assembly Library, removes duplicates, sorts every item into one of five classes, and writes a workbook for that round. Everything is kept in a local SQLite database. Google Sheets and Google Drive are optional.

It was used during the 2026 audit (October 7–23, 2026) by a law firm's competition group. It was built so that several computers could share one Google Sheet without collecting the same period twice. By October 13, 2026 that sheet held 6,163 articles.

- **78 search terms in six groups**: the KFTC and National Policy Committee hearings, corporate witnesses across committees, competition-law terms combined with "audit", lawmakers' offices, industry disputes and complaints, and general KFTC news.
- **Two press-release sources**: KFTC press, reference and explanatory releases, and the National Assembly Library's collection of lawmakers' and parties' releases.
- **One row per article**: the same article found by several search terms, or under `www.` and `m.` addresses, becomes one row that lists every term that found it.
- **Rounds**: each run picks up where the last one ended, on whichever computer ran it. A lock stops two computers from collecting at the same time.

## Sources and APIs

| Source | What is read | How |
| --- | --- | --- |
| Naver News Search API | Title, one- or two-sentence snippet, original and Naver links, publication time. Not the article body | Official API, newest first. At most 1,000 results per search term. Either the NAVER API HUB endpoint (used in 2026) or the Naver Developers endpoint |
| KFTC website (www.ftc.go.kr) | Press and reference releases, explanatory releases (replies to press reports): title, department, date, body text | List and detail pages. KOGL Type 1 (attribution) |
| National Assembly Library, legislative portal (lnp.nanet.go.kr), "National Assembly and lawmakers' press releases" | Releases from lawmakers, parties and Assembly bodies: title, author, date, body text | List and detail pages. Only what the Library collects, sometimes a day late |
| Google Sheets API (optional) | Appends articles, press releases and run records | Service account |
| Google Drive API (optional) | Uploads each round's folder | OAuth, `drive.file` scope (sees only files this app created) |

Not used, as of October 2026: Google Custom Search (closed to new customers, ends 2027-01-01), Google News (robots.txt disallows automated access), Bing News Search API (retired August 2025), the National Assembly website assembly.go.kr (robots.txt disallows it). Press-release attachments (PDF, HWP) are not downloaded; the Library's robots.txt disallows them.

## How it works

```mermaid
flowchart LR
  L[lock] --> P[period<br/>end of last round → now]
  P --> N[Naver News<br/>78 terms, newest first]
  N --> M[merge by URL<br/>outlet · window · class]
  P --> R[press releases<br/>KFTC · Assembly Library]
  M --> O[round folder<br/>articles.xlsx · press.xlsx · raw.json]
  R --> O
  O --> D[(SQLite<br/>monitor.sqlite)]
  D --> X[articles_all / press_all<br/>XLSX · CSV]
  D -. optional .-> S[Google Sheet]
  O -. optional .-> G[Google Drive]
```

1. **Lock.** The run writes "running", its computer name, the time and a random token to a status row, waits two seconds and reads the row back. If another computer wrote in the meantime, the later writer keeps the lock and the other run stops. A "running" row older than 30 minutes is ignored, so a crashed run does not block the next one. With Google Sheets the status row is in the first sheet's `실행 상태` tab; without it, it is a file (`data/lock.json`). If Sheets is configured but the first sheet cannot be reached, the run falls back to the lock file and this computer's records, so it can then overlap with a run on another computer.
2. **Period.** From the end of the last round (the later of this computer's records and the sheet's run log) to now. `--since` and `--until` set it by hand.
3. **Articles.** For each search term, results come newest first, 100 per request, until an article older than the period appears. The API stops at result 1,000; a term that reaches it is marked in the `검색어별` sheet so it can be narrowed. Requests are at least 0.2 seconds apart; on HTTP 429 or 5xx a request is tried up to four times with a growing wait.
4. **Clean-up.** URLs are compared after removing `www.`/`m.`, the trailing slash and the fragment. Outlet names come from 427 domains in `outlets.yaml` (longest suffix wins). Each article gets a report window (by default: previous day 17:00–09:00, 09:00–12:00, 12:00–17:00), a class (below), and the number of articles in the round with the same title, itself included (left blank when it is 1). Titles containing obituary, photo, horoscope or personnel-notice markers go to a separate `제외` sheet instead of being dropped.
5. **Press releases.** Both sites' robots.txt are checked first; a site that disallows the pages is skipped. Lists are read from three days before the period, because releases are often posted late. Each site gets at most one request per second. Releases already stored are not fetched again. For lawmakers' releases, the lawmaker, party and committee are taken from the title and the first 1,000 characters; for all releases, up to three agencies that supplied data ("…로부터 제출받은") are taken from the body.
6. **Outputs.** The round folder, the database, and the cumulative files are written before anything is sent to Google, so a Google failure never loses a round. The next run, or `audit-monitor sheets sync`, uploads what is missing.

### Classes

Assigned from words in the title and snippet (press releases: title and body). The lists are in `keywords.yaml`.

| Class | Rule |
| --- | --- |
| A 국감×공정위 | Mentions the audit and the KFTC or competition law |
| B 국감×쟁점어 | Mentions the audit and an issue term (cartel, subcontracting, fees, platform, …) |
| C 국감×기업 | Mentions the audit and a company (CEO, chairman, group, …): corporate risks such as hacking or recalls with no competition-law term |
| D 공정거래 일반 | Competition-law terms without the audit, for background |
| E 기타 | Everything else, such as political disputes |

## Quick start

Python 3.10 or later (tested on 3.11). A Naver News Search API key is required.

```bash
git clone https://github.com/hyeokyun-kr/kr-audit-news-collector
cd kr-audit-news-collector
python3 -m venv .venv && .venv/bin/pip install -e .

export AUDIT_MONITOR_HOME=~/audit-2026           # work folder for settings and results
.venv/bin/audit-monitor init                     # creates .env, keywords.yaml, outlets.yaml, google.example.yaml
# put NAVER_CLIENT_ID and NAVER_CLIENT_SECRET in ~/audit-2026/.env
.venv/bin/audit-monitor check                    # one test search, robots.txt of both sites
.venv/bin/audit-monitor collect --since "2026-10-05 00:00"   # first round
.venv/bin/audit-monitor collect                  # later rounds: from the end of the last one to now
```

Other commands:

```bash
audit-monitor collect --until "2026-10-12 12:00"   # stop at a round boundary
audit-monitor collect --no-press                   # articles only
audit-monitor collect --no-sheets --no-drive       # local files only for this run
audit-monitor press --since 2026-10-05             # press releases only
audit-monitor related "company name issue" --n 10  # background search on one company or industry, not limited to the audit
audit-monitor export                               # rewrite out/articles_all.* and out/press_all.*
audit-monitor sheets sync                          # upload to Google Sheets what is missing there
audit-monitor drive sync                           # upload round folders missing from Drive
audit-monitor unlock                               # clear a lock left by a stopped run
```

Tests: `.venv/bin/pip install -e ".[test]" && .venv/bin/python -m pytest`.

## Outputs

| File | Contents |
| --- | --- |
| `out/<YYMMDD_HHMM>/articles.xlsx` | The round's articles. Sheets: `기사` (articles, class A→E, newest first), `보고 창별` (counts per report window), `검색어별` (counts per search term, 1,000-result flag), `제외` (excluded titles), `수집 정보` (period, API calls, totals) |
| `out/<YYMMDD_HHMM>/press.xlsx` | Press releases first seen in this round (only when there are any) |
| `out/<YYMMDD_HHMM>/raw.json` | The same round as JSON, including press-release text |
| `out/articles_all.xlsx`, `.csv` | Every article collected so far, excluded titles left out |
| `out/press_all.xlsx`, `.csv` | Every press release collected so far |
| `data/monitor.sqlite` | Tables `articles` (key: normalised URL; first-seen time kept), `press` (key: URL), `runs`, `meta` (end of the last round) |
| `data/related/*.json` | Results of `audit-monitor related` |

Column names in the workbooks and the sheet, and the messages the tool prints, are in Korean.

## Configuration

Settings live in the work folder (`--home`, else `AUDIT_MONITOR_HOME`, else the current folder).

| Setting | Where | Meaning |
| --- | --- | --- |
| `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET` | `.env` or environment | Naver API key (required) |
| `NAVER_API` | `.env` | `hub` (NAVER API HUB, default) or `developers` (Naver Developers) |
| `COMPUTER_NAME` | `.env` | Name shown in the run log and the lock (default: host name) |
| `AUDIT_MONITOR_GOOGLE` | `.env` | Path to the Google settings file (default: `google.yaml` in the work folder) |
| `AUDIT_MONITOR_LOCK` | `.env` | Lock file when Google Sheets is not used (default: `data/lock.json`) |
| search terms, excluded titles, class word lists, report windows | `keywords.yaml` | A copy in the work folder overrides the built-in list |
| domain → outlet name | `outlets.yaml` | Same |

Environment variables override `.env`.

### Google Sheets and Drive (optional)

```bash
.venv/bin/pip install -e ".[google]"
cp ~/audit-2026/google.example.yaml ~/audit-2026/google.yaml   # then fill it in
```

- **Sheets.** Create a service account in Google Cloud, enable the Sheets API, save its key as `service_account.json` in the work folder, and share the spreadsheet with the service account's e-mail address as an editor. Put the spreadsheet ID in `google.yaml`. Missing tabs (`기사`, `보도자료`, `회차`, `실행 상태`) are created on the first run. Rows are only appended, never changed. Columns are found by their header names, so people can add or reorder columns and fill in the two review columns (`관련 쟁점 연번` for their own issue number, `검토 메모` for notes); keep the header `원문 URL`, which is used to skip duplicates. Values are written as raw text, so titles are never turned into numbers or formulas. A second spreadsheet can receive the same rows from a given time onward (`since`), for example for a second hearing day.
- **Drive.** Create an OAuth client of type *Desktop app*, save it as `oauth_client.json`, enable the Drive API, and run `audit-monitor drive login` once. Each round folder is uploaded to `<folder>/rounds/<round>/`; changed files are replaced in place, so links stay the same. Google expires logins of OAuth apps in testing status after seven days; run `drive login` again when asked.
- **Several computers.** With Sheets, every computer uses the first spreadsheet for the lock and for the end of the last round, and keeps its own local database. Further spreadsheets are opened only when uploading; if one fails, the others are still filled and the run ends with exit code 3. Without Sheets, point `AUDIT_MONITOR_LOCK` at a shared folder to stop overlapping runs; each computer then still resumes from its own records.

Key files, `.env` and `google.yaml` are listed in `.gitignore`. Do not commit or share them.

## Verification

| What | Check | Checked by | Result |
| --- | --- | --- | --- |
| Offline tests (2026-11-30) | 68 tests with made-up articles, press-release pages, a fake Google Sheet and a fake Drive. No network | Author, script | 68 passed, in the repository folder and in a fresh copy installed with `pip install -e ".[google,test]"` |
| Same results as the 2026 collector (2026-11-30) | All 30 rounds that the original collector saved between 2026-10-08 and 10-23 were turned back into search responses and run through the original code and this code in the same order | Author, separate script | Round workbooks: every cell the same, except two notes in the `수집 정보` sheet of each round: the press-release file name (now `press.xlsx`) and the reworded explanation of `같은 제목`. `raw.json` the same in all 30 rounds. Cumulative workbook and stored records the same, in the same order. Rows written to a fake Google Sheet (articles, press releases, runs), for the main sheet and for a sheet with `since`, the same. Classes of all stored articles and press releases, and the lawmaker, party, committee and data-source fields, the same |
| Press-release sites (2026-11-30) | List pages for 2026-11-23 to 12-01 and one detail page per site, read by the original code and this code | Author, script | robots.txt allows both. Both programs read the same 13 KFTC and 209 Assembly Library items and the same body text. 9 requests |
| Naver API | Not called during these checks | — | The 2026 runs used the NAVER API HUB endpoint. The Naver Developers endpoint (`NAVER_API=developers`) takes the same parameters and returns the same fields, but has not been tested |
| Google Sheets and Drive | Not called during these checks | — | The original wrote to Google Sheets and uploaded to Drive throughout the 2026 audit. This version is that code without the tabs for issue notes, drop-down lists and related articles, and has been tested here only against fakes |

## Limitations

- Naver News search has no date filter and returns at most 1,000 results per term. Busy terms can miss older articles in a long period; the `검색어별` sheet marks them.
- Articles about the same event from different outlets are not grouped. `같은 제목` counts only identical titles (ignoring bracketed tags, spaces and punctuation).
- Outlets missing from `outlets.yaml` are shown by domain.
- Article bodies are not collected. Classes are based on the title and snippet only, and simple word matching gives false positives.
- Lawmakers' releases are only those the National Assembly Library collects. Releases posted only on a lawmaker's own site are caught only when an article quotes them.
- Party, committee and data-source fields are found by text patterns and can be blank or wrong.
- Hearing remarks (broadcast transcripts) are not collected.
- The keyword list and committee names are those of 2026. Committees are renamed from time to time.
- Reading press releases depends on the current page layout of both sites. If a detail page fails, the release is stored with an empty body and is not fetched again.
- The lock file has not been tested on network drives. Do not put the SQLite database on a network drive.

Not included: the steps that turned collected articles into issue summaries and circulation copies during the audit. They depended on internal templates and on material that is not public.

## License

MIT for the code. News articles belong to their publishers; KFTC releases are published under KOGL Type 1 (attribution). This repository contains no collected articles or releases.
