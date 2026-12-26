
import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

DEFAULT_START_URLS = [
    "https://www.united.ac.in/ucer/index.php",
    "https://www.united.ac.in/ucer/",

    # Faculty / departments
    "https://www.united.ac.in/ucer/Faculty-Details-CS.php",
    "https://www.united.ac.in/ucer/Faculty-Details-EE.php",
    "https://www.united.ac.in/ucer/Faculty-Details-EC.php",
    "https://www.united.ac.in/ucer/Faculty-Details-ME.php",
    "https://www.united.ac.in/ucer/Faculty-Details-CE.php",
    "https://www.united.ac.in/ucer/Faculty-Details-Applied.php",
    "https://www.united.ac.in/ucer/Faculty-Details-MBA.php",

    # Admissions / fees / hostel / labs (common slugs — invalid ones are
    # simply skipped, they don't block the crawl)
    "https://www.united.ac.in/ucer/admission.php",
    "https://www.united.ac.in/ucer/fee-structure.php",
    "https://www.united.ac.in/ucer/hostel.php",
    "https://www.united.ac.in/ucer/facilities.php",
    "https://www.united.ac.in/ucer/labs.php",
    "https://www.united.ac.in/ucer/about-us.php",
    "https://www.united.ac.in/ucer/contact-us.php",

    # Placements / ranks / news (top-level, outside /ucer/)
    "https://www.united.ac.in/our-placements",
    "https://www.united.ac.in/aktu-merit-list.php",
    "https://www.united.ac.in/news",
]

ALLOWED_DOMAINS = {"united.ac.in", "www.united.ac.in"}
SKIP_EXTENSIONS = (
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico",
    ".zip", ".rar", ".mp4", ".mp3", ".avi", ".mov",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
)
# Links matching these patterns are almost never useful content
SKIP_PATTERNS = (
    "javascript:", "mailto:", "tel:", "whatsapp:", "#",
)

OUTPUT_DIR = Path("./college_docs")
PAGES_DIR = OUTPUT_DIR / "pages"
PDFS_DIR = OUTPUT_DIR / "pdfs"
STATE_DIR = OUTPUT_DIR / "_state"
MANIFEST_PATH = OUTPUT_DIR / "manifest.json"

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def normalize_url(url: str) -> str:
    """Strip fragments, trailing slashes, normalize case of scheme/host."""
    parsed = urlparse(url)
    path = parsed.path.rstrip("/") or "/"
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", parsed.query, ""))


def is_allowed(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.netloc.lower() not in ALLOWED_DOMAINS:
        return False
    low = url.lower()
    if any(p in low for p in SKIP_PATTERNS):
        return False
    if any(low.split("?")[0].endswith(ext) for ext in SKIP_EXTENSIONS):
        return False
    return True


def short_hash(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()[:8]


def sanitize_filename(url: str) -> str:
    path_segment = urlparse(url).path.strip("/").replace("/", "_")
    path_segment = re.sub(r"\.(php|html?|aspx?)$", "", path_segment, flags=re.I)
    name = re.sub(r"[^a-z0-9]+", "_", (path_segment or "ucer_home").lower()).strip("_")
    name = name[:70] if name else "page"
    # append a short hash to avoid collisions between similarly named pages
    return f"{name}_{short_hash(url)}"


def clean_text(html_content: str) -> str:
    """Extract readable text from HTML, preserving headings, lists, and
    table rows as coherent lines rather than scattered fragments."""
    soup = BeautifulSoup(html_content, "lxml")

    for element in soup(["nav", "header", "footer", "script", "style", "iframe",
                          "noscript", "form", "svg", "button"]):
        element.decompose()

    # Drop obvious cookie/consent/menu boilerplate blocks by common class/id names
    for element in soup.select('[class*="cookie" i], [id*="cookie" i], '
                                '[class*="menu" i][class*="mobile" i]'):
        element.decompose()

    main_content = soup.find("main") or soup.find("body") or soup
    lines = []

    for element in main_content.find_all(
        ["h1", "h2", "h3", "h4", "h5", "p", "li", "table", "a"]
    ):
        if element.name == "table":
            for row in element.find_all("tr"):
                cells = [c.get_text(separator=" ", strip=True) for c in row.find_all(["td", "th"])]
                cells = [c for c in cells if c]
                if cells:
                    lines.append(" | ".join(cells))
            continue

        if element.name == "a":
            # Only keep links that look like downloadable documents (fee
            # structures, syllabi, notices are frequently PDFs linked inline)
            href = element.get("href", "")
            text = element.get_text(strip=True)
            if href.lower().endswith(".pdf") and text:
                lines.append(f"[PDF LINK] {text} -> {href}")
            continue

        text = element.get_text(separator=" ", strip=True)
        if not text:
            continue

        if element.name in ("h1", "h2", "h3", "h4", "h5"):
            level = int(element.name[1])
            lines.append(f"\n{'#' * level} {text}\n")
        elif element.name == "li":
            lines.append(f"- {text}")
        else:
            lines.append(text)

    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return cleaned


def extract_pdf_text(pdf_bytes: bytes) -> str:
    import pdfplumber
    import io

    text_parts = []
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            for i, page in enumerate(pdf.pages):
                t = page.extract_text() or ""
                if t.strip():
                    text_parts.append(f"--- Page {i + 1} ---\n{t.strip()}")
    except Exception as e:
        return f"[Could not parse PDF: {e}]"
    return "\n\n".join(text_parts)


# --------------------------------------------------------------------------
# State (for --resume)
# --------------------------------------------------------------------------

def load_state():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    visited_path = STATE_DIR / "visited.json"
    queue_path = STATE_DIR / "queue.json"
    visited = set(json.loads(visited_path.read_text())) if visited_path.exists() else set()
    queue = json.loads(queue_path.read_text()) if queue_path.exists() else list(DEFAULT_START_URLS)
    return visited, queue


def save_state(visited, queue):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    (STATE_DIR / "visited.json").write_text(json.dumps(sorted(visited), indent=2))
    (STATE_DIR / "queue.json").write_text(json.dumps(queue, indent=2))


def load_manifest():
    if MANIFEST_PATH.exists():
        return json.loads(MANIFEST_PATH.read_text())
    return []


def save_manifest(entries):
    MANIFEST_PATH.write_text(json.dumps(entries, indent=2, ensure_ascii=False))


# --------------------------------------------------------------------------
# Crawl
# --------------------------------------------------------------------------

def crawl(start_urls, max_pages, delay, headless, do_pdfs, resume):
    PAGES_DIR.mkdir(parents=True, exist_ok=True)
    PDFS_DIR.mkdir(parents=True, exist_ok=True)

    if resume:
        visited, queue = load_state()
        print(f"Resuming: {len(visited)} pages already visited, {len(queue)} queued.")
    else:
        visited, queue = set(), list(start_urls)

    manifest = load_manifest() if resume else []
    pdf_seen = {entry["url"] for entry in manifest if entry.get("type") == "pdf"}
    pages_saved = sum(1 for e in manifest if e.get("type") == "page")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(user_agent=HEADERS["User-Agent"])
        page = context.new_page()
        # Block heavy assets we don't need — speeds up crawling a lot
        context.route(
            re.compile(r"\.(png|jpg|jpeg|gif|webp|svg|woff2?|ttf|mp4|mp3)(\?.*)?$", re.I),
            lambda route: route.abort(),
        )

        print(f"Starting crawl — {len(queue)} seed URLs, max {max_pages} pages, "
              f"delay {delay}s, PDFs {'on' if do_pdfs else 'off'}")

        try:
            while queue and len(visited) < max_pages:
                raw_url = queue.pop(0)
                url = normalize_url(raw_url)
                if url in visited:
                    continue
                visited.add(url)

                # --- PDF handling ---
                if url.lower().endswith(".pdf"):
                    if not do_pdfs or url in pdf_seen:
                        continue
                    try:
                        resp = requests.get(url, headers=HEADERS, timeout=25)
                        resp.raise_for_status()
                        text = extract_pdf_text(resp.content)
                        if len(text.strip()) > 40:
                            fname = f"{sanitize_filename(url)}.txt"
                            fpath = PDFS_DIR / fname
                            fpath.write_text(
                                f"Source URL: {url}\n{'=' * 50}\n\n{text}", encoding="utf-8"
                            )
                            manifest.append({
                                "type": "pdf", "url": url, "file": str(fpath),
                                "chars": len(text),
                            })
                            pdf_seen.add(url)
                            print(f"  [PDF] saved {fname} ({url})")
                    except Exception as e:
                        print(f"  [PDF] skipped {url}: {e}")
                    time.sleep(delay)
                    continue

                # --- HTML page handling, with one retry ---
                html, title = None, None
                for attempt in range(2):
                    try:
                        page.goto(url, timeout=25000, wait_until="domcontentloaded")
                        try:
                            page.wait_for_load_state("networkidle", timeout=5000)
                        except PWTimeout:
                            pass
                        html = page.content()
                        title = page.title()
                        break
                    except Exception as e:
                        if attempt == 1:
                            print(f"⚠️  Failed {url}: {e}")
                        else:
                            time.sleep(1.5)

                if html is None:
                    save_state(visited, queue)
                    continue

                cleaned_text = clean_text(html)
                if len(cleaned_text) > 80:
                    fname = f"{sanitize_filename(url)}.txt"
                    fpath = PAGES_DIR / fname
                    fpath.write_text(
                        f"Source URL: {url}\nPage Title: {title}\n{'=' * 50}\n\n{cleaned_text}",
                        encoding="utf-8",
                    )
                    pages_saved += 1
                    manifest.append({
                        "type": "page", "url": url, "title": title,
                        "file": str(fpath), "chars": len(cleaned_text),
                    })
                    print(f"✅ [{pages_saved}] {title!r} -> {fname}")
                else:
                    print(f"·  (thin/empty content, not saved) {url}")

                # --- discover links ---
                try:
                    hrefs = page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
                except Exception:
                    hrefs = []

                for link in hrefs:
                    if not link or not is_allowed(link):
                        continue
                    norm = normalize_url(link)
                    if norm in visited or norm in queue:
                        continue
                    queue.append(norm)

                # periodic checkpoint so --resume actually works
                if len(visited) % 10 == 0:
                    save_state(visited, queue)
                    save_manifest(manifest)

                time.sleep(delay)

        except KeyboardInterrupt:
            print("\n⏸  Interrupted — saving state, run with --resume to continue.")

        finally:
            save_state(visited, queue)
            save_manifest(manifest)
            browser.close()

    print(f"\n🎉 Done. Pages saved: {pages_saved}. PDFs saved: {len(pdf_seen)}. "
          f"Total visited: {len(visited)}.")
    print(f"Output: {OUTPUT_DIR.resolve()}")


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Crawl and extract content from a college website.")
    ap.add_argument("--start-url", action="append", dest="start_urls",
                     help="Add a seed URL (repeatable). Defaults to UCER key pages.")
    ap.add_argument("--max-pages", type=int, default=300, help="Max HTML pages to visit.")
    ap.add_argument("--delay", type=float, default=1.0, help="Seconds to wait between requests.")
    ap.add_argument("--no-headless", action="store_true", help="Show the browser window.")
    ap.add_argument("--no-pdf", action="store_true", help="Don't download/extract linked PDFs.")
    ap.add_argument("--resume", action="store_true", help="Resume from saved crawl state.")
    args = ap.parse_args()

    start_urls = args.start_urls if args.start_urls else DEFAULT_START_URLS

    crawl(
        start_urls=start_urls,
        max_pages=args.max_pages,
        delay=args.delay,
        headless=not args.no_headless,
        do_pdfs=not args.no_pdf,
        resume=args.resume,
    )


if __name__ == "__main__":
    main()
