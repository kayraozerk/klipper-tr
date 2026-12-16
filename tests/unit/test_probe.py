from pathlib import Path

import pytest

from klipper.media import MediaFileNotFoundError, probe


def test_probe_reports_missing_file(tmp_path: Path) -> None:
    with pytest.raises(
        MediaFileNotFoundError, match="Video file not found.*missing.mp4"
    ):
        probe(tmp_path / "missing.mp4")


@pytest.mark.parametrize(("rotation", "expected"), [("90", -90), ("unknown", 0)])
def test_probe_accepts_warning_without_scanning_packets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rotation: str, expected: int
) -> None:
    import json
    import subprocess

    path = tmp_path / "video.mp4"
    path.touch()
    video = {
        "index": 0,
        "codec_type": "video",
        "width": 320,
        "height": 180,
        "duration": "12",
        "avg_frame_rate": "24/1",
        "r_frame_rate": "30/1",
        "tags": {"rotate": rotation},
    }

    def run_tool(
        executable: Path, arguments: list[str]
    ) -> subprocess.CompletedProcess[str]:
        assert executable == Path("ffprobe")
        assert "-show_packets" not in arguments
        return subprocess.CompletedProcess(
            arguments, 0, json.dumps({"streams": [video]}), "warning"
        )

    monkeypatch.setattr("klipper.media._probe.find_tool", Path)
    monkeypatch.setattr("klipper.media._probe.run_tool", run_tool)
    info = probe(path)
    assert info.audio_index is None
    assert info.rotation == expected
    assert info.variable_frame_rate


@pytest.mark.parametrize(
    ("languages", "original", "default", "preferred"),
    [
        (["eng", "deu", "tur"], 1, 0, 2),
        (["eng", "TR"], 0, 0, 1),
        (["eng", "deu"], 1, 0, 1),
        (["eng", None], None, 1, 1),
        ([None, None], None, None, 0),
        (["eng"], None, None, 0),
    ],
)
def test_audio_metadata_and_priority(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    languages: list[str | None],
    original: int | None,
    default: int | None,
    preferred: int,
) -> None:
    path = tmp_path / "dubbed.mkv"
    path.touch()
    video = dict(
        index=0,
        codec_type="video",
        width=64,
        height=64,
        duration="5",
        avg_frame_rate="25",
    )
    audio = [
        dict(
            index=2 * i + 1,
            codec_type="audio",
            channels=2,
            tags={"language": language, "title": f"Track {i}"},
            disposition={"original": int(i == original), "default": int(i == default)},
        )
        for i, language in enumerate(languages)
    ]
    monkeypatch.setattr("klipper.media._probe.find_tool", Path)
    monkeypatch.setattr(
        "klipper.media._probe._probe_json", lambda *args: {"streams": [video, *audio]}
    )
    info = probe(path)
    assert info.audio_stream_indices == tuple(item["index"] for item in audio)
    assert info.audio_index == audio[preferred]["index"]
    for i, track in enumerate(info.audio_tracks):
        assert (track.language, track.title, track.channels) == (
            languages[i],
            f"Track {i}",
            2,
        )
        assert (track.original, track.default) == (i == original, i == default)
