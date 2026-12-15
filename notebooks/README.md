# Run a research campaign in one notebook cell

Copy all of [cell.py](cell.py) into **one Python cell** in a Linux Jupyter notebook. Run it once and keep the kernel alive during the calculation. No upload is needed for the bundled [Saygili single-junction study](../protocol/benchmark-device-v1.json).

## Before running

- Enable outbound internet access for GitHub, Python package and interpreter downloads, your planner endpoint and the [live sources](../pvagent/retrieval.py). Use a Linux CPU runtime with Git, a Python kernel with pip, and writable temporary storage that permits running executables. The tested kernel was Python 3.11 on x86-64.
- Choose a writable `RUN_DIR` at the top of the cell. For recovery after the notebook shuts down, use persistent storage that supports SQLite locking. The default is `helioloop-runs/saygili-ifm` below the current directory.
- The cell uses `https://api.ifm.ai/v1` and `IFM/K2-Horizon-375B-A23B` for every planner decision. Set `IFM_API_KEY` in the environment or attach a secret with that name in Colab or Kaggle and grant the notebook access. The cell checks those sources in order and falls back to masked input. Never paste the key into the source or include it in a path. The cell ignores generic `LLM_*` settings.
- Keep the old `helioloop-runs/saygili` directory and any ZIP intact. The planner changes the implementation manifest, so the first run of this version needs a **fresh directory** and repeats retrieval and baseline simulations. The new default uses a separate path. Never transplant an old journal or solver files into it.

The cell checks out the pinned commit, prepares a temporary isolated Python 3.12 environment (downloading Python when needed) and installs [requirements.lock](../requirements.lock). It leaves kernel packages unchanged and requires no administrator access, display, desktop application or SCAPS-1D installation.

## Use a preregistered study

Leave both study settings at `None` for the default. For another [pv-study-v1 catalog](../example-study.json), set `STUDY` to the JSON path and `STUDY_SHA256` to its **previously registered** 64-character digest. Supply the referenced decks and any native projects under the study directory, preserving their relative paths and registered hashes. Use a fresh `RUN_DIR` for a different study. The existing validator checks the registration, physical conditions and data files and saves the inputs for replay.

## Follow and recover the run

The normal literature, simulation, critic and debugging roles run in the isolated interpreter. The model chooses from permitted actions and query formats. The notebook shows journal event numbers for attempts, completions, failures and critic decisions. The selected lookups and design points can vary. A failed lookup can be visible even if the campaign eventually succeeds.

Only the deterministic critic can open screening after both baselines pass or accept a design after both Solcore and HelioLoop Device meet the locked target. A missed baseline invokes the existing fixed diagnostics. Unresolved failures show the failed metrics and checks and require human review.

Each request uses strict JSON Schema with an enum of the available action IDs. IFM gets short descriptions and the relevant numbers. Truncated, empty, malformed or inadmissible answers trigger at most two shorter retries with the same options. The notebook reports each rejection. After three rejected answers, a running campaign records `BLOCKED` with the causes and stops before executing that choice. A failed startup probe stops before research begins.

To resume a blocked or interrupted run, rerun the same cell with the same settings, pinned version and compatible runtime. Retain the **entire** run directory including `journal.sqlite3`, inputs and raw files. Completed operations are shown again from the journal. An interrupted operation without a committed result may run again. An environment or evidence mismatch blocks reuse. A terminal failure is replayed without blindly repeating simulations.

## Collect the evidence

The cell replays the journal and solver curves. Only a verified `TARGET_MET` result produces a ZIP next to the run directory, by default `helioloop-runs/saygili-ifm.zip`. It contains the journal, raw solver files, curves, tables, figures, source responses, locked inputs, implementation and offline verifier. The notebook prints the journal head, output path and ZIP SHA-256. Save these with the ZIP. After extraction, run `python -I -S verify_export.py` from the extracted directory with Python 3.12 and compare its journal head with the notebook output.

An unchanged, verified ZIP is reused on subsequent runs. If a prior ZIP is missing its receipt or differs from the recorded hash, preserve the old ZIP separately before rerunning. No ZIP is published for a blocked or unsuccessful campaign. Inspect the notebook messages, journal and any `result.json` in the run directory. The archive includes study data, HTTP bodies, planner endpoint and model name. Review it before sharing.
