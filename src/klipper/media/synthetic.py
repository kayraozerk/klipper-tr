"""Generate short synthetic videos for offline integration tests."""

from pathlib import Path
from typing import Literal

from ._tools import MediaError, ffmpeg_capabilities, find_tool, run_tool


def make_sample(
    path: Path, *, audio: Literal["beeps", "silent", "missing"] = "beeps"
) -> Path:
    """Write a 12-second 1080p MP4 with matching flash and beep cues at 2, 6, and 10 seconds."""
    executable = find_tool("ffmpeg")
    drawtext = "drawtext" in ffmpeg_capabilities(executable, "filters")
    cue = "+".join(f"between(t,{second},{second + 0.17})" for second in (2, 6, 10))
    source = "color=c=0x18202e:" if drawtext else "testsrc2="
    filters = [
        "drawbox=x=80:y=145:w=860:h=730:color=0x297a94@0.7:t=fill",
        "drawbox=x=980:y=145:w=860:h=730:color=0x563789@0.7:t=fill",
        "drawbox=x=1640:y=42:w=200:h=72:color=white:t=fill",
        "drawbox=x=1750:y=56:w=68:h=44:color=0x297a94:t=fill",
        "drawbox=x=0:y=910:w=iw:h=170:color=0x19658c:t=fill",
        f"drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='{cue}'",
    ]
    if drawtext:
        filters.insert(
            -1, "drawtext=text='%{pts}':x=80:y=965:fontsize=54:fontcolor=white"
        )

    arguments = [
        "-hide_banner",
        "-loglevel",
        "error",
        "-n",
        "-f",
        "lavfi",
        "-i",
        f"{source}size=1920x1080:rate=12",
    ]
    if audio != "missing":
        signal = f"aevalsrc='0.4*sin(2*PI*880*t)*({cue})':s=48000"
        arguments.extend(
            [
                "-f",
                "lavfi",
                "-i",
                signal if audio == "beeps" else "anullsrc=r=48000:cl=mono",
            ]
        )
        arguments.extend(["-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac"])
    arguments.extend(
        [
            "-filter_threads",
            "2",
            "-vf",
            ",".join(filters),
            "-t",
            "12",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-f",
            "mp4",
            str(path.absolute()),
        ]
    )
    result = run_tool(executable, arguments)
    if result.returncode:
        raise MediaError(f"Could not generate sample '{path}': {result.stderr.strip()}")
    return path
