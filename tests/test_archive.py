import json
from pathlib import Path
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

from cogs.archive import Archive, Job, author_label, render, safe_name

NY = ZoneInfo("America/New_York")


def rec(i, ts, channel="general", **kw):
    return {"ts": ts, "channel": channel, "id": i, "author": "Nick (@nick99)", "content": "hi",
            "system": False, "attachments": [], **kw}


def test_author_label():
    assert author_label("Nick", "nick99", False) == "Nick (@nick99)"
    assert author_label("nick99", "nick99", False) == "nick99"
    assert author_label("GPBOT", "gpbot", True) == "GPBOT (@gpbot) [BOT]"


def test_safe_name():
    assert safe_name("general › memes/2024") == "general _ memes_2024"
    assert safe_name("///") == "unnamed"


def test_render_full():
    r = rec(1, "2026-12-29T15:00:05+00:00", content="line one\nline two", edited=True,
            reply_to={"author": "Dyn", "text": "what?"}, extras=["[sticker: wave]"],
            attachments=["attachments/general/1_cat.png"])
    assert render(r, NY, True).splitlines() == [
        "[2026-12-29 10:00:05] #general | Nick (@nick99) (edited): line one",
        "    ↳ replying to Dyn: what?",
        "    line two",
        "    [sticker: wave]",
        "    📎 attachments/general/1_cat.png",
    ]


def test_render_system():
    r = rec(1, "2026-12-29T15:00:05+00:00", content="Nick joined the party.", system=True)
    assert render(r, NY, False) == "[2026-12-29 10:00:05] * Nick joined the party."


def test_outputs_merge_in_time_order(tmp_path):
    work = tmp_path / ".work"
    work.mkdir()
    a = [rec(10, "2026-01-01T00:00:00+00:00", content="a1"), rec(30, "2026-01-03T00:00:00+00:00", content="a2")]
    b = [rec(20, "2026-01-02T00:00:00+00:00", channel="memes", content="b1")]
    for name, recs in (("0000", a), ("0001", b)):
        (work / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
    job = Job(1, 2, False, tmp_path)
    job.messages = 3
    parts = [("general", work / "0000.jsonl", 2), ("memes", work / "0001.jsonl", 1)]
    Archive._write_outputs(None, job, NS(name="Meme Space", id=1), parts, ZoneInfo("UTC"), "finished")
    all_lines = (tmp_path / "all_messages.txt").read_text().splitlines()[2:]
    assert [l.split(": ")[-1] for l in all_lines] == ["a1", "b1", "a2"]
    assert "#memes |" in all_lines[1]
    assert (tmp_path / "channels" / "general.txt").read_text().count("Nick") == 2
    assert "Messages: 3" in (tmp_path / "README.txt").read_text()
