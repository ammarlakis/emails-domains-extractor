# Emails Domains Extractor

This tool authenticates with your email service provider, fetches your emails, and extracts domains/services you appear subscribed to, and prints a sorted list.

## Features
- Gmail support via OAuth login (more providers to come)
- Paginates through messages
- Extracts likely service domains via headers: `From`, `Sender`, `Reply-To`, `Return-Path`, `List-Id`, `List-Unsubscribe`
- Deduplicated, sorted output
- Optional exclusions of ESP/system domains (SendGrid, Mailgun, etc.)

## Setup
1. Create a Python environment and install deps:
   ```bash
   python3 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. Create a Google Cloud project and OAuth client:
   - Go to https://console.cloud.google.com/
   - Enable the Gmail API
   - OAuth consent screen: External (for personal use), add your Google account as test user
   - Create OAuth client ID: Application type "Desktop app"
   - Download the JSON and save it as `credentials.json` in the project root

3. First run will open a browser to authorize and create `token.json`.

## Usage
```bash
python main.py \
  --query "" \
  --label INBOX \
  --max 0 \
  --include-esp \
  --save services.txt \
  --progress
```

- `--query`: Search query (e.g., `from:newsletters` or leave empty to include all)
- `--label`: Label ID or name (e.g., `INBOX`). Omit to include all labels.
- `--max`: Max messages to process (0 means all found)
- `--include-esp`: Include ESP/system domains (e.g., sendgrid.net). Default false.
- `--save`: Save output to a file in addition to printing
- `--include-spam`: Include SPAM/TRASH messages. Default false.
- `--progress`: Show a progress bar while fetching
- `--mode`: `memory` (default) or `disk` (low-memory, writes to temp buckets and merges)
- `--temp-dir`: Directory for temp files in disk mode
- `--buckets`: Number of temp buckets (default 32)
- `--workers`: Concurrent workers for fetching metadata (default 8)
- `--page-size`: Gmail list page size up to 500 (default 500)

Examples:
```bash
# Fetch all messages and print likely services (exclude ESP domains)
python main.py

# Limit to 2000 messages from INBOX with progress
python main.py --label INBOX --max 2000 --progress

# Include ESP/system domains and save to a file
python main.py --include-esp --save services.txt

# Low-memory mode: stream to disk buckets and merge into a file, then print
python main.py --mode disk --save services.txt --buckets 64 --workers 12 --progress

# Use a custom temp directory for bucket files
python main.py --mode disk --temp-dir /tmp --save services.txt
```

## Notes
- Large mailboxes may take time. Use `--max` to test quickly.
- Files `credentials.json` and `token.json` are git-ignored by default.
- Scopes used: `https://www.googleapis.com/auth/gmail.readonly`
- Disk mode is ideal for huge mailboxes: it writes domains to temp buckets, dedups per-bucket, and k-way merges at the end without holding everything in memory.
