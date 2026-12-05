# Tender Screener ("Tenders for you")

Picks the scraped tenders each user should look at, **without opening tender
documents**, and shows them in Bidwise (dashboard card, alerts) and the desktop
app ("Tenders for you" page).

It runs as its own container next to the backend on the OCI server
(`deploy/oci/compose.yaml`, service `screener`). It talks to the backend only
through `/client/screener-service/*`, with a dedicated **screener key**. It is
switched on and off in the server console, in the **Tender Screener** tab.

## What it does for each new tender
1. **Value:** reads the tender value from the listing text, in ₹ crore.
2. **Work type:** building, road, bridge, metro… It tries the keyword list first. For unclear
   titles it asks a free AI provider (Groq / Gemini / OpenRouter / Ollama, in the console's
   order); if they all fail, the tender is marked "guessed".
3. **Rule:** finds the approved rule for the department and work type (an organisation's own
   override first). With no rule, the tender is marked **"Check rules"**.
4. **Can we qualify:** works out the largest value the organisation's **Our limits** qualify for
   on similar works (e.g. 1 × 60% / 2 × 40% / 3 × 30%) and on turnover (e.g. average of 5 years
   ≥ 30%, or total of 3 years ≥ 150%). The verdict is **eligible / borderline (within 10%) / not
   eligible**, with the reasons.
5. **Interests (each user):** simple filters (value range, work types, departments, locations),
   then the free-text interests by AI. This only applies to eligible and borderline tenders.

The AI only ever sees public listing text and the user's interest text. Company figures stay in
this code.

## The rulebook is learned from documents you choose
The operator adds **training tenders** in the console (Tender Screener → Rulebook → Training set):
- **Downloaded tenders:** scraped tenders whose documents are already downloaded.
- **Uploaded documents:** documents for any other tender.
- **Notes:** optional, e.g. "criteria in NIT clause 4".

**Train** runs these steps:
1. The backend's Bid Agent reader reads each tender's qualification criteria with the
   **Rulebook reader** model (chosen in the console).
2. This service turns the criteria into percentages of the tender value.
3. It combines the samples per department and work type, and proposes a rule (e.g. "4 of 5
   samples agree"; samples more than 10 points apart are marked "Varies").
4. Rules apply only after you **Approve** them.
5. When new training tenders disagree with an approved rule, a "Changed?" proposal appears for
   review.

Department and value can be left blank on upload: the read takes the department from the
documents' employer and the value from the first pages ("estimated cost…").

### Department library (works with any model)
Each good read also drafts its department's **library entry** on the server:
- a short **profile**: where the criteria are and the usual pattern;
- a **gold** example: the criteria read from that tender.

Once you approve an entry in the console (Training → Department library), every model that
reads that department's documents gets it as reference text: Claude, Gemini, Groq, Ollama.
This applies both to the rulebook reader and to the Bid Agent, so switching models needs no
retraining. The Mac Tender QC library (`Tenders/library/<DEPT>/profile.md + gold.json`) can be
loaded as drafts with `deploy/oci/import_screener_library.py`.

## Running
- **On the server:** `deploy/oci/compose.yaml` builds this folder.
  1. Create the key in the console (**Tender Screener → Screener key → Create**).
  2. Put it in `deploy/oci/.env` as `SCREENER_KEY=...`.
  3. Deploy as usual (`deploy-backend.sh`).
- **Logs:**
  ```bash
  docker compose logs -f screener
  ```
  Run it in `deploy/oci`.
- **Locally** (e.g. on the Mac, against the public server):
  ```bash
  BACKEND_URL=https://<server> SCREENER_KEY=scr_... STATE_DIR=./state python3 -m screener.run
  ```
- **Tests:**
  ```bash
  python3 -m unittest discover -s tests
  ```

No third-party packages: Python 3.10+ standard library only.

## Files
- `screener/engine.py`: value parsing, work-type keywords, rule matching, qualification maths,
  filters, rule-builder maths.
- `screener/ai.py`: OpenAI-compatible providers with fallbacks.
- `screener/server_api.py`: backend calls.
- `screener/run.py`: the loop (every minute) and the rule builder.
