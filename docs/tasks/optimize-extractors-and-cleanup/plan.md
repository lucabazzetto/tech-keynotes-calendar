# Piano: ottimizzazione extractors, fix bug e pulizia codice morto

Data: 2026-12-24 · Stato: **aperto**

## Obiettivo
Correggere i bug residui nella generazione degli eventi YouTube, velocizzare e rendere più affidabile l'acquisizione dei live stream, rimuovere campi/dipendenze inutilizzate e rafforzare la copertura dei test.

## Contesto
- `src/extractors/youtube.py` imposta `title=f"{company}: {title}"` e `location=f"YouTube Live - {entry.link}"`, ma `src/models.py` aggiunge già `[Company]` al `SUMMARY` e `stream_url` a `LOCATION` → duplicazioni visibili nel calendario.
- I 15 canali YouTube vengono interrogati sequenzialmente e per ogni video che matcha keyword generiche (`event`, `launch`, `live:`) viene scaricata l'intera pagina HTML (~1 MB) ad ogni run.
- Il feed RSS YouTube restituisce solo gli ultimi 15 video: su canali molto attivi (AWS, NVIDIA, Google Cloud, Microsoft) uno stream schedulato giorni prima può uscire dalla finestra prima dell'evento.
- `config/sources.yaml` e `src/manage.py` portano avanti campi morti (`canonical_time`, `canonical_tz`, `livestream_hub`) non usati da nessun extractor; `requirements.txt` include `pytz` non più usato.

## Passi
1. [ ] Fix duplicazioni in `src/extractors/youtube.py`: non prependere `{company}: ` al titolo (o evitarlo se già presente) e impostare `location="YouTube Live"` senza duplicare l'URL.
2. [ ] Parallelizzare il fetch dei canali in `src/extractors/youtube.py` con `ThreadPoolExecutor` (es. `max_workers=5`, sessione per-worker o thread-safe) e migliorare retry/backoff su `429`/`5xx`.
3. [ ] Introdurre una cache leggera su disco (es. `.cache/youtube_non_live.json`, ignorata da git, con TTL 7 giorni) per i `video_id` già verificati come upload normali (non live), evitando di riscaricare pagine HTML identiche ogni 6 ore.
4. [ ] Valutare/implementare controllo della tab `/streams` di YouTube (o supporto opzionale `YOUTUBE_API_KEY`) per non perdere stream schedulati oltre i 15 video del feed RSS.
5. [ ] Rimuovere i campi inutilizzati (`canonical_time`, `canonical_tz`, `livestream_hub`) da `config/sources.yaml`, `src/manage.py` e test, e verificare/rimuovere dipendenze non usate in `requirements.txt` (es. `pytz`).
6. [ ] Ampliare `tests/test_pipeline.py` con test mock end-to-end su `check_youtube_streams`, cache non-live, duplicazione titolo/location e `src/manage.py`.

## Test
- `.venv/bin/python -m unittest discover tests -v` (tutti i test verdi).
- Benchmark prima/dopo di `.venv/bin/python -m src.main` (tempo di esecuzione e numero richieste HTTP).
- Verifica del `.ics` generato: nessuna duplicazione `[Company] Company:` o doppio URL in `LOCATION`.
