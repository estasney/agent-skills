import json
import sys
from io import StringIO
from pathlib import Path

from skillbuild.runcap import Meter, parse, run


def fake_agent(tmp_path: Path, calls: int, size: int) -> list[str]:
    script = tmp_path / "agent.py"
    script.write_text(
        "import json, sys, time\n"
        f"for n in range({calls}):\n"
        "    usage = {'input_tokens': 2, 'cache_read_input_tokens': "
        f"{size} + n * 1000, 'cache_creation_input_tokens': 500, 'output_tokens': 40}}\n"
        "    event = {'type': 'assistant', 'message': {'id': f'msg_{n}', 'usage': usage}}\n"
        "    print(json.dumps(event)); print(json.dumps(event)); sys.stdout.flush()\n"
        "    print(json.dumps({'type': 'user'}), flush=True)\n"
        "    time.sleep(0.05)\n"
        "print('finished', flush=True)\n"
    )
    return [sys.executable, "-I", str(script)]


def test_tiny_cap_cuts_the_run(tmp_path: Path) -> None:
    out = StringIO()
    log = tmp_path / "usage.jsonl"
    code = run(100_000, fake_agent(tmp_path, 50, 20_000), log, out)
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert code == 3
    assert "finished" not in out.getvalue()
    assert rows[-1]["state"] == "cut"
    assert rows[-1]["total"] < 100_000
    assert rows[-1]["calls"] == 4


def test_run_under_cap_finishes(tmp_path: Path) -> None:
    out = StringIO()
    log = tmp_path / "usage.jsonl"
    code = run(10_000_000, fake_agent(tmp_path, 3, 20_000), log, out)
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert code == 0
    assert "finished" in out.getvalue()
    assert rows[-1] == {"state": "done", "cap": 10_000_000, "total": 64_626, "calls": 3, "last": 22_542}


def test_rereads_count_once_per_call() -> None:
    meter = Meter(900)
    usage = {"input_tokens": 1, "cache_read_input_tokens": 300, "cache_creation_input_tokens": 0, "output_tokens": 5}
    event = parse(json.dumps({"type": "assistant", "message": {"id": "msg_a", "usage": usage}}))
    assert meter.add(event)
    assert meter.add(event)
    assert not meter.add(parse(json.dumps({"type": "result"})))
    assert not meter.add(parse("not json"))
    assert meter.total == 306
    assert meter.spent() is False
    assert meter.add(parse(json.dumps({"type": "assistant", "message": {"id": "msg_b", "usage": usage}})))
    assert meter.spent() is True
