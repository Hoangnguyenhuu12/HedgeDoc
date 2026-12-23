<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/logo-dark.svg">
    <img src="docs/images/logo.svg" alt="HedgeDoc logo" width="150">
  </picture>
</p>

<h1 align="center">HedgeDoc</h1>

<p align="center">
  Ask questions about your own documents and check every answer against its source.<br>
  Runs on a home computer, for you and the people you invite.
</p>

![A question answered with its source open beside it](docs/images/chat.png)

HedgeDoc reads PDF, Word, Excel and scanned documents, finds the passages that matter for a question, and has a language model answer from them. With a local model, documents and questions stay on your computer. The interface is in Vietnamese; questions can be asked in Vietnamese or English.

| Sharing one document | Settings |
| --- | --- |
| ![The sharing window](docs/images/sharing.png) | ![The settings window](docs/images/settings.png) |

## Features

- **Answers with sources.** One click opens the page or section behind an answer.
- **Sharing per document.** Share with chosen people, with anyone who has the link, or with everyone; view only or edit.
- **Private by default.** Each account has its own documents and its own history, on every device.
- **Encrypted for guests.** What invited people add is encrypted with their password, so the admin cannot open it.
- **Long conversations stay fast.** Older messages are summarised for the model automatically and stay readable for you.
- **Usage at a glance.** A ring shows how much of the daily quota is used and when it resets.
- **Daily backups.** One zip file holds everything and can be restored with a double-click.

## How it works

```mermaid
flowchart LR
    A[PDF, Word, Excel, scan] --> B[Quality gate]
    B --> C[Text extraction and OCR]
    C --> D[Chunking and embeddings]
    D --> E[(One private store per person)]
    Q[Question] --> F[Hybrid search]
    E --> F
    F --> G[Language model]
    G --> H[Answer with sources]
```

Search combines meaning (vectors) and keywords (BM25), then passes the best passages to the model. HedgeDoc is the application layer over three separate engines:

| Repository | Role |
| --- | --- |
| [document-quality-gate](https://github.com/Hoangnguyenhuu12/document-quality-gate) | Measures blur, contrast, resolution and shadows before a scan is read |
| [document-ocr-engine](https://github.com/Hoangnguyenhuu12/document-ocr-engine) | Extracts digital text and recognises scanned pages |
| [document-rag-engine](https://github.com/Hoangnguyenhuu12/document-rag-engine) | Chunking, embeddings, retrieval and answer generation |

## Getting started

You need Windows, Python 3.12, [Ollama](https://ollama.com) and Git. A GPU with 4 GB of memory is enough for a 3B model.

1. Clone the four repositories next to each other:

   ```bash
   git clone https://github.com/Hoangnguyenhuu12/HedgeDoc.git
   git clone https://github.com/Hoangnguyenhuu12/document-quality-gate.git
   git clone https://github.com/Hoangnguyenhuu12/document-ocr-engine.git
   git clone https://github.com/Hoangnguyenhuu12/document-rag-engine.git
   ```

2. Install the dependencies:

   ```bash
   cd HedgeDoc
   python -m venv .venv
   .venv\Scripts\pip install -r requirements.txt -r ../document-quality-gate/requirements.txt -r ../document-ocr-engine/requirements.txt -r ../document-rag-engine/requirements.txt
   copy .env.example .env
   ```

3. Get the models. Any Ollama chat model works; `hedgedoc` is only the local name used in `.env`:

   ```bash
   ollama pull bge-m3
   ollama pull qwen2.5:3b
   ollama cp qwen2.5:3b hedgedoc
   ```

4. Double-click **Start HedgeDoc.bat**, or run `.venv\Scripts\python run_app.py`. The app opens at http://localhost:8501.

The [samples](samples) folder has three documents to try. OCR of scans needs a Tesseract language file; see `OCR_TESSDATA_DIR` in [.env.example](.env.example).

## Inviting other people

1. Double-click **Manage Accounts.bat**. The first account is the admin and keeps the existing documents. Then add one account per person. At their first sign-in, people choose their own password and get a recovery code, which they should keep somewhere safe.
2. Open an HTTPS tunnel to the computer. With [Tailscale](https://tailscale.com/docs/features/tailscale-serve), only invited people can reach the address:

   ```bash
   tailscale serve 8501
   ```

3. Put that address in `.env`, without `https://`, and restart HedgeDoc:

   ```bash
   HEDGEDOC_PUBLIC_HOST=my-computer.my-network.ts.net
   ```

4. Send people the `https://` address, never `localhost`: on their device that means their own computer.

If their browser says `DNS_PROBE_FINISHED_NXDOMAIN`, their device is not using Tailscale yet. It has to be installed there, signed in with the invited account, and show **Connected**, with **Tailscale DNS** switched on in its settings.

The computer must be on while others use it. Do not forward port 8501, or port 11434 of Ollama, on your router: neither is encrypted.

## Settings

Each person's answer settings affect only their own questions. The admin also sets everyone's daily questions, daily uploads and storage.

<details>
<summary>All answer settings and their defaults</summary>

| Setting | Default | Effect |
| --- | --- | --- |
| Temperature | from `.env` | Low stays close to the documents; high varies the wording |
| Top-k | 4 | Passages given to the model |
| Hybrid search | 63% meaning | Balance between meaning and exact keywords |
| Max tokens | 1024 | Longest answer |
| Top-p | 0.9 | Range of words considered when temperature is above 0 |
| Candidates | 12 | Passages ranked before the best are kept |
| Chunk size | 1200 characters | Passage length for documents added afterwards |
| Auto-compact | on, at 1500 tokens | Length at which the older part of a conversation is summarised |

</details>

## Backups

While HedgeDoc runs, it makes one backup a day and keeps the newest seven in `HedgeDoc Backups` in your user folder. Set `BACKUP_DIR` in `.env` to use another disk, which also protects against a disk failure. Guests' documents and history stay encrypted in them. The admin's do not, so keep backups somewhere private.

To restore one, close HedgeDoc and double-click **Restore Backup.bat**. The current data is kept in a separate folder.

## Security

- No sign-up page. Passwords are hashed with scrypt, session tokens with SHA-256, and sessions end after 7 days without use.
- Five wrong passwords lock sign-in for 15 minutes. New people must replace their temporary password.
- Guests' documents, file names, search index and history are encrypted on disk (AES-256-GCM); see below.
- Stores are separate for each person, and a share opens only that one document. The admin's own documents are stored as plain files.
- Link sharing still requires an account. Turning it off ends access at once.
- New files are opened first in a separate process with limits on time and memory, which stops archive bombs and oversized images.
- Common wordings of commands hidden in documents are removed before the model reads them. This does not catch every wording, so check the source of important answers.
- Other devices are accepted only over HTTPS and at the address in `HEDGEDOC_PUBLIC_HOST`.
- `data/` and `.env` are never committed.

### What the admin can and cannot see

Every guest has a key that opens only with their password or their recovery code. Neither is stored, so opening the data folder, a backup or resetting the password does not reveal their documents.

| Situation | Result |
| --- | --- |
| Password forgotten, recovery code kept | The admin resets the password, and the code opens everything again |
| Password and recovery code both lost | The documents are gone for good; the account starts again empty |
| Shared with chosen people or by link | Only those people, or whoever has the whole link, can open the document |
| Shared with everyone | The admin is one of them and can read it |

This has limits. The model runs on the admin's computer, so text is decrypted in its memory while a guest uses it, and a file is briefly unencrypted in the temporary folder while it is being added. Someone who changes the program or watches its memory could read documents in use. Account names, sizes, times and who shares with whom are not encrypted. Invite people only to a computer whose owner they trust.

Documents that guests added before this was introduced are not converted; they have to be added again.

## Project structure

<details>
<summary>Folders</summary>

```text
HedgeDoc/
├── agents/       Understands a question and chooses how to answer it
├── configs/      Reads .env
├── docs/         Images and benchmark results
├── frontend/     Interface source: React, TypeScript, Tailwind
├── samples/      Example documents
├── scripts/      Account management and restoring backups
├── server/       FastAPI server: API, accounts, sharing, file checks, backups
├── services/     Adapters to the three engines
├── tests/        Automated tests
├── web/          Built interface, generated from frontend/
├── workflows/    Document processing pipeline
└── run_app.py    Starts Ollama if needed, the server and the browser
```

</details>

## Development

```bash
cd frontend
npm install
npm run build                 # writes to web/

cd ../..
HedgeDoc\.venv\Scripts\python -m pytest HedgeDoc/tests
```

The tests need neither Ollama nor a `.env`. GitHub runs them on every push to `main` and on pull requests.

## Model credits

The author's `hedgedoc` model is a fine-tuned model based on [Qwen 2.5](https://github.com/QwenLM/Qwen2.5) by Alibaba Cloud, under the Qwen Research License, which allows non-commercial use only. It is not included in this repository. Embeddings use [BGE-M3](https://huggingface.co/BAAI/bge-m3).

HedgeDoc is a personal, non-commercial project. It is not related to the HedgeDoc collaborative Markdown editor.
