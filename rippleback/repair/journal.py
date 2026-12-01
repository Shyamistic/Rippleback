"""The call journal: what a containerised agent asked and what the gateway answered.

A scripted agent in the simulation is a Python `Program`, so repair can run it again. A container
has no such function. What repair needs from the original run is the same thing the sim's
`TaskBook` keeps: for each task its calls, each with the answer the agent saw and the seqs of its
`tool_call` and `tool_result` events. The ledger holds only hashes of results, so the gateway
keeps the answers itself. `CallJournal` records them as each call commits and writes a task's
calls to PostgreSQL when the task ends, so a gateway restart between the original run and the
repair loses nothing.

`JournalBook` is a `TaskBook` over the journal. A `TaskRun` loaded from it has no program: the
redo of a container task is served by `repair.containers`, which drives nothing and answers the
calls the restarted agent makes.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Any

import mcp_types as types
import psycopg

from rippleback.gateway.tasks import TaskRecord

from .runtime import CallRecord, Reply, TaskBook, TaskRun

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS public.rb_journal_tasks (
    task_id TEXT PRIMARY KEY, agent_id TEXT NOT NULL, role TEXT NOT NULL, epoch INT NOT NULL,
    config_version TEXT NOT NULL, redo_of TEXT
);
CREATE TABLE IF NOT EXISTS public.rb_journal_calls (
    task_id TEXT NOT NULL, idx INT NOT NULL, tool TEXT NOT NULL, arguments JSONB NOT NULL,
    reply JSONB NOT NULL, ok BOOLEAN NOT NULL, code TEXT, first_seq BIGINT NOT NULL,
    last_seq BIGINT NOT NULL, PRIMARY KEY (task_id, idx)
);
"""


async def no_program(session: Any) -> None:  # noqa: ANN401
    """The `program` of a task whose agent runs in a container: repair never calls it."""
    raise RuntimeError("a containerised task has no program; it is redone by serving its calls")


class CallJournal:
    """Calls by task, in memory while the task runs and in PostgreSQL after it ends."""

    def __init__(self, dsn: str | None = None) -> None:
        self._dsn = dsn
        self._runs: dict[str, TaskRun] = {}
        self._flushed: set[str] = set()
        if dsn is not None:
            with psycopg.connect(dsn, autocommit=True) as connection:
                connection.execute(SCHEMA)

    def record(
        self,
        task: TaskRecord,
        tool: str,
        arguments: Mapping[str, Any],
        result: types.CallToolResult,
        first_seq: int,
        last_seq: int,
    ) -> None:
        """Called by the gateway after each committed call (first and last seq of its group)."""
        run = self._runs.get(task.task_id)
        if run is None:
            run = self._runs[task.task_id] = TaskRun(
                task.task_id,
                task.agent_id,
                task.role,
                no_program,
                epoch=task.epoch,
                config_version=task.config_version,
            )
        run.calls.append(CallRecord(tool, dict(arguments), Reply.of(result), first_seq, last_seq))

    def end(self, task_id: str, redo_of: str | None = None) -> None:
        """The task ended: write its calls to PostgreSQL."""
        run = self._runs.get(task_id)
        if run is None or self._dsn is None or task_id in self._flushed:
            return
        run.redo_of = redo_of or run.redo_of
        try:
            with psycopg.connect(self._dsn, autocommit=False) as connection:
                connection.execute(
                    "INSERT INTO public.rb_journal_tasks VALUES (%s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT DO NOTHING",
                    (
                        run.task_id,
                        run.agent_id,
                        run.role,
                        run.epoch,
                        run.config_version,
                        run.redo_of,
                    ),
                )
                for index, call in enumerate(run.calls):
                    connection.execute(
                        "INSERT INTO public.rb_journal_calls VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                        "ON CONFLICT DO NOTHING",
                        (
                            run.task_id,
                            index,
                            call.tool,
                            json.dumps(call.arguments),
                            json.dumps(call.reply.data),
                            call.reply.ok,
                            call.reply.code,
                            call.first_seq,
                            call.last_seq,
                        ),
                    )
            self._flushed.add(task_id)
        except psycopg.Error:
            logger.exception("call journal not written", extra={"task_id": task_id})

    def get(self, task_id: str) -> TaskRun | None:
        run = self._runs.get(task_id)
        if run is not None or self._dsn is None:
            return run
        with psycopg.connect(self._dsn, autocommit=True) as connection:
            row = connection.execute(
                "SELECT agent_id, role, epoch, config_version, redo_of "
                "FROM public.rb_journal_tasks WHERE task_id = %s",
                (task_id,),
            ).fetchone()
            if row is None:
                return None
            calls = connection.execute(
                "SELECT tool, arguments, reply, ok, code, first_seq, last_seq "
                "FROM public.rb_journal_calls WHERE task_id = %s ORDER BY idx",
                (task_id,),
            ).fetchall()
        run = TaskRun(
            task_id,
            str(row[0]),
            str(row[1]),
            no_program,
            [
                CallRecord(
                    str(tool),
                    dict(arguments),
                    Reply(bool(ok), dict(reply), code),
                    int(first),
                    int(last),
                )
                for tool, arguments, reply, ok, code, first, last in calls
            ],
            epoch=int(row[2]),
            redo_of=row[4],
            config_version=str(row[3]),
        )
        self._runs[task_id] = run
        self._flushed.add(task_id)
        return run


class JournalBook(TaskBook):
    """The `TaskBook` of the real stack: tasks come from the call journal."""

    def __init__(self, journal: CallJournal) -> None:
        super().__init__()
        self.journal = journal

    def get(self, task_id: str) -> TaskRun:
        run = self.runs.get(task_id) or self.journal.get(task_id)
        if run is None:
            raise KeyError(task_id)
        return run
