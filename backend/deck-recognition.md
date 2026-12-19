# Featured DJ equipment recognition on Unraid

Recognition uses OpenAI Responses API directly from RadioRouter. It does not call Ollama and does not depend on RRR.Trading at runtime. The installer provisions the existing `OPENAI_API_KEY` from the running `rrrtrading-engine` container into `/mnt/user/radiorouter/data/openai_api_key` without printing it. The secret stays on the private persistent NAS mount with mode 600.

## Deploy backend

Copy `deploy-openai-deck.sh`, `deck_recognition.py`, and `main.py` together to Unraid, then run `bash deploy-openai-deck.sh` in that directory. The script backs up the current module, main.py, and SQLite database, updates the live container files, enables recognition, restarts only RadioRouter, and checks `/health`. Docker configuration, mounts, and RRR.Trading are unchanged. The script prints a rollback command after success.

## Publish frontend

Publish `index.html`, `script.20261115-live-details.js`, and `style.css` together through the existing GitHub Desktop workflow. Cache references are bumped in `index.html`. A listener's click on any live DJ card creates the existing per-DJ browser relay. That relay now queues equipment recognition and the selected card polls for its result. It never switches the shared station relay. Recognition polls are limited to a live DJ with an active browser relay, and the API remains bounded by the existing daily, cooldown, and monthly budget controls.

The recognizer sends two distinct full-frame images from that selected relay in one strict-schema `gpt-5.4-mini` Responses API request. It prioritizes controllers and players, and can identify headphones when those are the visible equipment in a close-up. The exact model must be supported by two consistent high-confidence assessments. Images remain in memory and are not stored.

## Limits and storage

One worker runs at a time. Limits are 20 scans per UTC day, one attempt every 30 minutes, a seven-day retry per failed DJ, and USD $5 per month. Cost is reserved before a request and reconciled to returned token usage. Ambiguous timeouts retain the reservation to avoid budget overruns. Successful results are saved indefinitely in `/data/deck.sqlite`. Manual overrides remain higher priority.

Automatic station-relay scans remain enabled with `/data/deck-mode` set to `auto`. Set it to `off` to pause future recognition. A manually selected live DJ is only scanned while that browser-specific relay is active. Older controller-only records receive one additional headphone assessment the first time that DJ is manually selected after this update. That check is stored and is not repeated.

Amazon product mapping and administration remain pending. The frontend shows no purchase link without a verified product mapping.