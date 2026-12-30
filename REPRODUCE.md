# Repeat the local verification

Run from a clean source folder on Windows. Use new output paths beside it. The release inventory intentionally rejects runtime files in the source directory. The fast Python suite needs only the standard library. The external checks below are separate and optional. No step requires AWS, a hosted model or an existing database login.

## Baseline and application

```powershell
python -I -B -S verify.py
node dashboard_test.js
python -I -B -S desk.py --open
```

The demo serves a synthetic SQLite database, discards its temporary log on exit and uses no configured database connection. Stop with Ctrl+C. The runner hides application configuration and rejects Python sockets and subprocess launches during the offline suite. The opt-in suites below run outside it.

## Official 2026 data

```powershell
python -I -B -S annual.py ../annual.csv ../annual-build --fetch
python -I -B -S annual_check.py ../annual.csv ../annual-build
python -I -B -S followup.py ../annual.csv
python -I -B -S desk.py --annual-dir ../annual-build --open
```

The first command explicitly downloads the pinned annual public CSV. If the exact input is already local, omit `--fetch`. A different upstream edition is rejected. Keep the original separately. Add `--only 2026-01-07` with a fresh output directory to limit the database to one slice. The input audit still covers the year. Use the second command against a full build only. The original JSON page can be passed as a third argument to the checker when separately available.

The [writer](annual.py) stages a database, exception file, weekly inventory and receipt under the target parent, then renames the finished directory. It assumes a local filesystem with hard-link support for the optional download. All content stays local. Observation on December 30, 2026 is tied to these exact bytes. A later run records a fresh build timestamp.

## Real PostgreSQL

Use a disposable working directory with a dedicated Python environment. The tested [EDB Windows 18.7-4 x64 distribution](https://get.enterprisedb.com/postgresql/postgresql-18.7-4-windows-x64-binaries.zip) matched its [published digest](https://get.enterprisedb.com/postgresql/postgresql-18.7-4-windows-x64-binaries.zip.sha256) of `c9bf7cec5fc3943bd89a3212db22d23394b1b14fa021432395bd1cbd05e77347`. Unpack bin, lib and share together. With psycopg and psycopg-binary 3.3.11 in the isolated environment, run the following from the clean source folder, substituting the binary directory.

```powershell
python -I -B pg_check.py --bin ../pgsql/bin --sample ../annual-build/snapshot.sqlite
```

The [harness](pg_check.py) accepts no existing connection string. It creates an isolated temporary cluster with two ephemeral accounts, checks the listener and role restrictions, runs tests, verifies the import and removes its own cluster. The optional annual input can take several minutes. Test credentials never belong in a command or report.

## Browser and accessibility

The test used Python Playwright 1.66.1 with Chromium 159.0.8154.6 and axe-core 4.14.1. Supply the local browser executable and the verified `axe.min.js` file extracted from the [npm archive](https://registry.npmjs.org/axe-core/-/axe-core-4.14.1.tgz). The script checks its SHA-256 before injecting it. Use a new report directory.

```powershell
python -I -B browser_check.py --chromium ../browser/chrome.exe --axe ../axe.min.js --output ../qa --annual-dir ../annual-build
```

Omit `--annual-dir` for synthetic checks alone. The test uses a temporary browser context with requests restricted to its own loopback routes. Retain QA screenshots privately. Automated checks do not replace screen-reader or device testing.

## Optional local model

The [Qwen file](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/tree/9217f5db79a29953eb74d5343926648285ec7e67) is `qwen2.5-0.5b-instruct-q4_k_m.gguf`. The [llama.cpp b13842 CPU package](https://github.com/ggml-org/llama.cpp/releases/tag/b13842) used the Windows x64 archive SHA-256 `a6c9d4ab72451987e386e99ea1c44e8770eff8ae1593cbfd57e2b52ec0691a01`. Keep the matched DLLs together with the executable. Only the runner and model pins in [model_check.py](model_check.py) are accepted. No model or third-party executable ships in this package.

```powershell
python -I -B -S model_check.py ../llama/llama-completion.exe ../qwen.gguf ../fresh-results.json
python -I -B -S blind_review.py ../blank-review.md
```

The runner uses offline CPU inference, one fresh process per example, six threads, a 2,048-token context and seed 20261230. The prompt and generation options are stored in [the result file](model-results.json). Repeated local results alone cannot guarantee cross-hardware reproducibility. Keep the blank form separate from the answer key and reports.
