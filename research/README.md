# ApplyFlow AI — Historical Research, Benchmarks & Datasets

This directory preserves the historical Stage 1 – Stage 2.7.2 local AI benchmarks, evaluation datasets,
security/regression suites, and the pre-integration `stage261_isolated_workspace/` snapshot **intact**
so every prior result remains reproducible without cluttering the project root.

No file in `backend/`, `frontend/`, or `stage28_staging/backend/` imports from this directory at runtime.

## Contents

### Benchmarks (`benchmark_stage*.py`, `build_stage252_holdout.py`)
- **Stage 1 / 2:** `benchmark_stage1_qwen25.py`, `benchmark_stage2_grounded.py`
- **Stage 2.1 – 2.4:** `benchmark_stage21.py`, `benchmark_stage22_comparison.py`, `benchmark_stage23.py`, `benchmark_stage24.py`
- **Stage 2.5 – 2.6:** `benchmark_stage25.py`, `benchmark_stage251.py`, `benchmark_stage252.py`, `benchmark_stage26_performance.py`, `build_stage252_holdout.py`

### Evaluation Datasets
- `stage25_dataset/` — Stage 2.5 / 2.5.1 locked evaluation dataset (`annotations.json`, `annotations_v251_j17_verified.json`, `resumes/`, `jobs/`, `build_dataset.py`).
- `stage252_holdout_dataset/` — Stage 2.5.2 independent holdout dataset (`holdout_annotations.json`, `resumes/`, `jobs/`).

### Historical Suites & Results
- Core AI prototype & evidence modules: `test_local_ai_pipeline.py`, `test_resume_evidence.py`, `test_skill_matching.py` and matching `*_suite.py` runners.
- Stage 2.1 – 2.5.2 suites: `test_stage2_grounded_suite.py`, `test_stage21_suite.py`, `test_stage23_suite.py`, `test_stage24_suite.py`, `test_stage25_suite.py`, `test_stage251_suite.py`, `test_stage252_suite.py`.
- Stage 2.6 – 2.7.2 security, adversarial, infra & integration suites: `test_stage26_*.py`, `test_stage261_*.py`, `test_stage262_*.py`, `test_stage263_*.py`, `test_stage264_*.py`, `test_stage265_*.py`, `test_stage27_*.py`, `test_stage272_*.py`.
- Saved result artifact: `stage263_security_results.json`.

### Historical Isolated Workspace Snapshot
- `stage261_isolated_workspace/` — Pre-Stage-2.8 isolated backend & hardened AI pipeline prototype (`ai_pipeline_hardened.py`), preserved because Stage 2.6.1–2.7.2 suites test directly against it.

## Running Historical Scripts
Run from inside `research/` so all relative imports and dataset paths resolve identically:

```powershell
cd research
python benchmark_stage252.py
```

*(Note: Stage 2.6.1–2.7.2 suites require the legacy `python-jose` environment rather than `stage28_staging`'s `PyJWT` venv.)*
