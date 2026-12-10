"""Transcription (faster-whisper) et montage (FFmpeg)."""
import json
import re
import subprocess
from pathlib import Path

FILLERS = {"euh", "heu", "euuh", "euhh", "hum", "hmm", "hmmm", "bah", "beh", "ben", "eh", "hein", "mmh", "uh", "um"}

_model = None
_model_name = None


def ffmpeg(args, cwd=None):
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"] + args
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("FFmpeg a échoué : " + r.stderr[-1500:])


def probe_duration(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True,
    )
    try:
        return float(json.loads(r.stdout)["format"]["duration"])
    except Exception:
        return 0.0


def normalize(src, dst_video, dst_audio):
    """Convertit le rush en MP4 vertical 1080x1920, 30 i/s constant, et extrait l'audio 16 kHz."""
    vf = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,setsar=1"
    ffmpeg(["-i", str(src), "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", str(dst_video)])
    ffmpeg(["-i", str(dst_video), "-vn", "-ac", "1", "-ar", "16000", str(dst_audio)])


def get_model(name):
    global _model, _model_name
    if _model is not None and _model_name == name:
        return _model
    from faster_whisper import WhisperModel
    try:
        _model = WhisperModel(name, device="cuda", compute_type="float16")
    except Exception:
        _model = WhisperModel(name, device="cpu", compute_type="int8")
    _model_name = name
    return _model


def clean(w):
    return re.sub(r"[^\wàâäéèêëîïôöùûüç'-]", "", w.lower())


def transcribe(audio_path, model_name="medium", language="fr"):
    model = get_model(model_name)
    # L'amorce pousse Whisper à écrire les "euh" au lieu de les avaler.
    segments, _ = model.transcribe(
        str(audio_path), language=language, word_timestamps=True, vad_filter=False,
        initial_prompt="Euh, alors, hum, bon. Euh, voilà, en fait, euh...",
    )
    words = []
    for seg in segments:
        for w in seg.words or []:
            text = w.word.strip()
            if not text:
                continue
            words.append({
                "i": len(words), "w": text, "s": round(w.start, 3), "e": round(w.end, 3),
                "cut": clean(text) in FILLERS, "emph": False,
            })
    return words


def keep_segments(words, duration, pad=0.08, max_gap=0.35):
    """Calcule les morceaux à garder : mots non coupés, silences longs retirés."""
    kept = [w for w in words if not w["cut"]]
    if not kept:
        return []
    segs = []
    a, b = max(0.0, kept[0]["s"] - pad), kept[0]["e"] + pad
    prev = kept[0]
    for w in kept[1:]:
        contiguous = w["i"] == prev["i"] + 1
        gap = w["s"] - prev["e"]
        if contiguous and gap <= max_gap:
            b = w["e"] + pad
        else:
            segs.append([a, min(b, w["s"] - 0.01 if w["s"] - 0.01 > a else b)])
            a, b = max(0.0, w["s"] - pad), w["e"] + pad
        prev = w
    segs.append([a, min(b, duration or b)])
    # Fusionne les morceaux qui se chevauchent et retire les trop courts.
    out = []
    for s in segs:
        if out and s[0] <= out[-1][1] + 0.02:
            out[-1][1] = max(out[-1][1], s[1])
        elif s[1] - s[0] > 0.12:
            out.append(s)
    return [[round(x, 3), round(y, 3)] for x, y in out]


def remap(t, segs):
    """Position d'un instant du rush dans la vidéo montée (None si coupé)."""
    off = 0.0
    for a, b in segs:
        if a <= t <= b:
            return off + (t - a)
        off += b - a
    return None


def ass_color(hex_color):
    h = hex_color.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H00{b}{g}{r}".upper()


def build_chunks(words, segs, per_chunk):
    """Regroupe les mots gardés en blocs de sous-titres, avec leur timing dans la vidéo montée."""
    timed = []
    for w in words:
        if w["cut"]:
            continue
        s, e = remap(w["s"], segs), remap(min(w["e"], segs[-1][1]) if segs else w["e"], segs)
        if s is None:
            continue
        if e is None or e <= s:
            e = s + max(0.1, w["e"] - w["s"])
        timed.append({**w, "ns": s, "ne": e})
    chunks, cur = [], []
    for w in timed:
        if cur and (len(cur) >= per_chunk or w["ns"] - cur[-1]["ne"] > 0.6):
            chunks.append(cur)
            cur = []
        cur.append(w)
        if re.search(r"[.!?…,:;]$", w["w"]) and len(cur) >= 1:
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    return chunks


def fmt_ass(t):
    t = max(0, t)
    h, m = int(t // 3600), int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def fmt_srt(t):
    t = max(0, t)
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def disp(text, style):
    t = text.upper() if style.get("uppercase") else text
    if style.get("strip_punct"):
        t = re.sub(r"[.,;:!?…]+$", "", t) or t
    return t.replace("{", "(").replace("}", ")")


def write_ass(chunks, style, path):
    font = style.get("font", "Poppins")
    emph_font = style.get("emphasis_font", "Satisfy")
    size = int(style.get("size", 84))
    margin_v = int(1920 * (1 - style.get("position", 0.68)))
    base = ass_color(style.get("color", "#FFFFFF"))
    hl = ass_color(style.get("highlight", "#FFD60A"))
    emph = ass_color(style.get("emphasis", "#EB266E"))
    outline = ass_color(style.get("outline_color", "#000000"))
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,{font},{size},{base},{base},{outline},&H80000000,-1,0,0,0,100,100,0,0,1,{style.get('outline', 0)},{style.get('shadow', 3)},2,70,70,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    pop = style.get("pop", True)
    for ch in chunks:
        for k, w in enumerate(ch):
            start = w["ns"]
            end = ch[k + 1]["ns"] if k + 1 < len(ch) else ch[-1]["ne"] + 0.15
            parts = []
            for j, x in enumerate(ch):
                t = disp(x["w"], style)
                if x.get("emph"):
                    t = "{\\fn" + emph_font + "\\c" + emph + "\\fscx140\\fscy140}" + t + "{\\r}"
                elif j == k and style.get("karaoke", False):
                    t = "{\\c" + hl + "}" + t + "{\\r}"
                parts.append(t)
            anim = "{\\fscx92\\fscy92\\t(0,90,\\fscx100\\fscy100)}" if (pop and k == 0) else ""
            lines.append(f"Dialogue: 0,{fmt_ass(start)},{fmt_ass(end)},Main,,0,0,0,,{anim}{' '.join(parts)}")
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


def write_srt(chunks, path, style=None):
    out = []
    for n, ch in enumerate(chunks, 1):
        text = " ".join(x["w"] for x in ch)
        out.append(f"{n}\n{fmt_srt(ch[0]['ns'])} --> {fmt_srt(ch[-1]['ne'])}\n{text}\n")
    Path(path).write_text("\n".join(out), encoding="utf-8")


def render(work_video, words, style, out_dir, out_name, duration, fonts_dir=None):
    """Monte la vidéo : coupes, zooms alternés, sous-titres incrustés, son normalisé."""
    out_dir = Path(out_dir)
    segs = keep_segments(words, duration, pad=style.get("pad", 0.08), max_gap=style.get("max_gap", 0.35))
    if not segs:
        raise RuntimeError("Aucun mot gardé : rien à monter.")
    chunks = build_chunks(words, segs, int(style.get("words_per_line", 1)))
    ass_name = out_name + ".ass"
    write_ass(chunks, style, out_dir / ass_name)
    write_srt(chunks, out_dir / (out_name + ".srt"))

    if fonts_dir:
        import shutil
        shutil.copytree(fonts_dir, out_dir / "fonts", dirs_exist_ok=True)
    zoom = float(style.get("zoom", 1.08))
    parts, labels = [], []
    for i, (a, b) in enumerate(segs):
        v = f"[0:v]trim=start={a}:end={b},setpts=PTS-STARTPTS,setsar=1"
        if style.get("zoom_cuts", True) and i % 2 == 1 and zoom > 1.0:
            cw, chh = int(1080 / zoom) // 2 * 2, int(1920 / zoom) // 2 * 2
            v += f",crop={cw}:{chh}:(iw-{cw})/2:(ih-{chh})/3,scale=1080:1920,setsar=1"
        parts.append(v + f"[v{i}]")
        parts.append(f"[0:a]atrim=start={a}:end={b},asetpts=PTS-STARTPTS[a{i}]")
        labels.append(f"[v{i}][a{i}]")
    parts.append("".join(labels) + f"concat=n={len(segs)}:v=1:a=1[cv][ca]")
    parts.append(f"[cv]ass={ass_name}" + (":fontsdir=fonts" if fonts_dir else "") + "[outv]")
    audio_out = "[ca]"
    if style.get("loudnorm", True):
        parts.append("[ca]loudnorm=I=-14:TP=-1.5:LRA=11[outa]")
        audio_out = "[outa]"
    script = out_dir / (out_name + ".filter.txt")
    script.write_text(";\n".join(parts), encoding="utf-8")
    ffmpeg(["-i", str(Path(work_video).resolve()), "-filter_complex_script", script.name,
            "-map", "[outv]", "-map", audio_out, "-c:v", "libx264", "-preset", "medium", "-crf", "19",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            out_name + ".mp4"], cwd=str(out_dir))
    script.unlink(missing_ok=True)
    return {"video": out_name + ".mp4", "srt": out_name + ".srt", "segments": segs,
            "duration": round(sum(b - a for a, b in segs), 2)}


def thumbnail(video, dst, t=1.0):
    try:
        ffmpeg(["-ss", str(t), "-i", str(video), "-frames:v", "1", "-vf", "scale=270:-2", str(dst)])
    except Exception:
        pass
