# United Bot

A fully offline, local Retrieval-Augmented Generation (RAG) assistant for **United Group of Institutions (UCER / UGI, Prayagraj)**. It answers questions strictly from a curated college knowledge base stored in ChromaDB, powered locally by Ollama with no external LLM APIs.

## 🎥 Live Demo

**Watch United Bot in action:** [Google Drive Demo](https://drive.google.com/file/d/1A-6locxCVTv5spfZeaedNgaC9smzeT1J/view?usp=sharing)


## Architecture

![United Bot — Local RAG Architecture](docs/architecture.jpg)

## How the RAG Pipeline Works

United Bot is built as a **document-grounded Q&A system, not a general-purpose chatbot**. Instead of replying from the language model's pre-trained knowledge, every response is pulled directly from college records stored locally.

### 1. Offline Ingestion Pipeline (`college_docs/` -> `college_db/`)

All source documents live in `college_docs/`:
- `college_docs/pages/` — 204 extracted HTML pages from `united.ac.in`
- `college_docs/pdfs/` — 82 extracted PDF documents (syllabi, notices, brochures, reports)
- `college_docs/custom/` — manually curated `.txt` files (`college_achievements.txt`, `placements.txt`)

Running `backend/ingest.py` recursively loads all `.txt` (UTF-8) and `.pdf` files from `college_docs/`, splits them using `RecursiveCharacterTextSplitter` (`chunk_size=800`, `chunk_overlap=100`), generates vector embeddings locally via Ollama's **`nomic-embed-text`** model, and writes them into a persistent ChromaDB store at `college_db/` in batches of 32.

### 2. Local Models via Ollama

Both models run locally through the Ollama server (`http://localhost:11434`):

| Model | Role | Pull Command |
| :--- | :--- | :--- |
| `nomic-embed-text` | Converts document chunks and user queries into vector embeddings for ChromaDB similarity search | `ollama pull nomic-embed-text` |
| `llama3.2:3b` | Rewrites noisy queries and generates the final answer from retrieved context | `ollama pull llama3.2:3b` |

### 3. Grounded Retrieval (Why It Is Not Open-Ended Chatting)

When a user submits a question through `frontend/index.html`, `backend/server.py` (`POST /api/chat`) runs a three-step RAG flow:

1. **Query expansion**: Uses `llama3.2:3b` with the last 2 messages of in-memory conversation history only to fix typos and expand partial names into a cleaner search query (for example, `"shyam bhdur"` -> `"Shyam Bahadur"`).
2. **Vector retrieval**: Embeds the refined query with `nomic-embed-text` and retrieves the top `k=12` matching chunks from `college_db/`.
3. **Constrained generation**: Passes only those 12 chunks to `llama3.2:3b` under a strict system prompt that enforces fuzzy name matching, GATE result lookups, and answering **only from the provided context**. If the information is not present in the retrieved records, the model states that it is unavailable rather than inventing an answer.

### 4. Fully Offline Operation

After installing Python packages, pulling the two Ollama models, and building `college_db/`, the application runs completely offline:
- Embeddings, vector storage, similarity search, and LLM inference all stay on `localhost`.
- No cloud API keys, telemetry-dependent LLM endpoints, or internet connection are required at runtime. (The only optional online step is re-crawling `united.ac.in` with `crawler/crawler_playwright.py` to refresh `college_docs/`, and the UI references Google Fonts with standard system font fallbacks.)

## Project Structure

```text
.
├── backend/
│   ├── server.py               # Flask API server (port 5000)
│   └── ingest.py               # Ingestion pipeline (college_docs/ -> college_db/)
├── crawler/
│   └── crawler_playwright.py   # Playwright web & PDF crawler
├── frontend/
│   └── index.html              # Web chat interface
├── college_docs/               # Source knowledge base (expected at ./college_docs)
│   ├── custom/                 # Manually added records
│   │   ├── college_achievements.txt
│   │   └── placements.txt
│   ├── pages/                  # 204 extracted web pages
│   ├── pdfs/                   # 82 extracted PDF texts
│   ├── _state/                 # Crawler resume state (gitignored)
│   └── manifest.json           # Crawl index
├── college_db/                 # Generated ChromaDB vector store (~54 MB, gitignored)
├── docs/
│   ├── architecture.jpg        # Architecture diagram
│   └── notes.txt               # Original run notes
├── .gitignore
├── requirements.txt
└── README.md
```

Run all Python commands from the **repository root**, since the scripts resolve `./college_docs` and `./college_db` relative to the current working directory.

## Setup

### Prerequisites
- Python 3.10+
- [Ollama](https://ollama.com/) installed locally

### 1. Pull Required Ollama Models

```bash
ollama pull nomic-embed-text
ollama pull llama3.2:3b
```

Verify both models are available locally:

```bash
ollama list
```

### 2. Install Python Dependencies

```bash
python -m venv .venv
# Windows (PowerShell)
.venv\Scripts\Activate.ps1
# Windows (CMD)
.venv\Scripts\activate.bat
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

Install Chromium only if you plan to re-run the web crawler:

```bash
playwright install chromium
```

## Running Locally

### 1. Start Ollama

**Windows (CMD):**
```bat
set OLLAMA_ORIGINS=*
ollama serve
```

**Windows (PowerShell):**
```powershell
$env:OLLAMA_ORIGINS="*"
ollama serve
```

**macOS / Linux:**
```bash
OLLAMA_ORIGINS=* ollama serve
```

### 2. Build the Vector Database

`college_db/` is excluded from Git because it is a generated binary store (~54 MB). Build it locally from `college_docs/`:

```bash
python backend/ingest.py
```

Re-run this whenever you add, edit, or re-crawl documents in `college_docs/`.

### 3. Start the Backend Server

```bash
python backend/server.py
```

The Flask API listens on `http://localhost:5000`.

### 4. Open the UI

Open `frontend/index.html` in a browser and submit queries against your local knowledge base.

## Adding or Refreshing Data

- **Custom documents**: Place `.txt` (UTF-8) or `.pdf` files anywhere under `college_docs/` (such as `college_docs/custom/`) and run `python backend/ingest.py`.
- **Re-crawling `united.ac.in`**:
  ```bash
  python crawler/crawler_playwright.py
  ```
  Supported flags:

  | Flag | Default | Purpose |
  | :--- | :--- | :--- |
  | `--start-url <URL>` | 18 UCER/UGI seed URLs | Add a seed URL (repeatable) |
  | `--max-pages <N>` | `300` | Max HTML pages to visit |
  | `--delay <SEC>` | `1.0` | Delay between requests |
  | `--no-headless` | headless | Display browser window |
  | `--no-pdf` | PDFs enabled | Skip linked PDF extraction |
  | `--resume` | off | Resume from `college_docs/_state/` |

  After crawling completes, run `python backend/ingest.py` to rebuild `college_db/`.

## API Reference

### `POST /api/chat`

**Request**
```json
{
  "query": "Who got the highest placement package?"
}
```

**Response (`200 OK`)**
```json
{
  "response": "..."
}
```

**Empty Query (`400 Bad Request`)**
```json
{
  "error": "Query cannot be empty"
}
```

## Technical Notes

- Defaults in code: Ollama URL `http://localhost:11434`, embedding model `nomic-embed-text`, LLM `llama3.2:3b`, chunk size `800` / overlap `100`, ingest batch size `32`, retrieval `k=12`, Flask port `5000` (`debug=True`, `CORS(app)`).
- Conversation state (`chat_history`) is stored in memory as a single list and resets on server restart; it is used solely for short-context query expansion rather than open-ended chat memory.
- If you do not want to publish extracted website text from `united.ac.in`, uncomment the `college_docs/` lines in `.gitignore` before committing.

## Uploading to GitHub

```bash
git init
git add .
git status
git commit -m "Initial commit: United Bot local RAG assistant"
git branch -M main
git remote add origin https://github.com/<your-username>/<your-repo-name>.git
git push -u origin main
```
