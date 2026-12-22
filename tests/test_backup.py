import io
import zipfile

from cogs.backup import build_zip


def _names(blob):
    return sorted(zipfile.ZipFile(io.BytesIO(blob)).namelist())


def test_zip_contents(tmp_path):
    data, audio = tmp_path / "data", tmp_path / "audio_files"
    data.mkdir(); audio.mkdir()
    (data / "quotes.json").write_text('{"a": 1}')
    (data / "quotes.json.tmp").write_text("partial")
    (data / "location.json").write_text('{"lat": 1}')
    (audio / "horn.mp3").write_bytes(b"x" * 100)
    blob, notes = build_zip(10_000_000, data, audio)
    assert _names(blob) == ["audio_files/horn.mp3", "data/quotes.json"] and notes == []
    assert zipfile.ZipFile(io.BytesIO(blob)).read("data/quotes.json") == b'{"a": 1}'


def test_audio_dropped_when_too_big(tmp_path):
    import os
    data, audio = tmp_path / "data", tmp_path / "audio_files"
    data.mkdir(); audio.mkdir()
    (data / "quotes.json").write_text("{}")
    (audio / "big.mp3").write_bytes(os.urandom(50_000))
    blob, notes = build_zip(20_000, data, audio)
    assert _names(blob) == ["data/quotes.json"] and "Audio files left out" in notes[0]


def test_missing_audio_dir(tmp_path):
    (tmp_path / "data").mkdir()
    blob, notes = build_zip(1000, tmp_path / "data", tmp_path / "nope")
    assert _names(blob) == [] and notes == []
