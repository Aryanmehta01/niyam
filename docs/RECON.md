# RBI corpus acquisition recon (fetched 2–3 Dec 2026, about 69 requests, 1 req/s)

Plain HTTP GETs plus a simple ASP.NET form POST are enough to enumerate and download everything; no browser, cookies or API key needed. The one trap is that the default Master Directions listing omits the 19 FEMA directions.


Paths used below:

- Fixtures (sample HTML/XML): `backend/tests/fixtures/rbi/`
- Helper scripts and parsed listing JSONs: `docs/recon-scripts/`

## 0. Request details that worked (verified)

- **Host:** `https://www.rbi.org.in/Scripts/...`. `website.rbi.org.in` 302-redirects to the `www.rbi.org.in` home page, so do not use it. The apex `rbi.org.in` also serves (the RSS came from there).
- **Headers used:** `User-Agent: Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36`, `Accept: text/html,...`, `Accept-Language: en-US,en;q=0.9`.
- **Cookies:** none needed. Every request, including postbacks, was stateless.
- **gzip:** `Accept-Encoding: gzip` works and cuts transfer by about 3.5–5x (81 KB to 23 KB, 112 KB to 22 KB).
- **Postback recipe** (year / month filters): GET the listing page, copy every `<input type=hidden>` (`__VIEWSTATE`, `__VIEWSTATEGENERATOR`, `__EVENTVALIDATION`, `__EVENTTARGET=""`, `__EVENTARGUMENT=""`), set `hdnYear=YYYY` (and `hdnMonth=0..12` where present, 0 = whole year), add `UsrFontCntr$btn=` (the hidden submit button, `id="btn"`), then POST urlencoded to the same URL with a `Referer`. The viewstate from one GET was reused for a dozen POSTs. Working code: `docs/recon-scripts/postyear.py` and `docs/recon-scripts/f.sh`.
- **JSON endpoints:** none for documents. The only AJAX calls are `/Home.aspx/GetKeywords` (search autosuggest), `GetLastUpdateDate_new` and `SaveFeedback`.

## 1. Master Directions (verified)

**Listing**
- `BS_ViewMasterDirections.aspx` and `BS_ViewMasDirections.aspx` return the same single page (760 KB, no pagination) with 367 directions.
- Markup is `table.tablebg`: a `td.tableheader` row for the category, a `td.tableheader` row for the date (`Nov 28, 2025`), then item rows with `a.link2[href="BS_ViewMasDirections.aspx?id=N"]`, a PDF link `a[id^=APDF_]` and the size in `span[id^=SPDF_]`.
- Listing metadata: title (often with "(Updated as on …)"), issue date, category, numeric id, PDF URL, PDF size. The reference number and department are not on the listing; they are on the detail page and in the Circular Index (section 2).

**The FEMA gap**
- The default list has no Foreign Exchange directions. They appear only under the department filter: `BS_ViewMasterDirections.aspx?did=432` (Capital Account, 9), `did=433` (Current Account, 4), `did=434` (Others, 6).
- These pages use a different table: columns Name / Dated / Updated as on, with no PDF link.
- None of the 19 ids overlap the default list, so current Master Directions total 367 + 19 = 386.
- Other `did` values (32 in all, e.g. 403 Commercial Banks, 411 NBFCs) are on the listing page; I did not fetch them, and they presumably subset the default list.

**Year postback**
- `hdnYear` 2015–2026 returns directions by issue year: 2016: 13, 2017: 2, 2018: 1, 2019: 3, 2020: 1, 2021: 4, 2022: 1, 2023: 3, 2024: 3, 2025: 249, 2026: 98 (378 in total, 365 of them in the default list).
- The 13 extras are older or superseded versions (e.g. 2016 FEMA and priority-sector directions). Two April 2026 directions (13442, 13443) are in the default list but not in the year view.
- Recommendation: default list plus the three FEMA `did` pages; skip the year views.

**Shape of the set**
- 349 of 367 are dated Nov 2025 or later (the entity-wise consolidation).
- Counts by category: Commercial Banks 46, NBFCs 44, Small Finance Banks 40, Urban Co-op Banks 36, Local Area Banks 33, Rural Co-op Banks 29, Payments Banks 27, Regional Rural Banks 26, AIFIs 23, Financial Market 19, Payment Systems 12, and smaller ones.
- The same topic repeats per entity type: "Know Your Customer Directions, 2025" exists for 11 entity types with near-identical text. This matters for retrieval dedup and metadata filtering.

**Detail page** `BS_ViewMasDirections.aspx?id=N` (fetched 13141, 13399, 11322, 10395)
- Full text is in the HTML. Main-content selector: `#annual tr.tablecontent2 > td > table.td` (simpler: `tr.tablecontent2`).
- The HTML is malformed: a `<table class="tablebg">` sits directly inside another `<table>`. Use lxml or html5lib rather than a strict parser.
- Header rows above the body: `td.tableheader` with the PDF link and size, then `td.tableheader > b` with the title.
- The `<title>` tag is generic ("Master Directions …"), so take the title from that header.
- Body structure:
  - No `h1`–`h6` in the body; the only `h1` is the site-level `h1.page_title`.
  - First `<p>` holds the reference numbers, e.g. `RBI/DOR/2025-26/169<br>DOR.AML.REC.No.88/14.01.002/2025-26`; then `<p align="right">` with the date.
  - A `Previous Versions` link goes to `NotificationPreVersion.aspx?id=N`, which lists `…&Histid=K` snapshots labelled "Updated as on <date>".
  - Headings are `<p class="head">`, optionally `align="center"` for chapters, usually containing `<a id="5"></a>` anchor targets. The table of contents is a nested `table.tablebg` of `a.links[href="#5"]`. The ToC anchors are the most reliable way to build a heading hierarchy.
  - `span.head` is inline bold (defined terms, paragraph numbers). Do not treat it as a heading.
  - Paragraphs are flat `<p>` elements with literal numbering in the text ("5.", "(1)", "(i)", "(a)"); there is no nesting. `ul`/`ol`/`blockquote` appear occasionally.
  - Tables are nested `table.tablebg` with header cells marked by `class="head"` (13399 has 31).
  - Footnotes: in-text `<sup data-toggle="tooltip" title="…full footnote text…"><a href="#F1">1</a></sup>`; at the end, after an `<hr>`, `<p class="footnote"><a id="F1"></a><sup>1</sup> …`. They record amendment provenance with links to the amending notification.
  - Formulas are JPG images with no alt text (`https://www.rbi.org.in/scripts/images/397MD27042026_C1.jpg`; 8 in 13399). Their content is lost in HTML.
  - Annexes and appendices are often not in the HTML but linked as separate PDFs: `https://rbidocs.rbi.org.in/rdocs/content/pdfs/169MD12102026_ANN1.pdf`.
- Old-style directions (11322, from 2018) have a covering letter ("Dear Sir/Madam") before the `<hr>` and the actual direction; the same selector works.
- `NotificationUser.aspx?Id=13141&Mode=0` returns byte-identical body text to the Master Direction page. Direction ids and notification ids share one id space; dedupe on id.

## 2. Notifications, Circular Index, Master Circulars (verified)

**Notifications** (`NotificationUser.aspx`)
- Default view is the current month only (23 items).
- Year and month enumeration works via postback (`hdnYear`, `hdnMonth`; the tree covers 1991–2026).
- Same listing markup as Master Directions: date header rows, `a.link2[href="NotificationUser.aspx?Id=N&Mode=0"]`, PDF link and size.

| Year | Listed | Also a Master Direction id | "Amendment" in title |
|---|---|---|---|
| 2026 (to Nov 30) | 517 | 100 | 331 |
| 2025 | 397 | 249 | 75 |
| 2024 | 86 | 3 | 19 |
| 2023 | 81 | 3 | 8 |
| 2019 | 217 | 3 | 10 |

- A meaningful share is low-value for QA (auctions, UNSC/UAPA sanctions lists): 13 of 86 in 2024, 79 of 217 in 2019.
- Year listings appear to exclude withdrawn circulars: none of the 2019/2023/2025/2026 ids, and only 1 of 86 in 2024, appear in the 3,137-id withdrawn list, and the known-withdrawn id 11667 (Aug 2019) is absent from the 2019 listing. That is strong evidence, not an explicit statement by the site.

**Notification detail** (`NotificationUser.aspx?Id=N&Mode=0`)
- Full HTML text. Selector: `#pnlDetails #doublescroll tr.tablecontent2` (`tr.tablecontent2` also works).
- Same internal markup as Master Directions.
- Withdrawn documents are marked: a red `<span style='color:red;font-weight:bold;'>Withdrawn with effect from …</span>` above the body, and the body table has `background: url(.../WithdrawnCancelImage.jpg)`. Check for `WithdrawnCancelImage` on every detail page and store a status flag.

**Circular Index** (`BS_CircularIndexDisplay.aspx`)
- Same year/month postback. This is the best metadata source: a table with Circular Number (RBI/… plus department reference), Date of Issue (`dd.mm.yyyy`), Department, Subject, Meant For; links are `BS_CircularIndexDisplay.aspx?Id=N`, same ids.
- Counts: 2026: 416, 2025: 202.
- It is not a superset of the notification listing. In 2026, 405 ids are shared, 112 are notification-only and 11 index-only; in 2025, 135 shared, 262 notification-only, 67 index-only. Take the union and left-join the index metadata.

**Master Circulars** (`BS_ViewMasterCirculardetails.aspx`)
- Default view shows only the current financial year: 1 item (13716, Oct 2026).
- `hdnYear` postback covers 1999–2027, and the year is the financial-year end (Apr–Mar): FY2027: 1, FY2026: 17, FY2025: 14, FY2024: 17, FY2015: 92.
- Detail `BS_ViewMasCirculardetails.aspx?id=N` has full HTML with the same `tr.tablecontent2` selector.
- Master Circulars are now a nearly dead category, replaced by Master Directions.
- 12815 (Basel III, Apr 2025) shows no withdrawn banner. Whether the Nov 2025 directions legally superseded the Apr 2025 circulars is not verified from the site.

**Other useful lists** (verified to exist)
- `BS_ViewListofstandalonecirculars.aspx`: one page, 990 rows (Circular Number, Title, Date), of which 303 are linked (293 unique notification ids). It is RBI's own list of Department of Regulation circulars that stand alongside the Master Directions, spanning 1980–2026 — a good "still in force" whitelist.
- `NotificationUserWithdrawnCircular.aspx`: 3.6 MB, about 10,800 rows, 3,137 unique linked ids; use as a blacklist.
- `Fs_AmendmentDirections.aspx`: about 350 Department of Regulation amendment directions with PDFs.

## 3. FAQs (verified)

- `FAQDisplay.aspx` (one page, 134 KB) lists all 82 FAQ documents. Rows are `a.link2[href="FAQDisplay.aspx?Id=N"]` containing `<b>date</b> title`, grouped under `td.tableheader` function names, with an optional PDF at `rbidocs.rbi.org.in/rdocs/faqs/PDFs/…`.
- A `FAQDisplay.aspx?dId=…` category filter exists but is not needed. `FAQView.aspx?Id=N` serves the same content.
- Detail selector: `#annual #example-min table.td`. Header rows give `Date : Nov 16, 2026` and the title.
- Each question is `<p class="head">1. What is …?</p>`; the answer is every following sibling (`<p>`, nested `table.tablebg`, lists) up to the next `p.head`.
- A centred `p.head` such as "(Updated as on …)" or a section title is not a question. Filter on a leading number or trailing "?".
- A few entries in the FAQ list are PDF-only clarifications.

## 4. Bot protection and policy

**Verified**
- Front end is Azure Front Door plus an F5 WAF (cookies `TS…`, `f5_cspm`, `ASLBSA`).
- No captcha, no JS challenge, no 403/429 in about 69 requests at 1 req/s.
- Default `curl/x.y` and `Python-urllib/3.12` user agents also returned 200.
- `robots.txt` is not retrievable: it returns HTTP 418 with an F5 "Unauthorised Access … Support ID" page on `www.rbi.org.in`, `rbi.org.in` and `rbidocs.rbi.org.in`. No robots rules can be quoted. Treat 418 as the WAF block signal and back off if it appears on content URLs.

**Copyright policy**, quoted from `/Scripts/Disclaimer.aspx`:
> "The material featured on this website may be reproduced accurately and without modification, subject to appropriate acknowledgement of the RBI as the source. However, the permission to reproduce this material does not extend to any material which is identified as being copyright of a third party."

**Right of access**, same page:
> "RBI … reserves all right to deny or restrict access to this Web Site to any particular person, or to block access from a particular Internet address to this Web Site, at any time, without ascribing any reasons whatsoever."

The page also carries an accuracy disclaimer ("In case of doubt … check the print versions"). The RSS feed carries "Copyright Reserve Bank of India. All Rights Reserved." For the demo: attribute RBI, link to the source URL, and do not alter the text.

**Not known:** the rate-limit threshold. Stay at 1 req/s or slower.

## 5. PDFs

- Linked consistently for Master Directions, notifications and Master Circulars, both on listings and on the detail page (`td.tableheader a[id^=APDF_]`): `https://rbidocs.rbi.org.in/rdocs/notification/PDFs/<name>.PDF`.
- Names are not derivable (`169MD.PDF`, `397MD7DCC…D70.PDF`, `NT257…010.PDF`); always scrape the link. Plain curl returns 200.
- Some old links use `http://`; upgrade them to https.
- pypdf 6 on three PDFs: all text-based (Adobe PDF Library), no OCR needed, about 1 s per 100 pages.

| Doc | HTML body | PDF |
|---|---|---|
| 13141 KYC (Commercial Banks) | 146k chars; annexes absent (linked PDFs) | 103 pp, 213k chars, includes annexes; 17 bookmarks |
| 13399 Credit Risk, Standardised Approach | 145k chars; 31 real tables; formulas as JPG; appendices absent | 85 pp, 169k chars; 78 bookmarks; tables flattened to one cell per line |
| 13699 KYC amendment | 3.1k chars | 2 pp, 3.1k chars; equivalent |

- PDF extraction quality: readable prose in correct order. Noise: dot-leader ToC lines, page numbers, running headers repeated on every page, garbled Hindi letterhead (U+FFFD), hard line wraps mid-sentence, tables collapsed into row-less lines, headings indistinguishable from body text.
- Recommendation: HTML is the primary source (headings via `p.head` plus anchors, real tables, footnotes with provenance links, no page furniture). Use PDFs for annexes not in the HTML (`rdocs/content/pdfs/*_ANN*.pdf`, `*_AP*.pdf`), for the FEMA listing, which has no PDF column (take the link from the detail page), and for formula-heavy sections.

## 6. Recommended scope (about 1,150–1,250 documents)

| Set | How enumerated | Docs |
|---|---|---|
| Current Master Directions | default list (367) + `did=432/433/434` (19) | 386 |
| Notifications 2025 + 2026 not already directions | year postbacks: 914 − 349 | ~565 (about 400 are amendment directions) |
| Notifications 2023 + 2024 | year postbacks: 167 − 6 | ~160 |
| Master Circulars FY2026 + FY2027 | year postbacks | 18 (tag as legacy) |
| FAQs | `FAQDisplay.aspx` | 82 |
| **Total** | | **~1,210** |

- Optional: add about 290 linked standalone circulars to reach about 1,500 with older, still-operative material. Optionally drop auction and UNSC/UAPA notices (about 5–15% of notifications).
- If budget is tight, the amendment directions are the first to cut: their effect is already consolidated into the "Updated as on" direction text and footnotes. They are useful only for "what changed and when" questions.
- Store per document: id, doc_type, entity category, department, reference number, issue date, "updated as on" date, withdrawn flag, source URL, PDF URL.
- **Sizes**
  - Measured: detail pages are 81 KB–525 KB raw (about 65 KB is site chrome). Listed PDF sizes total 213 MB for the 367 directions (average 580 KB) and 373 MB for all 2025–26 notification PDFs.
  - Estimated: about 150–250 MB raw HTML for 1,210 pages (40–60 MB gzipped on the wire); about 30–50 MB of clean text overall, with directions at roughly 100–150k chars each.
- **Crawl time at 1 req/s** (estimates): about 25 listing requests plus about 1,210 detail pages is roughly 21 minutes. Add about 7 minutes for 386 direction PDFs. Annex PDFs are an unknown count; I would guess a few hundred, so 5–10 more minutes.

## 7. Alternative bulk sources (verified by fetching)

- **`https://rbi.org.in/notifications_rss.xml`**: works (text/xml, 119 KB) but holds only the latest 10 items. Each has `title`, `link` (`NotificationUser.aspx?Id=N&Mode=0`), `pubDate`, and a `description` containing the full body HTML (the same `table.td` fragment). Good for incremental updates, not for backfill. Sibling feeds are listed at `/Scripts/rss.aspx`.
- **`https://www.rbi.org.in/sitemap.xml`**: exists, but only 497 URLs and no `lastmod`; a partial sample (63 Master Circular URLs, 26 notifications, 75 press releases). Not usable for enumeration. `/Scripts/sitemap.aspx` is a human section map.
- **DBIE** (`https://data.rbi.org.in/DBIE/`): loads, but it is the statistical database; I did not look for regulatory text there.
- **data.gov.in**: the search page loads as a JS app; I could not confirm any dataset of RBI circulars from a static fetch and did not pursue it. Not recommended.
- The listing pages themselves are the bulk index: about 12 requests enumerate the whole recommended scope.

## 8. Saved samples

Fixtures, all under `backend/tests/fixtures/rbi/` (none gzipped; about 3.4 MB in total):

- `listing_master_directions_default.html`
- `listing_master_directions_fema_did432.html`
- `listing_notifications_2026_postback.html`
- `listing_circular_index_2026_postback.html`
- `listing_faqs.html`
- `master_direction_13141_kyc_commercial_banks.html` (chapters, footnotes, tooltips)
- `master_direction_13399_credit_risk_SA_tables_images.html` (31 tables, formula images)
- `master_direction_11322_old_style_2018.html` (covering letter)
- `notification_13699_kyc_amendment_2026.html`
- `notification_11667_withdrawn_banner.html`
- `master_circular_13716.html`
- `faq_61_banker_to_government.html`
- `notifications_rss.xml`

Under `docs/recon-scripts/`:

- `md_list.json` (367 parsed directions), `md_union.json`, `md_list_2015.json` … `md_list_2026.json`, `n_2019.json`, `n_2023.json` … `n_2026.json`, `n_default.json`, `mc_*.json` — parsed listings.
- `f.sh` fetcher (its `D=` variable is hard-coded to the scratch root; change it before reuse), `postyear.py` postback builder, `md_parse.py` and `nparse.py` listing parsers, `md_list.py`, `links.py`, `detail.py`, `pdfx.py`.

The did-page parse files `md_did43x.json` are incomplete because those pages use a different layout; re-parse from the HTML (`listing_master_directions_fema_did432.html` is in the fixtures; `did=433` and `did=434` are only in the scratch `raw/` or can be refetched).

Left in the scratch root only (not copied): `raw/` with all fetched pages including `withdrawn.html` (3.6 MB), `standalone.html` and `disclaimer.html`; `samples/169MD_kyc_commercial_banks.pdf` and `samples/169MD_kyc_commercial_banks.pypdf.txt`; `requests.log`.

## Guesses and unknowns

- Rate-limit thresholds and whether the WAF tolerates a 20–30 minute sustained crawl: untested beyond about 69 requests.
- Whether the other `did=` pages contain anything outside the default list: not fetched. Cheap to check (about 29 requests) by fetching all 32 and taking the union.
- Legal status of the FY2026 Master Circulars relative to the Nov 2025 directions: no banner seen on the one checked.
- "Year listings exclude withdrawn circulars": inferred from set comparisons, as above.
- Number of annex PDFs and total text size: estimates.
- Site content is dated up to 30 Nov 2026; ids currently top out near 13772.

## Recommended crawl algorithm

```
S = "https://www.rbi.org.in/Scripts/"; sleep 1.0 + jitter between requests; gzip on; browser UA
on status 418 or body containing "Unauthorised Access": stop, back off for minutes, resume from cache
cache every response on disk keyed by URL (+ POST year); never refetch

# 1. enumerate (about 15 requests)
md  = parse_grouped(GET S+"BS_ViewMasterDirections.aspx")              # category/date header rows, id, title, pdf
for did in (432, 433, 434):
    md += parse_fema(GET S+f"BS_ViewMasterDirections.aspx?did={did}")  # Name | Dated | Updated as on
page = GET S+"NotificationUser.aspx"; hidden = hidden_inputs(page)
for y in (2026, 2025, 2024, 2023):
    notif[y] = parse_dated(POST same URL, hidden + {hdnYear: y, hdnMonth: 0, "UsrFontCntr$btn": ""})
page = GET S+"BS_CircularIndexDisplay.aspx"
for y in same years:
    index[y] = parse_index(POST …)        # circular number, dd.mm.yyyy, department, subject, meant for
page = GET S+"BS_ViewMasterCirculardetails.aspx"
for fy in (2027, 2026):
    mc += parse_grouped(POST … {hdnYear: fy})
faqs       = parse_faq_list(GET S+"FAQDisplay.aspx")
withdrawn  = ids(GET S+"NotificationUserWithdrawnCircular.aspx")       # blacklist
standalone = ids(GET S+"BS_ViewListofstandalonecirculars.aspx")        # optional whitelist / extension

# 2. dedupe on numeric id (directions and notifications share one id space)
docs = md ∪ (notif − md.ids) ∪ mc ∪ faqs; left-join index metadata by id
optionally drop titles matching /Auction|UNSC|UAPA|Terrorist/

# 3. fetch details (about 1,200 requests)
url = { md:    "BS_ViewMasDirections.aspx?id={id}",
        notif: "NotificationUser.aspx?Id={id}&Mode=0",
        mc:    "BS_ViewMasCirculardetails.aspx?id={id}",
        faq:   "FAQDisplay.aspx?Id={id}" }
for d in docs:
    html = GET url[d.type]; save raw
    soup = BeautifulSoup(html, "lxml")
    body = soup.select_one("tr.tablecontent2") or soup.select_one("#annual #example-min table.td")   # second is FAQ
    d.title     = text of second td.tableheader (bold)
    d.pdf       = a[id^=APDF_].href
    d.withdrawn = "WithdrawnCancelImage" in html
    d.ref, d.date = first <p> (split on <br>), first p[align=right]
    d.annex_pdfs  = body a[href*="rdocs/content/pdfs"]
    d.footnotes   = p.footnote; replace in-text sup[title] with a marker
    sections: walk body children; p.head (not span.head) starts a section, level from ToC anchor order or regex
              (Chapter | A. | 5.); tables to markdown; FAQs: numbered p.head is a question, siblings until next p.head are the answer

# 4. PDFs (optional, about 400+ requests)
fetch d.annex_pdfs for all, and d.pdf where the body has <img> formulas or is under ~500 chars; extract with pypdf,
strip page numbers, running headers and dot-leader ToC lines

# 5. incremental
poll https://rbi.org.in/notifications_rss.xml (latest 10, full body HTML inside <description>)
```
