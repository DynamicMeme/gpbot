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


def _export(tmp_path, all_text, attachments=()):
    d = tmp_path / "Meme_Space_2026-12-29_2156"
    (d / "channels").mkdir(parents=True)
    (d / "README.txt").write_text("readme")
    (d / "all_messages.txt").write_bytes(all_text)
    (d / "channels" / "general.txt").write_text("general")
    for name, data in attachments:
        (d / "attachments" / "general").mkdir(parents=True, exist_ok=True)
        (d / "attachments" / "general" / name).write_bytes(data)
    return d


def test_small_export_is_one_zip(tmp_path):
    import zipfile
    from cogs.archive import plan_parts, write_zip
    d = _export(tmp_path, b"[x] a: hi\n" * 100, [("1_cat.png", b"png")])
    parts, too_big = plan_parts(d, 1_000_000, with_attachments=False)
    assert len(parts) == 1 and too_big == []
    write_zip(tmp_path / "out.zip", parts[0])
    names = zipfile.ZipFile(tmp_path / "out.zip").namelist()
    assert names == ["README.txt", "all_messages.txt", "channels/general.txt"]
    parts, _ = plan_parts(d, 1_000_000, with_attachments=True)
    assert "attachments/general/1_cat.png" in [a for a, _ in parts[0]]


def test_big_export_splits_and_text_survives(tmp_path):
    import os
    import zipfile
    from cogs.archive import plan_parts, write_zip
    lines = b"".join(f"[{i}] someone: {os.urandom(20).hex()}\n".encode() for i in range(5000))
    d = _export(tmp_path, lines, [("2_big.mp4", os.urandom(80_000)), ("3_small.png", os.urandom(5_000))])
    budget = 60_000
    parts, too_big = plan_parts(d, budget, with_attachments=True)
    assert too_big == ["attachments/general/2_big.mp4"] and len(parts) > 1
    rebuilt = b""
    for i, entries in enumerate(parts):
        z = tmp_path / f"p{i}.zip"
        write_zip(z, entries)
        assert z.stat().st_size <= budget
        with zipfile.ZipFile(z) as zf:
            for n in sorted((n for n in zf.namelist() if n.startswith("all_messages")),
                            key=lambda n: int(n.split("part")[1].split(".")[0])):
                rebuilt += zf.read(n)
    assert rebuilt == lines
