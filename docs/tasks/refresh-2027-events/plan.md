# Piano: aggiornamento registro eventi e watchlist 2027

Data: 2026-12-24 · Stato: **aperto**

## Obiettivo
Ripulire `config/curated_events.yaml` dagli eventi e dalle conferenze 2026 ormai passate e registrare solo eventuali keynote 2027 già ufficialmente confermati con data, ora e `source_url`.

## Contesto
- Tutti e 4 gli eventi in `config/curated_events.yaml` (NVIDIA GTC Berlin, GitHub Universe Day 1/2, Microsoft Ignite) sono di ottobre/novembre 2026 e vengono scartati a runtime.
- Due voci della `watchlist` (Oracle AI World 2026, AWS re:Invent 2026) sono anch'esse passate.
- Regola ferrea del progetto: pubblicare **solo** eventi con data e ora di inizio confermate su pagina ufficiale (`source_url`); conferenze con sole date vanno in `watchlist`.

## Passi
1. [ ] Rimuovere da `config/curated_events.yaml` i 4 eventi 2026 scaduti e le 2 voci `watchlist` 2026 scadute.
2. [ ] Verificare sui siti ufficiali gli eventi 2027 già in `watchlist` (NVIDIA GTC 2027, Google Cloud Next 2027, Snowflake Summit 2027, Databricks Data + AI Summit 2027) per vedere se qualche keynote ha già orario ufficiale.
3. [ ] Verificare eventuali altri eventi Q1 2027 confermati ufficialmente (es. Samsung Galaxy Unpacked, CES keynotes rilevanti, ecc.) e aggiungerli tramite `src.manage add-event` o nella `watchlist`.

## Test
- `.venv/bin/python -m unittest discover tests -v` (nota: verificare che `test_curated_events_loading` gestisca correttamente anche il caso in cui non ci siano ancora eventi curati futuri se nessuno ha orario ufficiale).
- `.venv/bin/python -m src.main` eseguito senza errori.
