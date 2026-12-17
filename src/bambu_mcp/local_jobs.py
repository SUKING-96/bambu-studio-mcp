"""One bounded, in-process, non-device job at a time. No listener, persistence or auto-retry."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import re
import secrets
import threading
import time


class LocalJobs:
    """Keep a strong reference to work even if a single MCP wait is cancelled.

    A token belongs only to this server. The native job directory remains the
    evidence after shutdown. A status read can never resubmit or cancel work.
    """
    def __init__(self):
        self._lock = threading.Lock()
        self._entries = {}
        self._pool = ThreadPoolExecutor(max_workers=1,thread_name_prefix="bambu-local")

    @staticmethod
    def _delay(value):
        if type(value) is not int or not 0 <= value <= 15:
            raise ValueError("wait_seconds must be an integer in 0..15")

    async def submit(self, kind, run_name, fn, wait_seconds=5):
        self._delay(wait_seconds)
        if kind not in ("lab","slice"):
            raise ValueError("invalid local operation")
        if (not isinstance(run_name,str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,59}",run_name)
                or re.fullmatch(r"(?i:aux|con|nul|prn|com\d|lpt\d)",run_name)):
            raise ValueError("invalid run name")
        with self._lock:
            if any(not e["future"].done() for e in self._entries.values()):
                raise ValueError("a local native job is in progress; query the original job instead")
            if any(e["kind"]==kind and e["name"].lower()==run_name.lower() for e in self._entries.values()):
                raise ValueError("run already exists in this server; query the original job instead")
            if len(self._entries)>=32:
                del self._entries[next(iter(self._entries))]
            token=secrets.token_urlsafe(24)
            entry={"name":run_name,"kind":kind,"started":time.monotonic(),"future":self._pool.submit(fn)}
            self._entries[token]=entry
        return await self.status(token, wait_seconds)

    async def status(self, job_id, wait_seconds=0):
        self._delay(wait_seconds)
        if type(job_id) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{32}",job_id):
            raise ValueError("invalid local job id")
        with self._lock:
            entry=self._entries.get(job_id)
        if entry is None:
            raise ValueError("unknown or expired local job; check its run directory before taking further action")
        future=entry["future"]
        if wait_seconds and not future.done():
            # Poll the concurrent future itself. A cancelled or timed-out client
            # request must never propagate cancellation to private Studio.
            limit=time.monotonic()+wait_seconds
            while not future.done() and time.monotonic()<limit:
                await asyncio.sleep(min(.15,max(0,limit-time.monotonic())))
        summary={"job_id":job_id,"operation":entry["kind"],"run_name":entry["name"],
                 "auto_retry":False,"hardware_commands":0,"print_ready":False,"physical_verified":False}
        if future.done():
            try:
                result=future.result()
            except Exception as exc:
                raise ValueError("local job failed: "+str(exc)[:400]) from exc
            return {**result,**summary,"finished":True}
        return {**summary,"status":"running","finished":False,
                "elapsed_seconds":round(time.monotonic()-entry["started"],2),
                "next_tool":"bambu_local_job_status","next_wait_seconds":10,
                "guidance":"Poll this job_id on the same MCP process. Do not launch it again."}
