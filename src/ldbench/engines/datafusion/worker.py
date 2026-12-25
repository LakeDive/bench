"""What runs in the DataFusion process: the part of DataFusion in engines/_worker.py, which loads this file.
It imports only the standard library and the packages of the build.

The sessions of a schema share one SessionContext: the CPUs, the memory pool, the cache of Parquet footers and
the tables, which its first session registers. DataFusion reads the Parquet files itself and knows nothing of
Iceberg."""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import os
import threading
import time

# Some operators do not give their thread back while they have work. With one thread per CPU, DataFusion's
# default, a single such statement would stop those of all other sessions until it is done.
THREADS_PER_CPU = 2
IDLE_S = 1.0           # a cancelled statement has this long to really end
IDLE_CHECK_S = 0.05
IDLE_SHARE = 0.1       # of one CPU during a check: below that nothing runs


class StillRunning(RuntimeError):
    """DataFusion stops at the next batch, and some operators do not get there: a join that has much output
    for one batch goes on without anybody who waits for it. Only the end of the process stops it."""

    end_process = "a cancelled statement went on"


class Type:
    """An Arrow type as _worker.encode reads it."""

    def __init__(self, arrow) -> None:
        import pyarrow.types as t

        lists = (t.is_list, t.is_large_list, t.is_fixed_size_list)
        self.id = ("struct" if t.is_struct(arrow) else "map" if t.is_map(arrow) else
                   "list" if any(f(arrow) for f in lists) else None)
        inner = {"struct": lambda: list(arrow), "map": lambda: [arrow.key_field, arrow.item_field],
                 "list": lambda: [arrow.value_field], None: list}[self.id]()
        self.children = [(f.name, Type(f.type)) for f in inner]


def interval(cell):
    """A calendar interval: a time span, or `<years>-<months>`, or both as text."""
    if cell is None:
        return None
    months, days, nanos = cell
    if not months:
        return dt.timedelta(days=days, microseconds=nanos / 1000)
    text = f"{'-' if months < 0 else ''}{abs(months) // 12}-{abs(months) % 12}"
    return f"{text} {dt.timedelta(days=days, microseconds=nanos / 1000)}" if days or nanos else text


def values(batch) -> list[tuple]:
    import pyarrow.types as t

    columns = [c.to_pylist(maps_as_pydicts="strict") for c in batch.columns]
    return list(zip(*([interval(x) for x in cells] if t.is_interval(c.type) else cells
                      for c, cells in zip(batch.columns, columns))))


def measured(node) -> dict:
    """What an operator reports: numbers, summed over its partitions."""
    metrics = node.metrics()
    values = [x for x in metrics.metrics() if isinstance(x.value, int)] if metrics else []
    sums: dict = {}
    for x in values:
        sums[x.name] = sums.get(x.name, 0) + x.value
    partitions = {x.partition for x in values if x.partition is not None}
    return {"metrics": sums, "partitions": len(partitions) or None}


def spill_limit(request: dict) -> str | None:
    return f"{request['spill_limit'] // 1024}K" if request.get("spill_limit") else None


class Worker:
    def __init__(self, sessions) -> None:
        self.sessions = sessions
        self.request: dict = {}
        self.secrets: set[str] = set()
        self.contexts: dict = {}         # schema -> SessionContext
        self.lock = threading.Lock()
        self.running = 0                 # statements

    def start(self, m: dict) -> dict:
        os.environ["TOKIO_WORKER_THREADS"] = str(THREADS_PER_CPU * len(os.sched_getaffinity(0)))
        import datafusion

        self.request = m
        if m.get("storage"):
            self._hide(m["storage"])
        settings = {r["name"]: r["value"] for r in self.context(None).sql(
            "SELECT name, value FROM information_schema.df_settings").to_pylist()}
        # what is not a setting of DataFusion, but was chosen here
        chosen = {"fair_spill_pool": str(m.get("pool")), "max_temp_directory_size": spill_limit(m),
                  "TOKIO_WORKER_THREADS": os.environ["TOKIO_WORKER_THREADS"]}
        return {"version": datafusion.__version__,
                "settings": {k: settings.get(k) for k in m.get("report") or []} | chosen}

    def _hide(self, keys: dict) -> None:
        token = keys.get("session_token")
        self.secrets |= {x for x in (keys["secret_key"], token, token and keys["access_key"]) if x}

    def keys(self, m: dict) -> None:
        """A statement that runs keeps the store, and with it the keys, that it started with."""
        self._hide(m)
        with self.lock:
            self.request["storage"].update({k: m[k] for k in ("access_key", "secret_key", "session_token")})
            for schema, ctx in self.contexts.items():
                if schema:
                    self.connect(ctx)

    def context(self, schema: str | None):
        import datafusion as df

        with self.lock:
            if schema not in self.contexts:
                m = self.request
                config = df.SessionConfig(m.get("settings") or {}).with_information_schema(True)
                runtime = df.RuntimeEnvBuilder().with_disk_manager_specified(m["temp_directory"])
                if m.get("pool"):
                    runtime = runtime.with_fair_spill_pool(m["pool"])
                config = config.with_default_catalog_and_schema("iceberg", schema or "public")
                ctx = df.SessionContext(config, runtime)
                if limit := spill_limit(m):
                    ctx.sql(f"SET datafusion.runtime.max_temp_directory_size = '{limit}'")
                if schema:
                    self.register(ctx, schema)
                self.contexts[schema] = ctx
            return self.contexts[schema]

    def register(self, ctx, schema: str) -> None:
        import pyarrow as pa

        tables = self.request["tables"].get(schema)
        if tables is None:
            raise RuntimeError(f"the tables of the schema {schema} were not prepared")
        self.connect(ctx)
        for name, table in tables.items():
            if "files" in table:
                ctx.register_listing_table(name, table["files"], file_extension=".parquet")
            else:
                empty = pa.ipc.read_schema(pa.py_buffer(base64.b64decode(table["schema"])))
                ctx.register_record_batches(name, [[pa.RecordBatch.from_pylist([], empty)]])

    def connect(self, ctx) -> None:
        from datafusion.object_store import AmazonS3

        s = self.request["storage"]
        bucket = AmazonS3(
            s["bucket"], region=s["region"], access_key_id=s["access_key"], secret_access_key=s["secret_key"],
            session_token=s.get("session_token") or None, endpoint=s["s3_endpoint"] or None,
            allow_http=s["s3_endpoint"].startswith("http://"))
        ctx.register_object_store("s3://", bucket, s["bucket"])

    def open(self, m: dict) -> Session:
        return Session(self, self.context(m.get("schema")))

    def count(self, n: int) -> None:
        with self.lock:
            self.running += n

    def wait_until_idle(self) -> None:
        end = time.monotonic() + IDLE_S
        while time.monotonic() < end:
            cpu, at = time.process_time(), time.monotonic()
            time.sleep(IDLE_CHECK_S)
            if not self.running and time.process_time() - cpu < IDLE_SHARE * (time.monotonic() - at):
                return
        raise StillRunning


class Session:
    def __init__(self, worker: Worker, ctx) -> None:
        import datafusion

        self.worker, self.ctx = worker, ctx
        # only queries: nothing that writes, reads a file by its name or changes what the sessions share
        self.options = (datafusion.SQLOptions().with_allow_ddl(False).with_allow_dml(False)
                        .with_allow_statements(False))
        self.loop = asyncio.new_event_loop()
        self.task: asyncio.Task | None = None

    def close(self) -> dict:
        self.loop.close()
        return {"clean": True}

    def interrupt(self) -> None:
        if task := self.task:
            self.loop.call_soon_threadsafe(task.cancel)

    def read(self, stream, fetch: bool, client=None, kinds=()) -> tuple[int, list | None]:
        """`client`: on another machine (_worker.Rows), which gets the rows instead."""
        async def batches():
            count, rows = 0, [] if fetch and not client else None
            async for batch in stream:
                batch = batch.to_pyarrow()
                count += batch.num_rows
                if client and fetch:
                    client.values(values(batch), kinds)
                elif client:
                    client.arrow(batch)
                elif fetch:
                    rows += values(batch)
            if client:
                client.end()
            return count, rows

        self.task = self.loop.create_task(batches())
        try:
            return self.loop.run_until_complete(self.task)
        finally:
            self.task = None

    def execute(self, m: dict) -> dict:
        return self.run(m["sql"], m["fetch"], m.get("stream"))[0]

    def profile(self, m: dict) -> dict:
        answer, plan = self.run(m["sql"], False)
        return {k: answer[k] for k in ("wall_ms", "row_count", "stats")} | {"plan": self.tree(plan)}

    def tree(self, node) -> dict:
        inputs = [self.tree(n) for n in node.children()]
        return {"text": node.display().strip(), "inputs": inputs, **measured(node)}

    def run(self, sql: str, fetch: bool, client=None) -> tuple[dict, object]:
        self.worker.count(1)
        try:
            return self.measure(sql, fetch, client)
        except asyncio.CancelledError:
            pass   # what holds the stream is gone after this block
        except Exception as e:
            if "Resources exhausted" in str(e) and self.worker.sessions.alone() is None:
                e.error_kind = "rejected"   # the others have the memory
            raise
        finally:
            self.worker.count(-1)
        self.worker.wait_until_idle()
        raise RuntimeError("the statement was cancelled")

    def measure(self, sql: str, fetch: bool, client=None) -> tuple[dict, object]:
        """The answer, and the plan with what its operators measured."""
        alone = self.worker.sessions.alone()
        cpu, started = time.process_time(), time.perf_counter()
        frame = self.ctx.sql_with_options(sql, self.options)
        analyzed = time.perf_counter()
        stream = frame.execute_stream()
        planned = time.perf_counter()
        kinds = [Type(t) for t in frame.schema().types] if client else ()
        count, rows = self.read(stream, fetch, client, kinds)
        wall, cpu = time.perf_counter() - started, time.process_time() - cpu
        plan, schema = frame.execution_plan(), frame.schema()
        stats = {"analysis_ms": (analyzed - started) * 1000, "planning_ms": (planned - analyzed) * 1000,
                 **self.sums(plan)}
        if alone is not None and alone == self.worker.sessions.alone():
            stats["process_cpu_ms"] = cpu * 1000
        return {"wall_ms": wall * 1000, "columns": schema.names, "kinds": [Type(t) for t in schema.types],
                "row_count": count, "rows": rows, "stats": stats}, plan

    @staticmethod
    def sums(plan) -> dict:
        """What the operators report, with Trino's names; what no operator reports is left out, never 0. There
        is no cache of data, so what the scans read is what came from the storage."""
        out: dict = {}
        nodes = [plan]
        while nodes:
            node = nodes.pop()
            nodes += node.children()
            metrics = measured(node)["metrics"]
            for name, metric in (("physical_input_bytes", "bytes_scanned"),
                                 ("spilled_bytes", "spilled_bytes")):
                if metric in metrics:
                    out[name] = out.get(name, 0) + metrics[metric]
        return out

    def explain(self, m: dict) -> dict:
        return {"text": self.ctx.sql_with_options(m["sql"], self.options).execution_plan().display_indent()}
