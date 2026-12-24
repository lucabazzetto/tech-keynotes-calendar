# Piano: aggiornamento registro eventi e watchlist 2027

Data: 2026-12-24 · Stato: **chiuso**

## Obiettivo
Ripulire `config/curated_events.yaml` dagli eventi e dalle conferenze 2026 ormai passate e registrare solo eventuali keynote 2027 già ufficialmente confermati con data, ora e `source_url`.

## Contesto
- Tutti e 4 gli eventi in `config/curated_events.yaml` (NVIDIA GTC Berlin, GitHub Universe Day 1/2, Microsoft Ignite) sono di ottobre/novembre 2026 e vengono scartati a runtime.
- Due voci della `watchlist` (Oracle AI World 2026, AWS re:Invent 2026) sono anch'esse passate.
- Regola ferrea del progetto: pubblicare **solo** eventi con data e ora di inizio confermate su pagina ufficiale (`source_url`); conferenze con sole date vanno in `watchlist`.

## Passi
1. [x] Rimuovere da `config/curated_events.yaml` i 4 eventi 2026 scaduti e le 2 voci `watchlist` 2026 scadute.
2. [x] Verificare sui siti ufficiali gli eventi 2027 già in `watchlist` (NVIDIA GTC 2027, Google Cloud Next 2027, Snowflake Summit 2027, Databricks Data + AI Summit 2027) per vedere se qualche keynote ha già orario ufficiale.
3. [x] Verificare eventuali altri eventi Q1 2027 confermati ufficialmente (es. Samsung Galaxy Unpacked, CES keynotes rilevanti, ecc.) e aggiungerli tramite `src.manage add-event` o nella `watchlist`.

## Test
- `.venv/bin/python -m unittest discover tests -v` (nota: verificare che `test_curated_events_loading` gestisca correttamente anche il caso in cui non ci siano ancora eventi curati futuri se nessuno ha orario ufficiale).
- `.venv/bin/python -m src.main` eseguito senza errori.

## Esito
- **Modifiche effettuate**:
  - Rimossi da `config/curated_events.yaml` i 4 eventi scaduti del 2026 (`nvidia-gtc-berlin-2026-keynote`, `github-universe-2026-day1-keynote`, `github-universe-2026-day2-keynote`, `microsoft-ignite-2026-opening-keynote`) e le 2 voci `watchlist` 2026 (`Oracle AI World 2026`, `AWS re:Invent 2026`).
  - Aggiunto evento Q1 2027 confermato ufficialmente: `Samsung: The First Look 2027` (`2027-01-04T19:00:00-08:00`, fonte Samsung Global Newsroom).
  - Verificate le 4 conferenze 2027 già in `watchlist` (NVIDIA GTC 2027, Google Cloud Next 2027, Snowflake Summit 2027, Databricks Data + AI Summit 2027): nessun orario ufficiale del keynote ancora pubblicato, confermate tutte in `watchlist`.
  - Aggiunte alla `watchlist` le conferenze 2027 con date ufficialmente annunciate: `Microsoft Build 2027` (9–10 giugno), `Oracle AI World 2027` (18–21 ottobre) e `AWS re:Invent 2027` (29 novembre – 3 dicembre).
  - Reso `test_curated_events_loading` in `tests/test_pipeline.py` resiliente anche al caso `events: []` e aggiunta validazione dello schema della `watchlist`.
- **Test eseguiti**:
  - `.venv/bin/python -m unittest discover tests -v`: 17/17 OK.
  - `.venv/bin/python -m src.main`: completata con successo (`2 events, 0 leads, 0 warnings, 0 errors`, `status=ok`; caricati `Samsung: The First Look 2027` da curated e `Data + AI Live: Rebuilding the data layer for agents` di Databricks da YouTube Live).
- **Cosa resta**: monitorare l'annuncio degli orari ufficiali dei keynote in `watchlist` (a partire da NVIDIA GTC 2027 del 15 marzo) o lasciare che il discovery YouTube li raccolga automaticamente.
