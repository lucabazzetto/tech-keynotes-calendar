# Piano: stabilizzazione healthcheck e riduzione notifiche Telegram

Data: 2026-12-24 · Stato: **aperto**

## Obiettivo
Eliminare i falsi allarmi Telegram provenienti da Uptime Kuma (`Keynotes Health (JSON)` su `https://keynotes.bazzetto.duckdns.org/health.json`) e ridurre i falsi positivi delle notifiche leads su `CT 107`.

## Contesto
- Su `CT 105` Uptime Kuma monitora `https://keynotes.bazzetto.duckdns.org/health.json` con JSON Query `$.status == ok`.
- Oggi `src/generator.py` imposta `status = "degraded"` appena `result.errors` contiene **anche 1 solo errore** (es. un 429/timeout temporaneo su 1 canale YouTube su 15). Lo stato resta `degraded` per 6 ore fino al run successivo, causando flapping DOWN/UP su Telegram.
- Se tutte le fonti falliscono, `src/main.py` oggi sovrascrive comunque `tech_events.ics` con un file vuoto.
- Su `CT 107`, `/usr/local/bin/keynotes-notify-leads.py` invia su Telegram i nuovi leads di `health.json`: keyword troppo generiche in `config/sources.yaml` (`GitHub`, `Oracle`, `Claude`, `Anthropic`) e matching fragile in `find_unverified_leads()` generano rumore.

## Passi
1. [ ] Rivedere `generate_health()` in `src/generator.py` (e `PipelineResult` in `src/pipeline.py`):
   - Separare `warnings` (errori isolati/transitori su singoli canali) da `errors` critici (config illeggibile o fallimento di massa, es. ≥50% dei canali YouTube).
   - Mantenere `status: "ok"` quando il feed viene generato correttamente e gli errori sono sotto soglia; passare a `"degraded"` solo in caso di guasto reale/diffuso.
   - Mantenere comunque i dettagli in `warnings` / `errors` per diagnosi.
2. [ ] Aggiungere un **circuit breaker** in `src/main.py`: se l'esecuzione è in stato di errore critico e `events` è vuoto ma esiste già un `public/tech_events.ics` valido, non sovrascrivere i file del feed (aggiornare solo `health.json`).
3. [ ] Ripulire `positive_keywords` in `config/sources.yaml` (rimuovere nomi azienda generici non qualificati da `event`/`keynote`/`summit`/`unpacked`/`devday`/ecc.).
4. [ ] Migliorare `find_unverified_leads()` in `src/pipeline.py` con normalizzazione/alias aziendali (es. `AWS` ↔ `Amazon Web Services`, `Apache Airflow` ↔ `Airflow`) per evitare falsi leads già coperti da `watchlist` o `events`.
5. [ ] Aggiungere unit test in `tests/test_pipeline.py` per soglia `health.json`, circuit breaker e `find_unverified_leads()`.

## Test
- `.venv/bin/python -m unittest discover tests -v` (inclusi i nuovi test su health threshold, circuit breaker e alias leads).
- Verifica manuale di `public/health.json`: campo `status` compatibile con la JSON Query `$.status == ok` di Uptime Kuma e campi `leads` compatibili con `/usr/local/bin/keynotes-notify-leads.py` su `CT 107`.
