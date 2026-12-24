# Piano: rimozione Web UI, GitHub Actions e GitHub Pages

Data: 2026-12-24 · Stato: **chiuso**

## Obiettivo
Eliminare la Web UI (`index.html`), il workflow GitHub Actions e la pubblicazione su GitHub Pages (`https://lucabazzetto.github.io/tech-keynotes-calendar/`), rendendo il repository una pipeline headless pulita pensata esclusivamente per il mini PC (`CT 107` `keynotes` → `https://keynotes.bazzetto.duckdns.org`).

## Contesto
- La pipeline gira già in produzione sul mini PC (`CT 107` `keynotes`, `10.10.10.67`, systemd timer ogni 6h, Nginx + Caddy su `https://keynotes.bazzetto.duckdns.org`).
- Il vecchio `.github/workflows/sync_calendar.yml` continua però a girare ogni 6h e a pubblicare `index.html` sotto `lucabazzetto.github.io/tech-keynotes-calendar/`.
- `public/` su `main` contiene file obsoleti (ottobre/novembre 2026).
- **Attenzione coordinamento `CT 107`**: `keynotes-sync.service` esegue `git checkout -- public/` prima di `git pull --ff-only`. Prima di rimuovere `public/` dal tracking git, verificare/aggiornare `keynotes-sync.service` su `CT 107` (nel repo `homelab` / via SSH) per evitare errori del timer.

## Passi
1. [x] Rimuovere `.github/workflows/sync_calendar.yml`.
2. [x] Rimuovere `generate_html()` da `src/generator.py`, la sua chiamata in `src/main.py` e il relativo test in `tests/test_pipeline.py`.
3. [x] Aggiungere `public/` a `.gitignore` e rimuovere `public/index.html`, `public/events.json`, `public/tech_events.ics` dal tracking git (`git rm --cached`), coordinando l'aggiornamento di `keynotes-sync.service` su `CT 107` (rimozione di `git checkout -- public/`).
4. [x] Disabilitare GitHub Pages nelle impostazioni del repo `lucabazzetto/tech-keynotes-calendar` ed eliminare il branch remoto `gh-pages`.
5. [x] Aggiornare `AGENTS.md` e `README.md` per documentare l'architettura reale (`CT 107` mini PC, output solo `tech_events.ics`, `events.json`, `health.json`, nessuna Web UI).

## Test
- `.venv/bin/python -m unittest discover tests -v` (tutti i test verdi).
- `.venv/bin/python -m src.main` genera solo `public/tech_events.ics`, `public/events.json`, `public/health.json` (niente `index.html`).
- `git status` pulito (`public/` ignorato).
- Dopo il deploy su `CT 107`: `systemctl start keynotes-sync.service` termina con exit 0 e `https://keynotes.bazzetto.duckdns.org/tech_events.ics` risponde `200 OK`.
- `https://lucabazzetto.github.io/tech-keynotes-calendar/` risponde `404` (rimosso dal sito personale).

## Esito (2026-12-24)
- **Fatto**:
  - Rimossi `.github/workflows/sync_calendar.yml`, `generate_html()` in `src/generator.py` e relativo test, e untracked `public/` (aggiunto a `.gitignore`).
  - Eliminato il branch remoto `gh-pages` (GitHub Pages disattivato automaticamente; `https://lucabazzetto.github.io/tech-keynotes-calendar/` ora risponde `404`).
  - Aggiornati `AGENTS.md` e `README.md` all'architettura headless su `CT 107`.
  - Su `CT 107`: rimosso `ExecStartPre=-/usr/bin/git checkout -- public/` da `/etc/systemd/system/keynotes-sync.service`, riallineato `/srv/keynotes` a `origin/main` (`6c69616`), rimosso `/srv/keynotes/public/index.html` e rieseguito `keynotes-sync.service`.
- **Test eseguiti**:
  - `.venv/bin/python -m unittest discover tests -v`: `Ran 8 tests in 0.027s — OK`.
  - `curl https://lucabazzetto.github.io/tech-keynotes-calendar/` → `HTTP 404`.
  - `curl https://keynotes.bazzetto.duckdns.org/tech_events.ics` → `HTTP 200`.
  - `CT 107` `keynotes-sync.service`: exit 0, `/srv/keynotes/public/` contiene solo `events.json`, `health.json` (`status: ok`, `events_count: 1`, `errors_count: 0`), `tech_events.ics`.
- **Decisioni**:
  - GitHub resta solo come remote git (pubblico o privato a scelta), senza sito GitHub Pages né CI duplicata.
- **Cosa resta**:
  - Procedere in nuove conversazioni con i task successivi in `docs/tasks/INDEX.md` (`fix-healthcheck-and-alerts`, `optimize-extractors-and-cleanup`, `refresh-2027-events`).

