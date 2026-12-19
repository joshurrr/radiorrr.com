# Featured DJ equipment

The local backend/main.py already includes the integration. For a separate RadioRouter checkout, check and apply deck-recognition.patch from the directory containing main.py with git apply --check and git apply. Copy deck_recognition.py alongside main.py and include COPY deck_recognition.py . in the router Dockerfile. Rebuild and redeploy the router with the existing mounts and settings. Publish the updated index.html, versioned script and style.css together.

All options are environment variables on the router. With no settings the feature is dormant.

* RRR_DECK_OVERRIDES accepts a JSON object keyed by lowercase platform:username without @. For example, `{"tiktok:demo":{"brand":"Example","model":"X-100"}}`. A null entry suppresses recognition for that account. Use only for known stable setups.
* RRR_OLLAMA_URL is the base URL of an operator-controlled local Ollama instance reachable from the router container. RRR_DECK_MODEL selects an installed vision model. Set both to enable image processing. The router sends the lower 55% of frames to that host, which can include people. It does not save images to disk. Use a trusted private service and check its logging settings.

On /api/live polls, the station relay is sampled in the background up to four times per burst, at least 12 seconds apart. Two matching readable model reports from distinct images are required. Results are estimates and can be wrong. The in-memory cache resets on relay change. Recognition retries after ten minutes without a match and rechecks after thirty minutes with a match. Browser-only alternate streams are not analysed.

Verify relay.deck in /api/live for a known account. Confirm that switching to a DJ without equipment hides the label. To disable sampling, unset RRR_DECK_MODEL and recreate the container.
