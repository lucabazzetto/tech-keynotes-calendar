# Piano: ottimizzazione extractors, fix bug e pulizia codice morto

Data: 2026-12-24 · Stato: **chiuso**

## Obiettivo
Correggere i bug residui nella generazione degli eventi YouTube, velocizzare e rendere più affidabile l'acquisizione dei live stream, rimuovere campi/dipendenze inutilizzate e rafforzare la copertura dei test.

## Contesto
- `src/extractors/youtube.py` imposta `title=f"{company}: {title}"` e `location=f"YouTube Live - {entry.link}"`, ma `src/models.py` aggiunge già `[Company]` al `SUMMARY` e `stream_url` a `LOCATION` → duplicazioni visibili nel calendario.
- I 15 canali YouTube vengono interrogati sequenzialmente e per ogni video che matcha keyword generiche (`event`, `launch`, `live:`) viene scaricata l'intera pagina HTML (~1 MB) ad ogni run.
- Il feed RSS YouTube restituisce solo gli ultimi 15 video: su canali molto attivi (AWS, NVIDIA, Google Cloud, Microsoft) uno stream schedulato giorni prima può uscire dalla finestra prima dell'evento.
- `config/sources.yaml` e `src/manage.py` portano avanti campi morti (`canonical_time`, `canonical_tz`, `livestream_hub`) non usati da nessun extractor; `requirements.txt` include `pytz` non più usato.

## Passi
1. [x] Fix duplicazioni in `src/extractors/youtube.py`: non prependere `{company}: ` al titolo (o evitarlo se già presente) e impostare `location="YouTube Live"` senza duplicare l'URL.
2. [x] Parallelizzare il fetch dei canali in `src/extractors/youtube.py` con `ThreadPoolExecutor` (es. `max_workers=5`, sessione per-worker o thread-safe) e migliorare retry/backoff su `429`/`5xx`.
3. [x] Introdurre una cache leggera su disco (es. `.cache/youtube_non_live.json`, ignorata da git, con TTL 7 giorni) per i `video_id` già verificati come upload normali (non live), evitando di riscaricare pagine HTML identiche ogni 6 ore.
4. [x] Valutare/implementare controllo della tab `/streams` di YouTube (o supporto opzionale `YOUTUBE_API_KEY`) per non perdere stream schedulati oltre i 15 video del feed RSS.
5. [x] Rimuovere i campi inutilizzati (`canonical_time`, `canonical_tz`, `livestream_hub`) da `config/sources.yaml`, `src/manage.py` e test, e verificare/rimuovere dipendenze non usate in `requirements.txt` (es. `pytz`).
6. [x] Ampliare `tests/test_pipeline.py` con test mock end-to-end su `check_youtube_streams`, cache non-live, duplicazione titolo/location e `src/manage.py`.

## Test
- `.venv/bin/python -m unittest discover tests -v` (tutti i test verdi).
- Benchmark prima/dopo di `.venv/bin/python -m src.main` (tempo di esecuzione e numero richieste HTTP).
- Verifica del `.ics` generato: nessuna duplicazione `[Company] Company:` o doppio URL in `LOCATION`.

## Esito
- **Cosa è stato fatto:**
  - `src/extractors/youtube.py`: rimosse duplicazioni di titolo (`_clean_title`) e `location="YouTube Live"`; parallelizzato il fetch dei 15 canali con `ThreadPoolExecutor(max_workers=5)` e sessione HTTP per-thread con retry `total=3, backoff_factor=0.8, respect_retry_after_header=True`; aggiunta cache atomica su disco `.cache/youtube_non_live.json` (TTL 7 giorni, ignorata in `.gitignore`) per saltare i `video_id` non-live; aggiunta discovery best-effort sulla tab `/channel/{id}/streams` (`parse_streams_tab_candidates`) che intercetta stream schedulati fuori dalla finestra RSS dei 15 video usando `upcomingEventData.startTime` senza scaricare `/watch`.
  - `config/sources.yaml`, `src/manage.py`, `AGENTS.md`: rimossi campi inutilizzati `canonical_time`, `canonical_tz`, `livestream_hub` e flag CLI `--time`/`--tz`; rimosso `pytz` da `requirements.txt`.
  - `tests/test_pipeline.py`: aggiunti 4 nuovi test (end-to-end YouTube senza duplicazioni, cache non-live + TTL + non-caching errori HTTP, discovery tab `/streams`, `src/manage.py`).
- **Test eseguiti:**
  - `.venv/bin/python -m unittest discover tests -v` → **17/17 OK** in 0.055s.
  - Benchmark live `.venv/bin/python -m src.main`: cold run **3.97s**, warm cache run **3.09s** (4 `video_id` non-live cachati, 0 errori, 0 warnings, 1 evento live schedulato Databricks rilevato).
  - Verifica `public/tech_events.ics`: `SUMMARY:[Databricks] Data + AI Live: Rebuilding the data layer for agents` e `LOCATION:YouTube Live - https://www.youtube.com/watch?v=7n5EsljEJyE` (nessuna duplicazione).
- **Cosa resta:**
  - Task successivo in `docs/tasks/INDEX.md`: `refresh-2027-events` (da aprire in una nuova conversazione).
