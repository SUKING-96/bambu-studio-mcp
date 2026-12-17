"""Only local stubs. Never open Studio, send a key, click, or access hardware."""
import asyncio
import threading
import pytest

from bambu_mcp.local_jobs import LocalJobs


def test_polling_cancellation_and_repeated_reads_do_not_relaunch():
    async def run():
        called=[]
        gate=threading.Event()
        def work():
            called.append(True)
            if not gate.wait(5):
                raise RuntimeError("test did not release gate")
            return {"status":"verified","layer_count":125}
        jobs=LocalJobs()
        try:
            response=await jobs.submit("slice","C1_01",work,0)
            token=response["job_id"]
            assert response["finished"] is False and not response["auto_retry"]
            assert response["status"]=="running" and response["next_tool"]=="bambu_local_job_status"
            with pytest.raises(ValueError,match="in progress"):
                await jobs.submit("lab","other",work,0)
            waiter=asyncio.create_task(jobs.status(token,10))
            await asyncio.sleep(.01)
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            assert not (await jobs.status(token))["finished"]
            gate.set()
            done=await jobs.status(token,2)
            assert done["finished"] and done["layer_count"]==125
            assert done["job_id"]==token and done["hardware_commands"]==0
            assert (await jobs.status(token))==done
            with pytest.raises(ValueError,match="exists"):
                await jobs.submit("slice","c1_01",work,0)
            assert called==[True]
        finally:
            gate.set()
    asyncio.run(run())


@pytest.mark.parametrize("name,sec",[("bad/name",0),("../run",0),("ok",-1),("ok",16),("ok",True),("ok",1.2),
                                     ("LPT1",0),("NUL",0),("z"*61,1)])
def test_bad_submit_never_reaches_work(name,sec):
    called=[]
    with pytest.raises(ValueError):
        asyncio.run(LocalJobs().submit("lab",name,lambda:called.append(1),sec))
    assert not called


def test_unrelated_session_does_not_recover_or_resubmit_work():
    async def run():
        a,b=LocalJobs(),LocalJobs()
        done=await a.submit("lab","C1",lambda:{"status":"unverified"},1)
        with pytest.raises(ValueError,match="unknown"):
            await b.status(done["job_id"])
        with pytest.raises(ValueError,match="invalid"):
            await a.status("../C1")
        assert done["finished"] and done["status"]=="unverified"
    asyncio.run(run())


def test_exception_is_preserved_not_retried():
    async def run():
        jobs=LocalJobs()
        def fail():
            raise ValueError("invalid copied file")
        with pytest.raises(ValueError,match="invalid copied file"):
            await jobs.submit("slice","bad",fail,1)
        with pytest.raises(ValueError,match="exists"):
            await jobs.submit("slice","bad",fail,1)
    asyncio.run(run())
