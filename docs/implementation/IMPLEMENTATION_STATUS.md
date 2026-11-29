# Implementation status

Updated 2026-09-27.

## Current checkpoint

M0-M4 has a working, previously exercised vertical slice. The current task is reliability
hardening, not starting M5. Branch `feat/m0-m4-vertical-slice` is based on pushed commit
`7454bb7`; this checkpoint's source edits remain uncommitted.

### September 27 deployed recovery gate

The reliability batch is deployed to the API, Model Gateway and CPU worker. The active
feature-length workflow completed before worker rollout; no active workflow was interrupted
for deployment. A PostgreSQL custom-format backup was created before rollout:

- `data/backup/mp2-20260927T042613Z.dump` (957,329 bytes), SHA-256
  `13dfb9b38bfb3672d658ccb91ae719fae33fcb45b82b3f6e3e1b752f1e36dd49`.
- The deployed worker image is
  `sha256:dfcb2d757952a36c819ff7fe84b19ed41c8e0170095a349aed95fd5333fbefa9`.
  The preceding image remains locally tagged as `mp2-worker-cpu:pre-heartbeat-20260926`
  for rollback.
- The guarded synthetic recovery verifier observed a heartbeat during `ExtractVisual`,
  killed only the validated `mp2-worker-cpu-1` container, restarted it immediately, and
  verified Temporal's heartbeat-timeout retry. Run
  `06dda90e-b9e7-43d2-ac7b-33aef86357de` reached `evidence_ready` in 84.8 seconds with
  68 measurements, 12 segments, 48 claims and 12 local model executions. Natural-key
  checks found zero duplicates. No private fixture or data service was touched.

Long activities now heartbeat every 10 seconds with a 60-second Temporal timeout; existing
start-to-close limits continue to bound hung native tools. The verifier at
`tools/admin/verify_worker_recovery.py` refuses to run if another workflow is active or
the target is not the running MP2 CPU worker.

Reconciled against the running system on September 27:

- Ubuntu 24.04 / WSL2 and Docker are operational. A hidden `wsl ... sleep infinity`
  client is keeping the distro attached; no WSL shutdown was performed.
- Six core services plus llama-server are running. All six services with health checks
  are healthy; worker-cpu is running. MP2's only published port is
  `127.0.0.1:8000`.
- The live database is already at `0003_supersession`, with 14 evidence-ready, one
  failed, one running and one created analysis at inspection time.
- The pre-existing feature-length workflow completed before the worker rollout. This
  session did not ingest another film, cancel/reset that run, or use a private film as
  a fault-injection target.
- WSL filesystem: 166 GiB used / 790 GiB available; D: approximately 1.7 TiB used /
  2.9 TiB available. No new model weights or dependencies were installed.

### Reliability changes in the working tree

- Frozen revision 0001 as explicit historical PostgreSQL DDL. Importing today's ORM
  had made clean installs create 0003's columns prematurely. Existing schemas are not
  rewritten. Fresh upgrade, downgrade and 0002-to-head preservation are tested in
  disposable databases.
- Publication is serialized per source asset. Creation time plus UUID determines the
  current run, including out-of-order completion. Existing supersession chains remain
  intact. A retried assembly returns the stored summary without changing its counts,
  content hash or evidence, and delayed failure markers cannot demote published runs.
- Encoder output is atomically renamed only after successful completion. Audio
  normalization rebuilds legacy local outputs rather than trusting potentially partial
  WAVs. Suspicious constant OpenCV samples are checked against FFmpeg; genuinely static
  footage is accepted. Failed visual reads now fail explicitly.
- Source materialization uses per-writer temporary files and hash verification. The
  pre-existing content-addressed cache/concurrency changes are retained.
- API run responses expose `superseded_by_id` and `superseded_at`.
- The mezzanine activity was already deployed **without** a Temporal patch marker.
  Its activity order is therefore preserved, not retroactively patched. A contract test
  pins that order and a read-only replay test checks the retained active history.
  Future sequence changes must be versioned before deployment.

Validation commands and final counts for this checkpoint are recorded below. Source
tests use the existing Python 3.12 test image with this working tree mounted read-only.
The deployment state is recorded above; no result based on a private feature film is used
as reliability evidence.

### September 25 validation

| Check | Result |
|---|---|
| Unit + reproducibility, network disabled | **99 passed**, 70.25 s |
| Disposable PostgreSQL migrations/publication + read-only Temporal replay | **5 passed**, 14.84 s |
| Ruff | Clean |
| Strict mypy | Clean, 21 source files |
| Git whitespace check | Clean |
| Disposable test database cleanup | Verified: zero `mp2_test_*` databases remain |

The only warnings were dependency deprecations (Alembic path splitting and Python 3.12's
legacy audio modules). The deployed integration suite passed **10 passed, 5 skipped**;
the guarded synthetic worker-kill recovery gate is recorded above.

The core offline command, run from the Linux repository directory, was:

```bash
docker run --rm --network none -v "$PWD:/repo:ro" -w /repo \
  --entrypoint python mp2-test:latest \
  -m pytest -q -p no:cacheprovider tests/unit tests/reproducibility
```

The opt-in database and replay commands are in [OPERATIONS.md](OPERATIONS.md#tests-and-linting).
No application database rows were migrated or repaired by these tests. The WSL client
keep-alive is still running; ending it releases that client, not an MP2 data volume.

This file distinguishes three things deliberately, because conflating them is how a project
starts believing its own scaffolding:

- **Implemented** — the code exists.
- **Verified** — it was run on DEV-01 and observed to work.
- **Not tested** — it exists but has never been exercised. Treated as unproven.

## Acceptance gates

The gate table is historical evidence from September 21, with the generative-path
extension on September 23. It is not a fresh certification of the September 25 edits.

| Gate | State | Evidence actually observed |
|---|---|---|
| **G0** Environment | **Verified** | Live audit (DEV-01-AUDIT.md). WSL2 + Ubuntu 24.04 + systemd; Docker Engine 29.1.3 and Compose v2.40.3 inside Linux. `ruff` clean, `mypy --strict` clean on 19 files, 37 unit/reproducibility tests pass. |
| **G1** Infrastructure | **Verified** | Six core services healthy (~60 s). Data survived `down`, a cross-volume WSL distro move and a full WSL restart: row counts and SHA-256 unchanged. Migrations `0001`+`0002` applied; all three natural-key constraints present. `pg_dump` produced a 64,654 B dump. |
| **G2** Ingest | **Verified** | Work registered, asset hashed (SHA-256 matched the fixture exactly), ffprobe probed, object stored in `mp2-raw`, run created, workflow dispatched. Rights metadata enforced (**422**); ingest-root containment enforced (**403** on `/etc/hostname`). Asserted by 3 integration tests. |
| **G3** Extraction | **Verified** | `synthetic-speech.mp4` (8.58 s) → 2 shot segments (cut at 4,292 ms, the exact fixture midpoint), 17 measurements from 7 extractors. ASR returned `en` at p=0.974 with 2 utterances of real transcribed speech. D0 rerun equality by content hash and D1 by numeric tolerance, including a cross-process check. |
| **G4** Evidence | **Verified, including the generative path** | Scene packets written to `mp2-derived`; every claim linked to a segment, a `model_execution` and non-empty evidence refs; `execution_location=local`, `estimated_cost=0`. External routing disabled. **llama.cpp now exercised end to end** with Qwen2.5-1.5B and 7B under grammar-constrained decoding. |
| **G5** Resilience | **Verified** | Worker SIGKILLed while the run was in progress; a new worker resumed and the run reached `evidence_ready`. Totals equalled distinct natural keys exactly: measurements 17/17, segments 2/2, claims 8/8, executions 2/2. **Zero duplicate canonical rows.** |
| **G6** Portability | **Verified** | AST test rejects provider SDK imports in `packages/domain` and `packages/schemas`. Scene packet asserted to contain no genome, projection or provider fields, no media bytes, and to reject unknown fields. No vendor-specific field is needed to read stored evidence. |
| **G7** Security | **Verified for MP2 publishing** | `.env` gitignored and untracked; no credentials in the tree. Worker egress to a public model provider **blocked** (`URLError`) by internal networks. Gateway reports `external_models_enabled=false`, routing to `mp2-deterministic-baseline`. MP2 publishes only `127.0.0.1:8000`. An unrelated, unattributed WSL `*:80` listener remains a host-level finding; it is absent from all MP2 containers. Significant gaps remain — see SECURITY.md. |

### Test results

```
mp2.sh test               45 passed, 10 skipped   47.7 s
mp2.sh test-integration   10 passed               12.4 s   (against the live stack)
mp2.sh lint               clean
mp2.sh typecheck          clean (mypy --strict)
```

The 10 skips are the integration tests skipping when no stack is reachable; they pass under
`test-integration`, which joins the `app` network.

### Generative path proven (2026-09-23)

- **Models installed**: Qwen2.5-1.5B-Instruct and Qwen2.5-7B-Instruct, Q4_K_M GGUF, both
  **Apache-2.0**. These met the project's selected model-license requirements; other
  candidates were not selected. This is not a blanket legal conclusion about proprietary use.
- **Schema validity is guaranteed by the grammar**, not by the model. llama.cpp decodes
  against a JSON Schema derived from MP2's own contract, so a small model is a legitimate
  choice rather than a data-integrity compromise.
- **Three defects found and fixed by running it**:
  1. The 1.5B emitted **zero citations** on every claim. `evidence_refs` now has
     `min_length=1`, so the grammar forces a citation.
  2. The model echoed the input packet's `scene-packet/1` as its output `schema_version`.
     That field is now a pinned `Literal`.
  3. **MP2 recorded the wrong model in lineage.** The adapter reported the *configured*
     model while llama-server was serving a different one. Provenance now follows the
     server's own report, and a mismatch is surfaced as a warning. Regression-tested in
     `tests/unit/test_llama_adapter.py`.
- The activity now validates every adapter response against the contract before persisting.

### Scaling measured

A synthetic fixture ladder (varying duration, resolution and shot count independently) was
analysed end to end. Full results and corpus projections: BENCHMARKS.md.

- **Steady state is faster than realtime**: 300 s of video analysed in 44.4 s (0.15×).
- **Resolution is the dominant driver.** 4× the pixels costs 3.84× in `ExtractVisual` —
  essentially linear. Duration scales sub-linearly.
- **Cold start is ~40 s** of numba JIT in the first `ExtractAudio` of a fresh worker
  process, then 0.7–6.8 s. One-off per worker, not per work.
- MP2 adds ~1.96 MB of storage per media-minute, ~98% of it uncompressed normalized audio.
- Projected 50-work corpus: ~338k measurement rows, ~10.8 GB MP2-added storage, and
  ~13.6 h (360p) to ~52 h (1080p) of single-worker wall clock.

### Also verified

- **Web console** (`ui` profile) builds, serves on `127.0.0.1:5173`, proxies `/api/` through
  nginx, and renders real data: live health, 5 analysis runs, and an evidence browser
  showing measurements with extractor@version, repeatability class and content hashes,
  claims with confidence and evidence refs, and the local model execution.
- **Backup** (`mp2.sh backup`) produces a restorable custom-format dump.

## Milestones

| Milestone | State | Notes |
|---|---|---|
| M0 repository | Complete | Production-shaped monorepo, Python 3.12 packaging, web lockfile, ruff clean, docs, license record. |
| M1 infrastructure | Complete | Profiled Compose stack, five named networks (four internal), health checks, resource limits, named volumes. |
| M1/M2 data foundation | Complete | 20 canonical tables, UUID + version lineage, pgvector 0.8.6, `ObjectStore` protocol with S3 and local adapters, six buckets. |
| M2 ingest | Complete | Rights-gated, hash-verified, ffprobe-probed, object-stored, workflow-dispatched. |
| M3 deterministic extraction | Complete | ffprobe, ffmpeg normalization, PySceneDetect, OpenCV, librosa, faster-whisper, dialogue statistics — all versioned, licensed and lineage-bearing. |
| M4 gateway + evidence | Complete for the local path | Provider-neutral contracts, scene packets, evidence claims, model executions, deterministic baseline and locally exercised Qwen2.5 adapters. |
| M5+ genome / projections | **Not started, by design** | Declared as workflow boundaries and implemented as explicit deferrals. |

## Earlier implementation work (September 21-23)

The repository previously contained a scaffold whose status file described M3/M4 as
"Partial". In fact **all fourteen Temporal activities were no-op stubs** that performed no
extraction, wrote nothing to PostgreSQL and never updated run status. A workflow could
complete while the analysis run sat at `created` forever.

Replaced with real implementations:

- **Activities now do the work** — probe, normalize, segment, extract visual/audio,
  transcribe, build packets, interpret, assemble — and persist measurements, segments,
  evidence claims and model executions with full lineage.
- **Extractor registry** with runtime-resolved versions, repeatability classes and
  mandatory license records.
- **Idempotency**: natural-key upserts plus migration `0002` constraints
  (`UNIQUE NULLS NOT DISTINCT`), so retries converge instead of duplicating.
- **Deterministic baseline adapter** behind the Model Gateway (ADR 0002), making the
  semantic boundary testable without model weights.
- **Sync activities on a thread pool.** Activities were `async def` while calling blocking
  libraries, which stalls Temporal's event loop. They are now synchronous and run on a
  bounded `ThreadPoolExecutor`.
- **Run status is persisted**, including terminal failure via `MarkRunFailed`.
- **Real tests**: extractor registry invariants, baseline adapter contract, D0/D1
  reproducibility, and an end-to-end integration suite.
- **Web console** now reads real data from the API instead of rendering placeholders.
- **Environment**: WSL distro moved off a nearly-full C:; `.wslconfig` written to make the
  resource policy explicit and stop WSL killing the stack between commands.

### Infrastructure defects found and fixed while verifying

None of these were visible without actually running the stack:

1. **Temporal was unreachable despite being healthy.** `temporalio/auto-setup` binds the
   frontend to one auto-detected interface address, not `0.0.0.0`. Attached to two
   networks, Docker DNS resolved the service name to the address it was *not* bound to, so
   every client got `connection refused` and the worker never started. Temporal is now on
   `app` only.
2. **Temporal's health check used deprecated `tctl` and had no `start_period`**, so on this
   machine's storage it was declared unhealthy before it finished starting. Now uses the
   `temporal` CLI with `start_period: 180s`.
3. **`ports:` on postgres, temporal and seaweedfs never took effect.** A container attached
   solely to internal networks cannot publish to the host. The entries were dead config
   implying an exposure that did not exist; removed and documented.
4. **Admin and ops UIs could never have been reachable** for the same reason — they were on
   internal networks only. They are now also on `edge`, and Temporal UI was confirmed
   serving on `127.0.0.1:8233`.
5. **`--profile ui` alone was an invalid Compose project** (`web` depends on `api` in
   `core`). `up-ui` and `up-admin` now enable both profiles.
6. **numba could not write its JIT cache** as the unprivileged user, failing audio
   extraction on first use. Fixed with `NUMBA_CACHE_DIR`.
7. **Every code change forced a full dependency reinstall** because source was copied
   before `pip install`. Restructured; dependency list is now derived from
   `pyproject.toml` so it cannot drift.
8. **`mp2.sh restore` could not find a relative dump path**, and `mp2.sh check` could not
   re-invoke itself, both because the script `cd`s on startup.

## Known deviations from the brief

1. **No NVIDIA GPU.** The brief's hardware profile (FX-8300, GTX 1070) does not match
   DEV-01 (i7-4770, AMD RX 580). There is no CUDA path. The `gpu` profile is defined but
   unusable here, and everything runs CPU-only. Not a deviation from the architecture —
   the GPU work is still separable.
2. **The generative local path now works, but is not viable at corpus scale here.**
   Qwen2.5-1.5B and Qwen2.5-7B (both Apache-2.0, Q4_K_M) are installed and exercised end to
   end. Grammar-constrained decoding makes schema validity a property of the runtime. But
   per-scene cost is 30 s (1.5B) to 117 s (7B) on this CPU, which is ~11 h to ~43 h per
   feature and 23 to 89 days for a 50-work corpus. See BENCHMARKS.md for the three ways out
   (be selective, change granularity, or move the work).
3. **sentence-transformers is not installed.** It pulls PyTorch (~2.5 GB). The embedding
   adapter is declared in the registry as unavailable, and no embeddings are produced.
4. **Historical migrations have redundant natural-key constraints.** Revision 0001
   retains the original unnamed constraints and 0002 adds named counterparts. This is
   preserved for parity with installed databases; deduplicating them is a separate
   migration, not an unrecorded change to live data.
5. **OpenTelemetry is implemented but the `ops` backend is still unexercised.** The API,
   worker and gateway are instrumented (FastAPI, SQLAlchemy, httpx, plus a span per
   activity) and emit OTLP over HTTP. It is **off by default**: with no
   `OTEL_EXPORTER_OTLP_ENDPOINT` the whole path is a no-op, which is asserted by tests.
   What has *not* been done is standing up the `ops` profile and confirming spans arrive in
   Prometheus/Grafana end to end.
6. **Line-ending hazard.** Editing files from Windows can introduce CRLF, which breaks
   shell scripts. `.gitattributes` normalizes on commit; the repo was normalized to LF.

## Not implemented (deliberately out of scope for M0–M4)

- Genome calculation, psychometric mapping (Big Five / MBTI / Enneagram), projection design.
- Viewer profiles, state/context capture, recommendation logic — tables exist, no logic.
- The 50-work gold corpus. **No corpus ingestion has been performed or automated.**
- Any paid or external model processing.
- Authentication, authorization, TLS, audit logging, secret management (SECURITY.md).
- `ops` remains unverified and `gpu` is not usable on this host. `llm`, `ui` and
  `admin` have been exercised; only `core` and `llm` were running at this checkpoint.

## Immediate next steps

1. Commit the reviewed, deployed reliability batch after final source hygiene checks.
2. Investigate the unattributed WSL `*:80` listener as a host concern; it is not an MP2
   listener and must not be treated as part of this stack's exposure.
3. Keep fault injection synthetic. Do not start M5, ingest a corpus, or enable external
   model processing.
