# Can a reviewer keep working if the next file is damaged?

Yes, in the local test. January 14 still showed 2.40 per unit after a damaged successor failed validation. Restoring the January 7 file caused January 14 to show stale evidence. The reviewer should hold the cost until a dated source supports it.

This optional panel runs locally with the original lookup rules and a separate version catalog. **Scheduled refresh starts off.** There is no polling service, installed task, active cloud schedule or automatic discovery. The [private AWS trial](AWS-TRIAL.md) tested lookups only.

## Three-minute walkthrough

From this folder, use Python 3.10, 3.14 or 3.15.

```sh
python -I -B -S demo_refresh.py
```

1. Check that the schedule is off. Choose **Refresh now**, then **Check reference**. The January 7 fictional example shows 2.10 per EA. Three rows qualified. One cost took effect too late. The age warning is expected for old examples.
2. Press Enter in the terminal to stage a successor. Refresh again and set both dates to January 14, 2026. The candidate changes to 2.40. Set only the knowledge date back to January 7. The later file disappears from the decision.
3. Restore both dates to January 14. Press Enter in the terminal to stage a damaged input, then refresh. Find the failure in the activity list and confirm 2.40 remains available on a fresh lookup. Restore the January 7 version from the history and repeat. The lookup must withhold a value.
4. Press Enter in the terminal to stop the service and discard this temporary demonstration. It makes no payment or clinical decision.

For a persistent exercise, start the panel with the second command. In another terminal, use the third command to replace only the fictional input, then refresh in the panel. Stop the panel with Ctrl+C.

```sh
python -I -B -S refresh_demo.py ../fictional-inbox 1
python -I -B -S batch.py ../fictional-store ../fictional-inbox/manifest.json serve --open
python -I -B -S refresh_demo.py ../fictional-inbox 2
```

## Reproduce the public file check

Put a verified copy of the [December 30 CSV](https://download.medicaid.gov/data/nadac-national-average-drug-acquisition-cost-12-30-2026.csv) in a private sibling folder as `cms-inbox/release.csv`. Copy [edition-2026.json](edition-2026.json) beside it as `manifest.json`. Use a local filesystem supporting SQLite transactions, hard links and directory rename.

```sh
python -I -B -S batch.py ../cms-store ../cms-inbox/manifest.json --cms refresh
python -I -B -S batch.py ../cms-store ../cms-inbox/manifest.json --cms status
python -I -B -S check_batch_annual.py ../cms-store
python -I -B -S batch.py ../cms-store ../cms-inbox/manifest.json --cms serve --open
```

The [intake adapter](batch_source.py) defaults to local files. Only CLI commands `refresh --fetch-approved` and `tick --fetch-approved` in CMS mode can request the reviewed URL. They use direct HTTPS, no credentials, no redirects and bounded reads. For a repeated remote pin, the worker revalidates retained files without another download. Local replays also check incoming bytes. The browser cannot change the input path or enable network access.

The frozen file contained 1,570,044 rows across 52 dates. The importer indexed 1,569,830 and held 214. An [independent CSV reader](annual_check.py) checked all positions and amounts. Each of 52 earlier cutoffs excluded the file and 52 next-day probes were stale. A second import left the active version unchanged. File pins and weekly counts came from the earlier RC3 reconciliation. The live download option was exercised against HTTP doubles only. No newer release was retrieved.

## Approving the next file

CMS describes [weekly NADAC updates](https://www.medicaid.gov/medicaid/nadac). Check the [catalog record](https://data.medicaid.gov/api/1/metastore/schemas/dataset/items/fbb83258-11c7-47f5-8b18-5f8e79f7e704) and [field dictionary](https://data.medicaid.gov/api/1/metastore/schemas/data-dictionary/items/de58d5ec-4515-494e-ae3f-620200f72989) for the edition in hand. The adapter accepts the catalog's 12-column CSV format. It rejects the original paginated sample.

| Intake field | Required evidence |
| --- | --- |
| kind, resource_id, uri | Use cms, the catalog dataset UUID and exact dated CSV URL on download.medicaid.gov. The date must match the newest snapshot. |
| sha256, bytes | Record the file digest and byte size after independently checking the release. Treat changed bytes as a new review. |
| weeks, rows | Expected raw counts per ISO snapshot date including holds, and total. Check against the intended calendar and an independent count. A checksum alone cannot prove coverage. |
| observed_on | First documented day these exact bytes were available. New CMS input must be verified on the current UTC date. The frozen example retains its original observation. |
| published_on | Edition publication date only if substantiated, otherwise null. Neither a server modification time nor a price effective date proves publication. Weekly publication stays unknown. |

The service date selects the snapshot. The knowledge date limits eligible releases by observation. The effective date applies to the individual cost. A future effective date goes to held.csv with its physical record number. A broken schema, missing week, competing or duplicate code, invalid date, bad price or unexpected unit stops promotion. Only EA, GM and ML are supported. All batch matches remain candidates for review even when the file reconciles.

Corrections require a strictly later observation day. Successors must cover prior weeks and keep the series identifier. Use a separate store for another calendar series. A 14-day freshness warning allows two weekly cycles. This threshold has no empirical calibration. New CMS files beyond that age are refused. Historical questions still use the date rules. Caps of 512 MiB, five million rows, 53 weeks and 200,000 records per week are local resource limits.

## Scheduling and recovery

Manual refresh works while scheduling is off. Enabling the switch permits an external `tick` command to check for a due refresh. The interval is 1–168 hours, initially 24. Enabling sets the first eligible check one interval ahead. A disabled or early tick records a skip before opening intake or making a network request. Each attempted run, including a manual refresh or failure, advances the next due time if enabled. **Run due check** uses the same gate. No task is registered.

```sh
python -I -B -S batch.py ../cms-store ../cms-inbox/manifest.json --cms tick
python -I -B -S batch.py ../cms-store ../cms-inbox/manifest.json --cms configure off
```

The [panel](batch_admin.py) binds to loopback on a random port. It checks host, browser origin, payload shape and a process-specific control nonce. The analyst header is accepted only for lookup. Any local process able to open the panel could act as its operator. Use a private operating-system account and directory. Never expose this single-user demo on a network.

The [writer](batch_refresh.py) serializes refreshes through SQLite. It stages the raw CSV, manifest, weekly index, holds and database. It reconciles rows and checks hashes before switching the active pointer and logging the result in one transaction. Until commit, readers use the previous version. The catalog retains times, digests, outcomes and settings. The panel shows the latest 30 events. The application never overwrites an edition. An operator with filesystem access could alter the catalog and files, so keep separate trusted backups.

On failure, check the latest event and compare the manifest with the source. To restore a verified ancestor, confirm its full digest. Rollback disables scheduled checks and keeps withdrawn artifacts outside the active history. A withdrawn hash cannot silently return. A crash after directory rename can leave an unreferenced folder. Preserve it for investigation and reconcile it against the catalog before reclaiming space. Back up the entire store with the service stopped. There is no automatic purge.

## A possible cloud design

[EventBridge Scheduler](https://docs.aws.amazon.com/scheduler/latest/UserGuide/managing-schedule-state.html) would start disabled. An authenticated operator would configure it and a separate application switch. A trigger would have to pass both controls. No scheduler was deployed.

```text
Approved file and inventory
           |
Manual request or due check
           |
     Private staging ---- failed validation ---> log, retain previous version
           |
Counts, holds and digest check
           |
Immutable version + atomic selection -----> dated read-only lookup
           |
     History and recovery
```

| Proposed identity | Limit |
| --- | --- |
| Operator | Approve an inventory and request a run or rollback. No writes to released objects. |
| Scheduler | Invoke one designated worker only. No data or role-management access. |
| Import worker | Read approved inputs, write to private staging and append sanitized logs. No publication or delete rights. |
| Promoter | Verify outputs and conditionally update a version pointer. Reject stale concurrent writes. |
| Lookup | Read only approved immutable versions. No scheduling or write permission. |

The trial's 50 MiB handler limit is below the size of the full-year SQLite database. Test a different storage path before any live use, such as partitioned weekly artifacts with a version catalog or a managed database. Verify authentication, storage scale, concurrency, tracing, retries and cost separately.

## Replication checks

```sh
python -I -B -S verify.py
python -I -B -S check_batch_admin.py
node dashboard_test.js
```

The first command covers failures after rename, audit failure, date conflicts, corruption, rollback and a scheduled run with a controlled clock. The second uses real loopback HTTP with a test double for the store. For the actual browser and store, run `python -I -B check_refresh_browser.py ../qa PATH_TO_AXE_JS [CHROMIUM_EXECUTABLE]` with Playwright and Chromium available. The exercise used Playwright 1.66.1, Chromium 159.0.8154.6 and axe-core 4.14.1. Both 1,360- and 390-pixel layouts passed 27 checks each. No violations or incomplete results appeared under tested axe tags in the imported view or restore dialog. Physical devices and assistive technology remain unverified.
