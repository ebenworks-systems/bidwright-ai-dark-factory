#!/usr/bin/env python3
"""EBE-20418: cut the recording of a BAND Desktop run into the submission video.

    make-video.py SPEC.json

SPEC.json:
  {"input": "rec.mp4", "out": "video.mp4",
   "segments": [{"from": 0, "to": 120, "speed": 1, "crop": [x, y, w, h] (optional, 16:9 region of the recording), "label": "optional note"}, ...],   # source seconds, played at speed
   "captions": [{"at": 4, "until": 10, "text": "One sentence."}, ...],                  # OUTPUT seconds of the middle part
   "title": ["line one", "line two"], "title_seconds": 4,
   "closing": ["line one", "line two"], "closing_seconds": 5}

The picture is the recording itself, sped up where a segment says so. Captions are letters alone (white text, black outline and shadow, no box).
Cards are light. Output: 1600x900, 30 fps, H.264, no audio, well under 300 MB.
Standard library plus ffmpeg only.
"""
import json
import os
import subprocess
import sys
import tempfile

FONT = "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"
W, H, FPS = 1600, 900, 30


def esc(text):
    return text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "’").replace("%", "\\%")


def card(lines, seconds, path):
    draws = []
    n = len(lines)
    for i, line in enumerate(lines):
        size = 64 if i == 0 else 38
        y = H // 2 - (n * 60) // 2 + i * 82
        draws.append("drawtext=fontfile=%s:text='%s':fontcolor=0x14213d:fontsize=%d:x=(w-text_w)/2:y=%d" % (FONT, esc(line), size, y))
    vf = ",".join(draws)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=0xf7f5ef:s=%dx%d:r=%d:d=%s" % (W, H, FPS, seconds),
                    "-vf", vf, "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", path], check=True)


def main(spec_path):
    spec = json.load(open(spec_path))
    tmp = tempfile.mkdtemp(prefix="mkvideo-")
    parts = []
    if spec.get("title"):
        p = os.path.join(tmp, "title.mp4")
        card(spec["title"], spec.get("title_seconds", 4), p)
        parts.append(p)
    # middle: the recording, segment by segment, then captions on the joined result
    seg_files = []
    for i, seg in enumerate(spec["segments"]):
        f = os.path.join(tmp, "seg%02d.mp4" % i)
        speed = float(seg.get("speed", 1))
        crop = seg.get("crop")   # [x, y, w, h] of the recording to show, scaled up to the frame (keep 16:9 to avoid bars)
        pre = ("crop=%d:%d:%d:%d," % (crop[2], crop[3], crop[0], crop[1])) if crop else ""
        vf = pre + "setpts=PTS/%s,fps=%d,scale=%d:%d:force_original_aspect_ratio=decrease,pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=0xf7f5ef" % (speed, FPS, W, H, W, H)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(seg["from"]), "-to", str(seg["to"]), "-i", spec["input"],
                        "-vf", vf, "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "24", "-pix_fmt", "yuv420p", f], check=True)
        seg_files.append(f)
    lst = os.path.join(tmp, "list.txt")
    open(lst, "w").write("".join("file '%s'\n" % f for f in seg_files))
    joined = os.path.join(tmp, "middle.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", joined], check=True)
    caps = spec.get("captions", [])
    if caps:
        draws = []
        for c in caps:
            draws.append("drawtext=fontfile=%s:text='%s':fontcolor=white:fontsize=40:borderw=3:bordercolor=black:shadowx=2:shadowy=2:shadowcolor=black@0.7:x=(w-text_w)/2:y=h-120:enable='between(t,%s,%s)'"
                         % (FONT, esc(c["text"]), c["at"], c["until"]))
        capped = os.path.join(tmp, "middle-cap.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", joined, "-vf", ",".join(draws), "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "24", "-pix_fmt", "yuv420p", capped], check=True)
        joined = capped
    parts.append(joined)
    if spec.get("closing"):
        p = os.path.join(tmp, "closing.mp4")
        card(spec["closing"], spec.get("closing_seconds", 5), p)
        parts.append(p)
    lst2 = os.path.join(tmp, "all.txt")
    open(lst2, "w").write("".join("file '%s'\n" % f for f in parts))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst2, "-c", "copy", "-movflags", "+faststart", spec["out"]], check=True)
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", spec["out"]], capture_output=True, text=True).stdout)
    size = os.path.getsize(spec["out"]) / 1e6
    print("%s: %.1f s, %.1f MB" % (spec["out"], dur, size))
    if dur > 300:
        print("TOO LONG: the event allows 300 s")
        return 1
    if size > 300:
        print("TOO BIG: the event allows 300 MB")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
