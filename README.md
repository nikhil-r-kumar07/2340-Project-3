# Medicare Helper

A chatbot that helps older adults with low health literacy understand Medicare in plain language.
CS 2340 Project 3.

**Sprint 1 so far:**
- **Story 1:** reach the chatbot through a web app.
- **Story 2:** ask natural-language Medicare questions and get relevant answers.
- **Story 3:** answers are grounded in official Medicare.gov documents.
- **Story 4:** each answer lists the documents and pages it came from, with links to them.
- **Custom User Story 1:** bigger text (Normal / Large / Extra large) and a high-contrast mode, saved for each visitor.
- **Custom User Story 2:** a "Read aloud" button under each answer that reads it out loud.
- **Story 9:** developers can test answer accuracy against a set of known Medicare questions.
- **Story 10:** administrators can monitor response times and failures, with slow answers (over `SLOW_RESPONSE_MS`, default 5000 ms) flagged on the dashboard.
- **Story 11:** administrators can clear and reload the indexed knowledge base.
- **Usage logs:** administrators can see how many questions were asked, when, and how fast they were answered.


## Tech stack
- **Django 5:** web server, pages and sessions, with SQLite.
- **Plain HTML/CSS/JavaScript:** no build step.
- **LLM:** OpenAI's open-weights `gpt-oss-120b`, hosted free on [Groq](https://console.groq.com).
  - It's called through the standard OpenAI-compatible chat API using `requests` (`chat/llm.py`).
- **RAG:** ChromaDB vector store + configurable hosted Hugging Face or local FastEmbed embeddings, `semchunk` for token-aware semantic chunking, and `pypdf` for reading PDFs.

## Setup
```bash
python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
pip install --no-deps "chromadb==1.5.*"
cp .env.example .env              # then put your own Groq API key in .env
python manage.py migrate
python manage.py createsuperuser     # creates a staff developer account
python manage.py ingest
python manage.py runserver
```
Open http://127.0.0.1:8000.

Each teammate should create their own free Groq key, since rate limits are per key.
Developers can sign in at http://127.0.0.1:8000/developer/login/ with their
staff account; this is separate from Django Admin. After signing in, the chat
header shows **Manage Sources** and **Developer logout**. Anonymous
visitors and non-staff accounts receive a 403 response at `/sources/`.
Administrators can sign in separately at `/administrator/login/` with a
superuser account, then use the administrator dashboard to clear indexed
passages or reload the configured sources. Clearing the index does not delete
the original documents or `data/sources.json`.


### Why `--no-deps` for ChromaDB?
A plain `pip install chromadb` installs server-only packages like kubernetes, which is about 520 MB. This is more than PythonAnywhere's free disk quota.
We only use Chroma's embedded `PersistentClient`, so `requirements.txt` lists just what that needs. This comes to about 350 MB total.

## The dataset
- Sign in with a Django staff account, open the chatbot, and select **Manage Sources** to add, update, ingest, or remove sources through the web UI.
- The developer workspace separates adding from ingestion, shows indexed/pending counts, filters the source library by status, and keeps editing and cleaning controls collapsed until needed.
- `data/sources.json` lists each document's file, title, and official URL. The PDFs are in `data/docs/`.
- Add/remove/update sources with `python manage.py sources add`, `python manage.py sources remove`, and `python manage.py sources update`. These commands keep `data/sources.json` in sync; local files are copied into `data/docs/`.
- Local `.pdf` and UTF-8 `.txt` files are supported. Add a public `--url` source to fetch its text (or PDF) during ingestion. HTML pages are reduced to visible text.
- Adding or updating a source changes the catalog first. Select **Ingest / Re-ingest** to download URL content when needed, split it into passages, and refresh its ChromaDB embeddings.
- Run `python manage.py ingest` to refresh every source, or `python manage.py ingest --source FILE` to ingest one. URL sources are fetched again each time; existing URL-based sources are downloaded when their local file is missing.
- `python manage.py ingest --reset` rebuilds the store from scratch.
- Current documents (all from medicare.gov/publications): Medicare & You, Your Medicare Benefits, Medicare Costs, Understanding Medicare Advantage Plans, Your Guide to Medicare Prescription Drug Coverage, Choosing a Medigap Policy.

### Source management examples
```bash
# Make a local copy of a project PDF, then add and index it
cp data/docs/10116-your-medicare-benefits.pdf /tmp/local-medicare.pdf
python manage.py sources add --local /tmp/local-medicare.pdf --title "Local Medicare benefits"
python manage.py ingest --source local-medicare.pdf

# Fetch a public page, extract its visible text, and index it
python manage.py sources add --url https://www.medicare.gov/basics/get-started-with-medicare --title "Getting started with Medicare"
python manage.py ingest --source get-started-with-medicare.txt

# Update source metadata, or replace its local file and re-index
python manage.py sources update local-medicare.pdf --title "Updated Medicare benefits"
python manage.py ingest --source local-medicare.pdf
cp data/docs/10116-your-medicare-benefits.pdf /tmp/replacement-medicare.pdf
python manage.py sources update local-medicare.pdf --from-file /tmp/replacement-medicare.pdf --title "Replacement Medicare benefits"
python manage.py ingest --source replacement-medicare.pdf

# List or remove a source (removal also deletes its ChromaDB passages)
python manage.py sources list
python manage.py sources remove replacement-medicare.pdf
python manage.py sources remove get-started-with-medicare.txt
```


## Switching models
Edit `.env` only. No code changes are needed.

| Option | `LLM_BASE_URL` | `LLM_MODEL` | `LLM_REASONING_EFFORT` |
|---|---|---|---|
| Groq GPT-OSS 120B (default) | `https://api.groq.com/openai/v1` | `openai/gpt-oss-120b` | `low` |
| Groq Llama 3.3 70B (fallback) | `https://api.groq.com/openai/v1` | `llama-3.3-70b-versatile` | *(blank)* |
| Local Ollama | `http://localhost:11434/v1` | `gpt-oss:20b` or `llama3.2` | `low` for gpt-oss |

## Running tests
```bash
python manage.py test chat
```
The tests use a fake model, so they need no internet connection or API key. They also use fake search so they need no `manage.py ingest`.

To check answer accuracy against known questions (needs ingested documents and an LLM key):
```bash
python manage.py evaluate
```

## Deployment
Production deployment is configured for
`https://medicarehelper.pythonanywhere.com`. Follow
[`DEPLOYMENT.md`](DEPLOYMENT.md), starting from `.env.production.example`.
Before reloading the production web app, run:

```bash
python manage.py deployment_check
```

This checks Django security settings, RAG dependencies, persistent storage,
collected static files, the source manifest and index, the database, the LLM key,
and the developer account.


## How a question flows
1. `chat/static/chat/chat.js` sends the question to `POST /api/ask/`.
2. `chat/views.py` (`ask`) checks the question.
3. `chat/rag.py` (`search_conversation`) finds the closest Medicare passages in ChromaDB.
   - Follow-ups are also searched together with the previous question.
   - Passages with a cosine distance over 0.45 are ignored.
4. `chat/prompts.py` (`build_system_prompt`) puts the numbered passages in the system prompt, telling the model to answer only from them and cite them like [1].
5. `chat/llm.py` (`chat_completion`) sends system prompt + last 10 messages + the question to the LLM.
6. The view keeps only the sources the answer cites, saves the conversation, and returns `{answer, sources}`.
   - Citation numbers such as `[1]` are clickable links to the exact source page, and the full source list remains below the answer.

### RAG chunking
- Before chunking, each source applies its saved cleaning profile: Unicode normalization, repeated header/footer/page-number removal, contents/index and dot-leader filtering, HTML boilerplate removal, duplicate-chunk removal, and a configurable minimum chunk length.
- HTML ingestion keeps `<main>` when present; otherwise it excludes scripts, styles, navigation, headers, footers, forms, and asides.
- Developers can change these options per source on **Manage Sources**. Legacy manifest entries use all recommended defaults automatically.
- SemChunk splits each page on semantic boundaries using the embedding model's own tokenizer.
- Chunks are capped at 384 BGE tokens with a 64-token overlap, safely below the model's 512-token limit.
- On the current eight-source corpus, preprocessing produces 699 chunks: 260 tokens on average, 344 tokens at the 95th percentile, and 370 tokens at maximum. No evaluated chunk exceeded the configured limit.

## How source management flows
1. Django authentication identifies the current user; only users with `is_staff=True` can access `/sources/`.
2. The source page validates local PDF/TXT uploads and public HTTP(S) URLs.
3. `chat/views.py` delegates add, update, and remove operations to the `sources` management command.
4. `data/sources.json` remains the catalog, while local or downloaded content is stored in `data/docs/`.
5. Ingest/re-ingest delegates to the `ingest` command, which chunks and embeds the selected content into ChromaDB.
6. Removal deletes the manifest entry, stored file, and indexed passages.

## Display settings (Custom User Story 1)
- The bar above the chat has **Text size** (Normal / Large / Extra large) and **High contrast** buttons.
- Clicking one changes the page right away (`chat.js` swaps a class on `<html>`) and saves it with `POST /api/display/`.
- The choice is kept in the session, like the chat history, so it stays after a reload or "New chat".
- `base.html` adds the saved classes on the server, so the page never flashes the default look first.
- In `style.css` the modes only override variables: `--text-scale` grows everything sized in `rem`, and `.high-contrast` swaps the colors to black, white and yellow.

## Read aloud (Custom User Story 2)
- Every answer from Medicare Helper has a **Read aloud** button. While it reads, the button turns into **Stop reading**.
- It uses the browser's built-in voice (the Web Speech API), so there is no extra package, API key or cost.
- Citation numbers like [1] are skipped, and the voice reads a little slower than normal (`READING_RATE` in `chat.js`).
- Answers are read one sentence at a time because Chrome stops long speech after about 15 seconds.
- If a browser can't speak, the button stays hidden.

## Accuracy testing (Story 9)
- `data/eval_questions.json` holds 10 Medicare questions with known answers, including 2 the bot should decline (off-topic or something that isn't in the documents).
- `python manage.py evaluate` asks each one through the same steps as the chat (search, intent, prompt, LLM) and checks if the right document was found, the answer has the key facts. It also checks if it avoids forbidden words and its citations point to real passages.
- It prints PASS/FAIL for each question with the reason and accuracy stats like retrieval hit rate. It fails if accuracy is below 80%.
- Options: `--only <id>` runs one question, `--json results.json` saves the full report.
- To add a question, add an entry to `eval_questions.json`. A unit test checks the file is valid.

## Usage logs (administrators)
- Every question the chatbot handles saves one `QueryLog` row (`chat/models.py`) with its time, result (answered, search error or model error), question type, total / search / model response time in milliseconds, how many passages were found and cited, and the titles of the documents the answer cited.
- **The question and answer text are never stored**, since people may type personal health details. Visitors are counted with a keyed hash of their session, not their session ID.
- Questions rejected as empty or too long are not logged. If saving a log fails, the chat still answers normally.
- The **Usage logs** section of the administrator dashboard (`/administrator/`) shows totals, unique visitors, average and 95th-percentile response time, error rate, queries per day, counts by result and question type, the most cited documents (including catalog documents no answer has cited), and a paginated list of recent queries. Choose Last 24 hours, Last 7 days (default), Last 30 days or All time.
- Logs are also visible, read-only, in Django Admin.
- Run `python manage.py prune_logs --days 90` to delete entries older than 90 days.

## Project layout
| File | What it does | Story |
|---|---|---|
| `config/settings.py` | Django settings, read from `.env` | 1 |
| `config/urls.py`, `chat/urls.py` | URL routes | 1 |
| `templates/base.html` | Page shell: header, footer, disclaimer | 1 |
| `chat/templates/chat/index.html` | Chat page | 1 |
| `chat/static/chat/style.css` | Styles: large text, high legibility, mobile-friendly, text-size and high-contrast modes, Read aloud button | 1, CS1, CS2 |
| `chat/static/chat/chat.js` | Sends questions and shows answers without reloading; display settings buttons; Read aloud | 1, CS1, CS2 |
| `chat/views.py` | Chat APIs and staff-only source management | 2, CS1 |
| `chat/forms.py` | Validation for local files, public URLs, and source updates | 3 |
| `chat/templates/chat/manage_sources.html` | Staff source-management page | 3 |
| `chat/llm.py` | The only code that talks to the LLM | 2 |
| `chat/prompts.py` | System prompt: plain language, Medicare-only, safe | 2 |
| `chat/tests.py`, `chat/test_sources_ui.py`, `chat/test_ingestion.py`, `chat/test_evaluation.py` | Automated chat, authorization, source, ingestion, and accuracy-grading tests | 2-4, 9, CS1, CS2 |
| `chat/rag.py` | Embeddings, ChromaDB, chunking, search | 3 |
| `chat/management/commands/ingest.py` | `manage.py ingest`: loads `data/` into ChromaDB | 3 |
| `data/sources.json`, `data/docs/` | The curated Medicare.gov dataset | 3 |
| `chat/evaluation.py` | Runs known questions through the pipeline and grades the answers | 9 |
| `chat/management/commands/evaluate.py` | `manage.py evaluate`: accuracy report against known questions | 9 |
| `data/eval_questions.json` | Known Medicare questions and their expected answers | 9 |
| `chat/models.py`, `chat/admin.py` | `QueryLog` usage-log model and its read-only Django Admin page | Usage logs |
| `chat/usage.py` | Saves usage logs and computes the dashboard statistics | Usage logs |
| `chat/templates/chat/administrator_dashboard.html` | Administrator dashboard: knowledge base actions and usage logs | 11, Usage logs |
| `chat/management/commands/prune_logs.py` | `manage.py prune_logs`: deletes old usage logs | Usage logs |
| `chat/test_usage_logs.py` | Usage logging, statistics, access and pruning tests | Usage logs |
