# Query profile

A query profile says where the time of one execution of one query went: phases, stages, operators, workers, storage and
cache. The format, `ldbench.query_profile/v1`, is the same for every engine. The schema is
[`query_profile.schema.yaml`](../src/ldbench/query_profile.schema.yaml); `queryprofile.check()` tests a document
against it and also tests the numbers ([below](#reading-it)).

The format can grow within `v1`: new fields that can be null, and new kinds. Published profiles stay valid, because
`queryprofile.read()` adds the fields they do not have as null.

## Getting one

[Profile mode](how-to.md#profiling-a-change-profile-mode) records them. After the timed runs it starts a fresh cluster per
configuration, takes the CPU profile, and then runs every query once more to profile it, after as many warmups as the
timed runs have. The timed numbers do not change. Files:

- `profiles/<configuration>/queries/<query>.json.gz` in the run's directory, one document each. The site has the same
  documents without compression, `runs/<run_id>/profiles/<configuration>/queries/<query>.json`, so a page loads only the
  one it shows. That is one file per query and configuration, e.g. 396 for TPC-DS with 4 configurations; a site on the
  free Workers plan takes 20,000 files.
- `profile.<configuration>.query_profiles` in `result.json` (`profile.json` on the site) lists them:
  `{"format": ..., "queries": {"q01": {"file": "queries/q01.json.gz", "bytes": 5120}}}`, or `{"error": ...}` for a query
  without one. `file` is relative to the configuration's `dir`. Until profiling is done, `result.json` has
  `"profile_pending": true` instead. `ldbench publish` then warns and publishes the measurements without profiles.
  In the same way `"storage_requests_pending": true` says that the requests were to be counted and are not there yet.

## Reading it

- **Null means not reported**, 0 means measured and zero. `not_reported` lists the fields the engine never filled in.
- There are four kinds of time. **Wall time** passes on a clock. **Scheduled time** is spent on a thread, **CPU time** is
  the part of it that used a processor, **blocked time** is spent waiting without a thread. Only the first is what a user
  waits for. The others are sums over many parallel units and can be far more than wall time.
- What adds up: `phases_ms` to `wall_ms`; in every `time`, queued, scheduled, blocked and unaccounted time to `total_ms`;
  tasks to their stage and stages to the statement. What is missing is in `unaccounted`, never hidden.
- What does not: CPU time is inside scheduled time. Read time is inside scheduled time, too. Stages and planning steps
  overlap. Operators of one unit can be blocked at the same moment, so their blocked times must not be added up.
- `check()` tests these sums where both sides are reported and nothing was cut: phases, the parts of every `time`, tasks
  per stage, stages and workers per statement (to 1% and 1 ms, because engines round). It also refuses more CPU than
  scheduled time (beyond 10% and 5 ms), an `unaccounted` far below zero (strictly for the statement, only gross errors for stages, workers and tasks), more bytes from the cache than were read, and an
  `io.storage_bytes` that is not the sum of the `GET` requests the engine counted. It does **not** test the numbers of
  operators and exchanges against their stage, nor `storage` of the proxy against `io`.
- Large plans are cut: at most 300 stages, 3,000 operators (the most expensive ones, with all above them), 2,000 exchanges,
  50 tasks per stage and 2 MiB as JSON. `cut` says what is missing. Totals are made before cutting. Names longer than
  their limit are shortened.

## Findings

The site shows what stands out in a profile. The rules only read the common format, so every engine gets
them; they and their thresholds are in [`findings.py`](../src/ldbench/findings.py). They are computed when the site is
built and are not part of the document, so a better rule also reaches old results. They are next to the file in
`profile.json`, as `findings`: the text, the time behind it, and the fields it was made from with their values.

| rule | says |
|---|---|
| `phase`, `planning` | a phase other than running took a large part of the wall time, or the engine does not say what happened |
| `expensive_operator` | one operator used at least 40% of the scheduled time |
| `reading`, `off_cpu` | much of the scheduled time was in read calls, or was not CPU time |
| `scan_waited` | a scan was blocked for a large part of its stage |
| `task_skew` | the slowest task of a stage took at least 1.75 times the average |
| `exchange` | sending and receiving between stages took much of the scheduled time |
| `spill`, `failed_tasks` | data was spilled to disk; tasks failed |
| `join_growth`, `estimate` | a join returned 10 times its input; a scan or join returned 10 times more or fewer rows than expected |
| `low_selectivity`, `little_per_file`, `delete_files` | a scan kept at most 1% of many rows, read little from each of many files, or had to apply many delete files |
| `cache_missed` | the file system cache was in use, but at least half of the bytes came from storage |
| `small_requests`, `storage_pushback` | many small data requests; requests that were throttled or repeated |

The order is by time. Failed tasks and spill are serious, so they rank at least like a phase with 20% of the wall time.
`off_cpu` holds for most statements and points to no place in the plan, so it comes last. A phase or work of less than
50 ms is not worth a finding; `cache_missed` goes by bytes, because read times can leave out the loading. `time.what` says whose time it is when that is more or less than what the text is about, e.g. the whole operator.

A rule states what was measured and names no cause the profile does not show. It is silent when a field it needs is null.
Findings overlap: never add up their times. A rule without a finding does not mean that all is well.

## What is left out

Profiles are published. They hold names of tables and columns, but no SQL text, no predicates or constants, no values of the
data (such as dynamic filters or column statistics), no users, session properties, host names, addresses or storage
locations, and no catalog or schema name. Workers are called `w1`, `w2`, ... A query that cannot be profiled is recorded with
the kind of the error, not with the engine's message.

Text that does not look like a name does not get in: ids are refused, names of tables and columns and query ids are left
out, operator names are cut to the first word and versions to the number. `extra` takes only numbers. It cannot know what a name means: an engine must not put
anything else there.

## Trino

The profile comes from the query info of the web UI (`/v1/query/{id}`), which Trino keeps for every query, so
nothing is switched on. On an existing cluster the user needs the right to see the query. Checked with Trino 405, 470, 480
and 484. A unit of work is a driver.

| field | from |
|---|---|
| `phases_ms` | Trino's query states. `analysis` runs during `queuedTime`, `resourceWaitingTime` and `dispatchingTime`, so it is subtracted from them to get `queued`. `running` is the rest of `elapsedTime`. `starting` is part of `running` before Trino reported it (it does in 470, not in 440). Trino has one number for committing and for the client fetching the last rows: it is `result` for a statement that only reads, else `finishing`. |
| `time` | Trino rounds scheduled, CPU and blocked time to three digits, so `unaccounted_ms` can be off by that. |
| `operators[].parent` | Position in the pipeline; a pipeline that does not leave the stage feeds the operator with the same plan node in another pipeline (local exchange, join). |
| `operators[].time.blocked_on` | Follows from the kind of operator. Trino does not record the reason. |
| `exchanges[].from_worker` | Only when the sending stages ran on one worker; the final query info no longer says who sent what. |
| `operators[].estimated_rows_out` | Not for partial and intermediate steps, and not for a join with a `LookupOuter`, which shares its rows with the `LookupJoin`. |
| `scan.io` cache fields | Since 484. Its two caches count differently, and the metrics do not say which one it was. In-memory cache (by default on the coordinator, only for files up to 8 MB): `cache_read_bytes` includes what was just loaded, and `read_ms` does not include the loading. `storage_bytes` is null when the two would give different numbers, and `cache_read_bytes` when Trino counted more than the input, e.g. after a `LIMIT`. A scan that reads through a cold Alluxio cache therefore often has no `storage_bytes`; use `cache_loaded_bytes`. In a table that mixes Avro with Parquet or ORC files, `storage_bytes` can be a few percent off, and wrong with a warm Alluxio cache, because Trino reports no cache numbers for Avro. Bytes of Iceberg delete files are not counted. |
| `scan.files`, `manifests`, `delete_files`, `planning_ms` | Iceberg's scan report, since 476. |
| `timeline` | Since 481, in steps of at least a second. Not useful for shorter queries. |
| `storage`, `scan.row_groups` | Not reported. The storage proxy can count the requests. |
| `extra.trino` | `states_ms`: the query states as Trino reports them. `dynamic_filters`: how many there were, how many were completed, and how long collecting them took (`collection_ms`). |

## Another engine

Name the capability `query_profile` and give the session a method `query_profile(sql)`: it runs the statement with the
engine's profiling on and returns the part of the document the engine knows. `queryprofile.finish()` adds the rest: nulls,
`not_reported`, the unaccounted parts, `cut`. An engine in one process has one stage, no `workers` and no `exchanges`.
`ldbench engines check <name>` tests it.

Requests to the storage can be counted from outside the engine. `queryprofile.add_storage(document, section)` puts such a
section into a profile. The site does it when a run has both profiles and requests counted by the
[storage proxy](how-to.md#storage-requests-and-simulated-latency). For a query with several statements it takes those of
the profiled one; when the run only has their sum, `storage` stays null.

## Fields

<!-- fields: generated by scripts/make_docs.py -->

### The document

| field | unit or type | meaning |
|---|---|---|
| `format` | `ldbench.query_profile/v1` | Name and version of this format. Fields that can be null and new kinds may be added to a version; any other change gets a new one. |
| `engine` | object | What ran the statement. |
| `engine.name` | text | Engine name of the run config, e.g. `trino`. |
| `engine.version` | text | Version the engine reports. Only its number when it has other characters than letters, digits, space and `._+-()`, null without one. |
| `query_id` | text | The engine's own id of this execution. Null when it has other characters than letters, digits, space and `._+-()`. |
| `statement` | object | Which statement of the query this is. A benchmark query can have several (`CREATE VIEW`, `SELECT`, `DROP VIEW`); the profile is of the `SELECT` that took the longest. |
| `statement.index` | number | Position in the query file, from 1. |
| `statement.count` | number | Statements in the query file. |
| `wall_ms` | ms | **Wall time** the client measured, from sending the statement until the last row was read. |
| `engine_ms` | ms | **Wall time** the engine measured, from accepting the statement until it was done. |
| `phases_ms` | object | **Wall time**, split into phases that follow each other. They add up to `wall_ms`. |
| `phases_ms.queued` | ms | Accepted, but neither analyzed nor planned yet: waiting in a queue, for a slot or for workers. |
| `phases_ms.analysis` | ms | Parsing and resolving names and types. |
| `phases_ms.planning` | ms | Making and optimizing the plan. Includes analysis when `analysis` is null and the engine has only one number. |
| `phases_ms.starting` | ms | Scheduling the first tasks. Part of `running` when null. |
| `phases_ms.running` | ms | Tasks run. Rows can already go to the client. |
| `phases_ms.finishing` | ms | Work after the last task, e.g. committing a write. Part of `result` when only that is reported. |
| `phases_ms.result` | ms | The tasks are done and the client still fetches rows. Part of `finishing` when only that is reported. |
| `phases_ms.client` | ms | `wall_ms - engine_ms`: outside the engine, before it accepted the statement and after it was done. |
| `phases_ms.unaccounted` | ms | `wall_ms` minus all phases above. Also holds phases that are null. Slightly negative when the engine rounds its numbers; more than 5% of `wall_ms` and 50 ms below zero is refused. |
| `planning` | object | Inside the planning phase. |
| `planning.cpu_ms` | ms | **CPU time** of planning. |
| `planning.steps` | list | Optimizer rules or steps the engine names, the slowest first. Engines report only some, and steps can contain each other: never add them up. |
| `planning.steps[].name` | text | Name of the rule or step. |
| `planning.steps[].ms` | ms | **Wall time** over all calls. |
| `planning.steps[].calls` | number | How often it ran. |
| `time` | [time](#time-of-parallel-work) | Work of the whole statement: the sum of `stages[].time`. |
| `rows_out` | number | Rows returned to the client. |
| `memory` | object | Peak memory of the statement over all workers at one moment. |
| `memory.peak_user_bytes` | bytes | What the operators asked for (hash tables, sort buffers). |
| `memory.peak_total_bytes` | bytes | Including the engine's own buffers. |
| `spilled_bytes` | bytes | Written to local disk because memory was short. |
| `io` | [io](#reading-and-writing) | Table data read and written, as the engine counts it. |
| `storage` | object | Requests to the object storage. Null: nobody counted them. |
| `storage.source` | `engine`, `proxy` | Who counted: `engine` (this execution) or `proxy` (the storage proxy, in another execution of the same query after the same warmups, so its numbers can differ from `io`). |
| `storage.requests` | list | One entry per operation and purpose. Empty: measured, and there was none. |
| `storage.requests[].op` | `GET`, `HEAD`, `LIST`, `PUT`, `POST`, `DELETE` | S3 operation: the HTTP method, with `LIST` for a listing. |
| `storage.requests[].purpose` | `table_metadata`, `manifest`, `footer`, `index`, `data`, `delete_file`, `write`, `other` | What it was for: `table_metadata` (Iceberg metadata JSON), `manifest` (manifests and manifest lists), `footer` (of data files), `index` (column, offset and bloom filter indexes), `data`, `delete_file` (delete files and deletion vectors), `write` (every request that changes something) or `other`. What the one who counts cannot tell apart is `data` or `other`. |
| `storage.requests[].count` | number | Requests, including retries. |
| `storage.requests[].bytes` | bytes | Bytes of the bodies, in the direction of the operation. |
| `storage.requests[].ms` | object | Duration of one request, from sending it to the last byte. |
| `storage.requests[].ms.p50` | ms | Median. |
| `storage.requests[].ms.p95` | ms | 95th percentile. |
| `storage.requests[].retries` | number | Requests that repeated an earlier one that failed. |
| `storage.requests[].throttled` | number | Answers that told the engine to slow down (429, 503). |
| `workers` | list | Totals per worker, over all tasks. Names are made up in every profile (`w1`, `w2`, ...), because real ones are host names; `w1` of two profiles need not be the same machine. |
| `workers[].id` | text | Name in this profile. |
| `workers[].tasks` | number | Tasks it ran. |
| `workers[].time` | [time](#time-of-parallel-work) | Work of its tasks. |
| `workers[].input_bytes` | bytes | Table data its tasks read, from storage or a cache. |
| `workers[].exchange_bytes_in` | bytes | Received from other tasks, also from its own. |
| `stages` | list | Parts of the plan that run as a unit, with data exchanged between them. An engine without stages has one. Empty when nothing was executed (e.g. `DROP TABLE`). |
| `stages[].id` | text | Id in this profile; the engine's own where it has one. |
| `stages[].inputs` | list | Stages whose output it reads. They can be missing from `stages` when `cut` says so. |
| `stages[].tasks` | number | Tasks it ran as, usually one per worker. |
| `stages[].failed_tasks` | number | Tasks that failed and were repeated or ended the query. |
| `stages[].start_ms` | ms | First task created, from when the engine accepted the statement. Uses the workers' clocks. |
| `stages[].end_ms` | ms | Last task ended, on the same scale. Stages overlap: never add up their durations. |
| `stages[].time` | [time](#time-of-parallel-work) | Work of its tasks. |
| `stages[].rows_in` | number | Rows it read from tables and received from other stages. |
| `stages[].rows_out` | number | Rows it produced. |
| `stages[].bytes_out` | bytes | Bytes it produced, once, also when they are sent to several workers. |
| `stages[].input_bytes` | bytes | Table data it read, from storage or a cache. |
| `stages[].peak_memory_bytes` | bytes | Peak user memory of its tasks together. |
| `stages[].spilled_bytes` | bytes | Spilled to local disk. |
| `stages[].task_list` | list | Its tasks, those with the most scheduled time first. Compare them to see skew. |
| `stages[].task_list[].worker` | text | Where it ran. |
| `stages[].task_list[].start_ms` | ms | Created, on the scale of the stage's `start_ms`. |
| `stages[].task_list[].end_ms` | ms | Ended. |
| `stages[].task_list[].time` | [time](#time-of-parallel-work) | Work of the task. |
| `stages[].task_list[].rows_in` | number | Rows it read and received. |
| `stages[].task_list[].rows_out` | number | Rows it produced. |
| `stages[].task_list[].input_bytes` | bytes | Table data it read, from storage or a cache. |
| `stages[].task_list[].exchange_bytes_in` | bytes | Received from other tasks (wire bytes). |
| `stages[].task_list[].peak_memory_bytes` | bytes | Peak user memory. |
| `stages[].task_list[].spilled_bytes` | bytes | Spilled to local disk. |
| `operators` | list | Operators of all stages, as a flat list that forms trees through `parent`. Mostly one tree per stage, but a stage can have several operators without a parent (in Trino: a right or full join and `MERGE`, where the rows without a match leave the stage on a path of their own). |
| `operators[].id` | text | Id in this profile, unique over all stages. |
| `operators[].stage` | text | Stage it runs in. |
| `operators[].parent` | text | Operator that takes its output, in the same stage. Null: its output leaves the stage, or the engine does not say. |
| `operators[].from_stages` | list | Stages it receives data from. Null: it does not read an exchange between stages. |
| `operators[].name` | text | The engine's name of the operator, without its arguments. Only the first word when it has other characters than letters, digits, space and `_$()-`. |
| `operators[].kind` | `scan`, `filter_project`, `join`, `join_build`, `aggregation`, `sort`, `top_n`, `window`, `limit`, `exchange_receive`, `exchange_send`, `local_exchange`, `write`, `output`, `other` | What it does, in words all engines share. `join` is the probe side when `join_build` is an operator of its own; `local_exchange` moves data between threads of one task; `output` hands the result to the client. |
| `operators[].plan_node` | text | Id of the plan node in the engine's plan text. Several operators can belong to one node. |
| `operators[].units` | number | Units that ran it. |
| `operators[].time` | object | Its share of the stage's time. Two operators of one unit can be blocked at the same moment, so blocked times must not be added up over operators. |
| `operators[].time.scheduled_ms` | ms | **Scheduled time** in this operator, summed over units. Adds up over operators to about the stage's; the rest is overhead between operators. |
| `operators[].time.cpu_ms` | ms | **CPU time**, part of `scheduled_ms`. |
| `operators[].time.blocked_ms` | ms | **Blocked time** while this operator could not continue. |
| `operators[].time.blocked_on` | `exchange`, `local_exchange`, `join_build`, `scan_input`, `output` | What an operator of this kind waits for: data of another `exchange` stage, of another thread of the task (`local_exchange`), a hash table (`join_build`), a piece of a table to read or an asynchronous read (`scan_input`), or a reader of its `output`. The time can include waiting for memory. Null: it was not blocked, or the cause is not known. |
| `operators[].time.tasks` | object | Scheduled time per task, to see skew. |
| `operators[].time.tasks.count` | number | Tasks that ran it. |
| `operators[].time.tasks.min_ms` | ms | The fastest task. |
| `operators[].time.tasks.median_ms` | ms | The median task. |
| `operators[].time.tasks.max_ms` | ms | The slowest task. |
| `operators[].time.tasks.max_worker` | text | Where the slowest one ran. |
| `operators[].rows_in` | number | Rows it got. |
| `operators[].rows_out` | number | Rows it produced. |
| `operators[].estimated_rows_out` | number | Rows the optimizer expected of the plan node. On the operator that produces all rows of the node only. Never on a step that works on a part of the data (partial aggregation, partial top N), where optimizers have no useful number. Null: no estimate, or this operator does not produce all rows of the node. |
| `operators[].bytes_in` | bytes | Bytes it got, in memory. |
| `operators[].bytes_out` | bytes | Bytes it produced, in memory. |
| `operators[].peak_memory_bytes` | bytes | Largest peak of one unit. Peaks of units need not be at the same moment. |
| `operators[].spilled_bytes` | bytes | Spilled to local disk. |
| `operators[].join` | object | Type and distribution of a join. Null: no join. |
| `operators[].join.type` | `inner`, `left`, `right`, `full`, `semi`, `cross`, `other` | Join type. |
| `operators[].join.distribution` | `partitioned`, `broadcast` | `partitioned`: both sides are split by key. `broadcast`: every worker gets the whole build side. |
| `operators[].keys` | list | Columns it joins, groups, sorts or partitions by: names only, never expressions or values. Names with other characters than letters, digits, `_` and `$` are left out. Null: none, or not known. |
| `operators[].scan` | object | What a table scan read. Null: no scan. |
| `operators[].scan.table` | text | Table name without catalog and schema. Null when it has other characters than letters, digits, `_`, `$` and `-`. |
| `operators[].scan.io` | [io](#reading-and-writing) | Its part of the statement's `io`. |
| `operators[].scan.planning_ms` | ms | **Wall time** of listing the files to read. Runs next to other work. |
| `operators[].scan.manifests` | [pruning](#pruning) | Iceberg data manifests. |
| `operators[].scan.files` | [pruning](#pruning) | Data files. |
| `operators[].scan.row_groups` | [pruning](#pruning) | Row groups of the files that were read. |
| `operators[].scan.delete_files` | object | Iceberg delete files that applied. |
| `operators[].scan.delete_files.position` | number | Position delete files. |
| `operators[].scan.delete_files.equality` | number | Equality delete files. |
| `operators[].scan.delete_files.deletion_vector` | number | Deletion vectors. |
| `exchanges` | list | Data sent between stages, per receiving worker and, where known, sending worker. Each byte is in one entry. |
| `exchanges[].from_stages` | list | Sending stage; several when the engine only counts them together (`UNION ALL`). |
| `exchanges[].to_stage` | text | Receiving stage. |
| `exchanges[].from_worker` | text | Sending worker. |
| `exchanges[].to_worker` | text | Receiving worker. The same as `from_worker`: the data stayed on that machine. |
| `exchanges[].rows` | number | Rows received. Data sent to every worker counts for each of them. |
| `exchanges[].wire_bytes` | bytes | Bytes received, serialized and possibly compressed. |
| `exchanges[].raw_bytes` | bytes | The same data in the receiver's memory. |
| `timeline` | object | Work over time, for engines that record it. |
| `timeline.start_ms` | ms | Start of the first bucket, from when the engine accepted the statement. Can be negative: buckets start at round times. |
| `timeline.bucket_ms` | ms | Length of a bucket. |
| `timeline.buckets` | number | Number of buckets. |
| `timeline.series` | list | One entry per stage. Sums over all workers. |
| `timeline.series[].stage` | text | Stage. |
| `timeline.series[].cpu_ms` | ms | **CPU time** used in each bucket. |
| `timeline.series[].scheduled_ms` | ms | **Scheduled time** in each bucket; includes the CPU time. |
| `cut` | list | What was left out because of the size limits. Empty: nothing. Totals were made before cutting. |
| `cut[].what` | text | The list, e.g. `operators` or `stages[].task_list`. |
| `cut[].kept` | number | Entries in this document. |
| `cut[].total` | number | Entries the engine reported. |
| `not_reported` | list | Fields that are null everywhere in this profile because the engine does not report them, e.g. `operators[].time.cpu_ms`. A field inside a null object is not listed, only the object. |
| `extra` | object | What one engine has and the format does not, under the engine's name: `extra.trino.…`. Only numbers, true, false and null, in objects and lists, because nobody checks what a text says. Readers that know the engine may show it; nothing may depend on it. |

### Time of parallel work

Time of parallel **units** (what an engine schedules on a thread: a driver, a task, a thread), summed. Many units run at once, so it can be far more than wall time, and must never be compared with or added to it. `total_ms = queued_ms + scheduled_ms + blocked_ms + unaccounted_ms`; `cpu_ms` is a part of `scheduled_ms`.

| field | unit or type | meaning |
|---|---|---|
| `units` | number | How many units ran, one after another or at once. |
| `total_ms` | ms | Lifetime of the units, from created to finished. |
| `queued_ms` | ms | Created, not started yet. |
| `scheduled_ms` | ms | **Scheduled time**: on a thread. The part that is not CPU time was spent waiting on the thread: a read that blocks it, garbage collection, or more threads than cores. |
| `cpu_ms` | ms | **CPU time**. Part of `scheduled_ms`. |
| `blocked_ms` | ms | **Blocked time**: not on a thread, waiting for data, memory or another operator. |
| `unaccounted_ms` | ms | `total_ms` minus queued, scheduled and blocked: ready to run but without a thread, and what the engine does not measure. Slightly negative when the engine rounds. Null: `total_ms` is null. |

### Reading and writing

| field | unit or type | meaning |
|---|---|---|
| `input_bytes` | bytes | Bytes of table data read, from storage or from the file system cache, as they are in the files (compressed). |
| `input_rows` | number | Rows read, before filters that the reader does not apply. |
| `read_ms` | ms | Time in read calls, summed over units. Part of the scheduled time of the scans; overlaps with their CPU time. |
| `cache_read_bytes` | bytes | Part of `input_bytes` that the file system cache delivered, never more. With some caches this includes what the cache had just loaded for the read, so it must not be added to `cache_loaded_bytes`. |
| `cache_loaded_bytes` | bytes | Read from storage to fill the cache. Can be more than was needed, because caches load whole files or pages. |
| `storage_bytes` | bytes | Bytes that came from storage for this statement. Null when the engine's numbers do not tell cache and storage apart, never a guess. When `storage.source` is `engine`, the bytes of its `GET` requests add up to it. |
| `written_bytes` | bytes | Bytes of table data written. |
| `written_rows` | number | Rows written. |

### Pruning

| field | unit or type | meaning |
|---|---|---|
| `total` | number | In the snapshot that was read. |
| `read` | number | Not skipped. |
