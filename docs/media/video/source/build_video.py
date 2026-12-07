"""Render the Brazil Resources Intelligence portfolio video (1920x1080, 30 fps, H.264 + AAC).

Run from the repository root:

    python docs/media/video/source/build_video.py                   # full render
    python docs/media/video/source/build_video.py --stills          # key frames only, for review
    python docs/media/video/source/build_video.py --fetch-captures  # refresh the Tableau captures

Inputs: narration.json (script); the Tableau extracts in mining-intelligence/tableau/data and
oil-gas-intelligence/tableau/data (every chart drawn on screen is read from them, and the spoken
figures are checked against them); the captures of the published Tableau Public dashboards in
assets/tableau (server-rendered static images, en-US number format); assets/sa-monogram-1024.png.

Narration: for each scene, narration/scene_<id>.mp3 with its character timings is used when
present (ElevenLabs take). Otherwise a draft clip per cue is made with the Windows System.Speech
voice named by --draft-voice. Timing, subtitles and motion follow the takes.

Needs: Python 3.11+, Pillow, numpy, pandas, imageio-ffmpeg; IBM Plex Sans, IBM Plex Mono and
Newsreader installed (Windows font folders are searched).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import wave
from dataclasses import dataclass, field
from pathlib import Path

import imageio_ffmpeg
import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFont

SRC = Path(__file__).resolve().parent
OUT = SRC.parent
ROOT = SRC.parents[3]
MIN = ROOT / "mining-intelligence"
OIL = ROOT / "oil-gas-intelligence"
MDATA = MIN / "tableau" / "data"
ODATA = OIL / "tableau" / "data"
SHOTS = SRC / "assets" / "tableau"
CACHE = SRC / ".cache"
NARR = SRC / "narration"
FF = imageio_ffmpeg.get_ffmpeg_exe()

W, H, FPS, SR = 1920, 1080, 30, 48000
NAME = "brazil-resources-intelligence-portfolio"
PROJECT = "Brazil Resources Intelligence"
REPO = "github.com/stephanyalves-eng/brazil-resources-intelligence"

# Published dashboards (Tableau Public, profile stephany.alves): capture name -> (workbook, view)
CAPTURES = {
    "mining_overview": ("Brazilian_Mining_Performance", "1ExecutiveOverview"),
    "mining_market": ("Brazilian_Mining_Performance", "3MarketStructure"),
    "oil_overview": ("Brazilian_Oil_Gas_Production", "1ProductionOverview"),
    "oil_gas_use": ("Brazilian_Oil_Gas_Production", "4NaturalGasUtilization"),
}

# SA Design System 2.0 (brief values; text, muted and grid from the design system tokens)
FOREST, SAGE, IVORY, BRONZE = "#06402B", "#8FAF9E", "#F6F3E8", "#C97A3A"
TEXT, MUTED, GRID, APPBG = "#2B2F2E", "#4F615A", "#E2DCCB", "#FBF9F4"
MINUS = "−"

# timing (seconds)
LEAD, GAP, TAIL, XFADE = 0.4, 0.25, 0.45, 0.4
# narration clean-up: rumble high-pass at 80 Hz, light non-local-means denoise (removes the
# clone's mic hiss in pauses without dulling speech), loudness to -16 LUFS. The denoiser is
# ffmpeg's anlmdn (s=0.0005, p=0.002, r=0.006, m=15) reimplemented in numpy (`nlmeans`), because
# anlmdn in the bundled ffmpeg 9.0.2 crashes intermittently with heap corruption on Windows.
NLM = {"s": 0.0005, "p": 0.002, "r": 0.006, "m": 15.0}


# ----------------------------------------------------------------------------- helpers
def hexrgb(h: str | tuple) -> tuple[int, int, int]:
    if isinstance(h, tuple):
        return h  # type: ignore[return-value]
    h = h.lstrip("#")
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def mix(c1: str | tuple, c2: str | tuple, a: float) -> tuple[int, int, int]:
    """Colour c1 blended over c2 with opacity a."""
    a = max(0.0, min(1.0, a))
    x, y = hexrgb(c1), hexrgb(c2)
    return tuple(round(y[i] + (x[i] - y[i]) * a) for i in range(3))  # type: ignore[return-value]


def ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * t * (t * (6 * t - 15) + 10)  # smootherstep


def fade(t: float, t0: float, dur: float = 0.45) -> float:
    return ease((t - t0) / dur)


def lerp(a: float, b: float, e: float) -> float:
    return a + (b - a) * e


def ffpipe(args: list, data: np.ndarray | None) -> bytes:
    """Run ffmpeg with mono float32 PCM on stdin (when data is given) or stdout (when not)."""
    cmd = [FF, "-y", "-hide_banner", "-loglevel", "error"]
    if data is not None:
        cmd += ["-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "-", *map(str, args)]
        stdin = data.astype(np.float32).tobytes()
    else:
        cmd += [*map(str, args), "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
        stdin = None
    return subprocess.run(cmd, input=stdin, capture_output=True, check=True).stdout


def nlmeans(
    x: np.ndarray,
    s: float = NLM["s"],
    p: float = NLM["p"],
    r: float = NLM["r"],
    m: float = NLM["m"],
) -> np.ndarray:
    """Audio non-local means, as ffmpeg's anlmdn computes it (libavfilter/af_anlmdn.c).

    Each sample becomes a weighted mean of the samples within +/- r seconds whose surrounding
    patch (+/- p seconds) is similar: weight exp(-ssd * sw), sw = 65536 / (4K + 2) / sqrt(s),
    dropped when ssd * sw >= m. Checked against anlmdn's own output on the FlowForge narration:
    correlation 0.99999, residual -52 dB, same pause noise (anlmdn adds an 8 ms delay, this
    does not).
    """
    k, srch = round(p * SR), round(r * SR)
    sw = (65536.0 / (4 * k + 2)) / math.sqrt(s)
    pad = k + srch
    xp = np.concatenate([np.zeros(pad), x.astype(np.float64), np.zeros(pad)])
    n = len(xp)
    num, den = xp.copy(), np.ones(n)
    for d in range(1, srch + 1):
        c = np.concatenate([[0.0], np.cumsum((xp[: n - d] - xp[d:]) ** 2)])
        i = np.arange(k, n - d - k)
        w = np.zeros(n - d)
        ssd = (c[i + k + 1] - c[i - k]) * sw
        w[k : n - d - k] = np.where(ssd < m, np.exp(-np.minimum(ssd, m)), 0.0)
        num[: n - d] += w * xp[d:]
        den[: n - d] += w
        num[d:] += w * xp[: n - d]
        den[d:] += w
    return (num / den)[pad : pad + len(x)].astype(np.float32)


def ffrun(*args: object) -> None:
    subprocess.run([FF, "-y", "-hide_banner", "-loglevel", "error", *map(str, args)], check=True)


_FONT_DIRS = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts",
    Path("C:/Windows/Fonts"),
    Path.home() / ".fonts",
    Path("/usr/share/fonts"),
    Path("/Library/Fonts"),
]
_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def font(file: str, size: int) -> ImageFont.FreeTypeFont:
    key = (file, size)
    if key not in _font_cache:
        for d in _FONT_DIRS:
            hits = list(d.rglob(file)) if d.is_dir() else []
            if hits:
                _font_cache[key] = ImageFont.truetype(str(hits[0]), size)
                break
        else:
            sys.exit(f"Font {file} not found; install IBM Plex Sans/Mono and Newsreader.")
    return _font_cache[key]


def serif(s: int) -> ImageFont.FreeTypeFont:
    return font("Newsreader-Medium.ttf", s)


def serif_i(s: int) -> ImageFont.FreeTypeFont:
    return font("Newsreader-Italic.ttf", s)


def sans(s: int) -> ImageFont.FreeTypeFont:
    return font("IBMPlexSans-Regular.ttf", s)


def sans_m(s: int) -> ImageFont.FreeTypeFont:
    return font("IBMPlexSans-Medium.ttf", s)


def sans_sb(s: int) -> ImageFont.FreeTypeFont:
    return font("IBMPlexSans-SemiBold.ttf", s)


def mono(s: int) -> ImageFont.FreeTypeFont:
    return font("IBMPlexMono-Regular.ttf", s)


def mono_m(s: int) -> ImageFont.FreeTypeFont:
    return font("IBMPlexMono-Medium.ttf", s)


def wrap(text: str, f: ImageFont.FreeTypeFont, width: int) -> list[str]:
    lines, cur = [], ""
    for w in text.split():
        trial = f"{cur} {w}".strip()
        if f.getlength(trial) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def tracked(d: ImageDraw.ImageDraw, xy, text, f, fill, track=0.12, anchor="l"):
    """Letter-spaced text (mono kickers). anchor: l, m or r on the x axis; y is the top."""
    x, y = xy
    total = sum(f.getlength(c) for c in text) + track * f.size * (len(text) - 1)
    x = x - total / 2 if anchor == "m" else x - total if anchor == "r" else x
    for c in text:
        d.text((x, y), c, font=f, fill=fill)
        x += f.getlength(c) + track * f.size
    return total



# ----------------------------------------------------------------------------- data
@dataclass
class Facts:
    amb: pd.Series  # national AMB beneficiated sales, R$ (nominal), by year
    iron_share: pd.Series  # iron ore share of national AMB value, by year
    conc_iron: pd.Series  # business concentration, iron ore, CFEM 2025 (one row)
    muni: pd.DataFrame  # CFEM by municipality, 2025, sorted descending
    cfem_month: pd.Series  # CFEM collected per month (all substances, after rule T13), R$
    cfem_year: pd.Series  # same, by year
    dup_removed: float  # R$ removed by rule T13 in Feb 2024 (data quality report)
    oil: pd.DataFrame  # national oil, monthly: period_date, daily_avg (m3/d), bbl/d, flags
    reinj: pd.Series  # national gas reinjection rate by year
    tests: tuple[int, int]  # pytest checks: mining, oil & gas (README)
    cfem_rows: str  # CFEM rows (README)


def load_facts() -> Facts:
    amb = pd.read_csv(MDATA / "amb_national_year.csv").set_index("year").sale_value_brl
    sub = pd.read_csv(MDATA / "amb_substance_year.csv")
    iron = sub[sub.substance_group == "Iron ore"].set_index("year").share_of_national
    conc = pd.read_csv(MDATA / "concentration.csv")
    ci = conc[
        (conc.year == 2025)
        & (conc.scope == "Iron ore")
        & conc.concentration_type.str.startswith("business")
    ].iloc[0]
    muni = pd.read_csv(MDATA / "cfem_municipality_year.csv")
    muni = muni[muni.year == 2025].sort_values("cfem_brl", ascending=False)
    cm = pd.read_csv(MDATA / "cfem_monthly.csv")
    month = cm.groupby("period_month").cfem_brl.sum()
    month.index = pd.to_datetime(month.index)
    year = month.groupby(month.index.year).sum()
    dq = (MIN / "docs" / "DATA_QUALITY_REPORT.md").read_text(encoding="utf-8")
    m = re.search(r"Feb 2024 CFEM duplicated export.*?excludes R\$ ([\d.]+) M", dq)
    if not m:
        sys.exit("DATA_QUALITY_REPORT.md: Feb 2024 duplicate amount not found.")
    pm = pd.read_csv(ODATA / "production_monthly.csv")
    oil = pm[(pm.level == "national") & (pm["product"] == "Oil")].copy()
    oil["period_date"] = pd.to_datetime(oil.period_date)
    oil = oil.sort_values("period_date").reset_index(drop=True)
    gu = pd.read_csv(ODATA / "gas_utilization_monthly.csv")
    g = gu[gu.level == "national"].groupby("year")[["gas_production_1000m3", "reinjection_1000m3"]]
    g = g.sum()
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    tests = tuple(int(x) for x in re.findall(r"(\d+) tests ✅", readme))
    rows = re.search(r"CFEM royalties \(([\d.]+ M) rows", readme)
    return Facts(
        amb=amb,
        iron_share=iron,
        conc_iron=ci,
        muni=muni,
        cfem_month=month,
        cfem_year=year,
        dup_removed=float(m[1]) * 1e6,
        oil=oil,
        reinj=g.reinjection_1000m3 / g.gas_production_1000m3,
        tests=tests,  # type: ignore[arg-type]
        cfem_rows=rows[1] if rows else "",
    )


def growth(f: Facts, year: int, extra: float = 0.0) -> float:
    return (f.cfem_year[year] + extra) / f.cfem_year[year - 1] - 1


def check_narration(f: Facts) -> None:
    """The narration states these figures in words; stop if the data no longer supports them."""
    top2 = f.muni.head(2)
    rec = f.oil.loc[f.oil.daily_avg.idxmax()]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    checks = {
        "two Tableau Public dashboards (README links)": len(
            set(re.findall(r"public\.tableau\.com/app/profile/stephany\.alves/viz/(\w+)/", readme))
        )
        == 2,
        "sixty-one billion reais in 2010": round(f.amb[2010] / 1e9) == 61,
        "two hundred eighty-two billion in 2025": round(f.amb[2025] / 1e9) == 282,
        "iron ore's share fell to fifty-seven percent (2025, from the 2021 peak)": round(
            f.iron_share[2025] * 100
        )
        == 57
        and f.iron_share[2021] == f.iron_share.max(),
        "Vale pays seventy-one percent of iron ore royalties (CFEM 2025)": f.conc_iron.top_participant
        == "VALE S.A."
        and round(f.conc_iron.cr1_pct) == 71,
        "two municipalities in Para collect thirty percent (CFEM 2025)": list(top2.uf) == ["PA", "PA"]
        and round(top2.cfem_brl.sum() / f.muni.cfem_brl.sum() * 100) == 30,
        "growth from eight percent (2024, duplicates removed)": round(growth(f, 2024) * 100) == 8,
        "to thirteen percent with the duplicates": round(growth(f, 2024, f.dup_removed) * 100) == 13,
        "record in September 2026, provisional": rec.period_date == pd.Timestamp("2026-09-01")
        and bool(rec.is_provisional),
        "about four point seven million barrels a day": round(rec.oil_daily_avg_bbl / 1e6, 1) == 4.7,
        "more than half of the gas reinjected (2025 and 2026 to date)": f.reinj[2025] > 0.5
        and f.reinj[2026] > 0.5,
        "up from nineteen percent in 2010": round(f.reinj[2010] * 100) == 19,
        "117 and 90 tests (on screen)": f.tests == (117, 90),
    }
    bad = [k for k, ok in checks.items() if not ok]
    if bad:
        sys.exit(f"Narration no longer matches the data: {bad}")
    print(f"narration figures verified against the data ({len(checks)} checks)")


# ----------------------------------------------------------------------------- audio
def draft_tts(text: str, voice: str, rate: int) -> Path:
    key = hashlib.sha1(f"{voice}|{rate}|{text}".encode()).hexdigest()[:16]
    out = CACHE / f"tts_{key}.wav"
    if out.exists():
        return out
    CACHE.mkdir(exist_ok=True)
    txt = CACHE / f"tts_{key}.txt"
    txt.write_text(text, encoding="utf-8")
    ps = (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        f"$s.SelectVoice('{voice}');$s.Rate={rate};"
        f"$s.SetOutputToWaveFile('{out}');"
        f"$s.Speak([IO.File]::ReadAllText('{txt}'));$s.Dispose()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    return out


def decode(path: Path) -> np.ndarray:
    """Decode any audio file to 48 kHz mono float32 (cached)."""
    key = hashlib.sha1(f"{path}|{path.stat().st_mtime_ns}".encode()).hexdigest()[:16]
    wav = CACHE / f"pcm_{key}.wav"
    if not wav.exists():
        CACHE.mkdir(exist_ok=True)
        ffrun("-i", path, "-ac", 1, "-ar", SR, "-sample_fmt", "s16", wav)
    with wave.open(str(wav)) as w:
        return (
            np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        )


def edge_fades(a: np.ndarray, ms: float = 25) -> np.ndarray:
    """Short raised-cosine fades so no clip starts or stops on a non-zero sample."""
    n = min(int(SR * ms / 1000), len(a) // 2)
    if n:
        r = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, n, dtype=np.float32))
        a = a.copy()
        a[:n] *= r
        a[-n:] *= r[::-1]
    return a


def trim_quiet(a: np.ndarray, thr_db: float = -50, pad: float = 0.12) -> np.ndarray:
    """Trim leading/trailing silence with a low threshold and a generous pad (draft clips)."""
    loud = np.flatnonzero(np.abs(a) > 10 ** (thr_db / 20))
    if len(loud):
        p = int(pad * SR)
        a = a[max(0, loud[0] - p) : loud[-1] + p]
    return edge_fades(a)


@dataclass
class Cue:
    id: str
    text: str
    caption: str
    start: float = 0.0
    end: float = 0.0
    show_end: float = 0.0  # subtitle end: 0.15 s after speech, never past the next cue


@dataclass
class Scene:
    id: str
    cues: list[Cue]
    start: float = 0.0
    end: float = 0.0
    segments: list[tuple[float, np.ndarray]] = field(default_factory=list)
    words: list[tuple[str, float]] = field(default_factory=list)  # (word, absolute start)

    def c(self, i: int) -> float:
        """Start time of the scene's i-th cue, relative to the scene."""
        return self.cues[i].start - self.start

    def w(self, word: str, n: int = 0) -> float:
        """Start of the n-th spoken word beginning with `word`, relative to the scene."""
        hits = [t for w, t in self.words if w.lower().startswith(word.lower())]
        if len(hits) <= n:
            sys.exit(f"Scene {self.id}: no word {word!r} (#{n}) in the narration.")
        return hits[n] - self.start


def scene_text(scene: dict) -> str:
    return " ".join(c["text"] for c in scene["cues"])


def recorded_label() -> str:
    meta = NARR / "voice.json"
    if meta.exists():
        m = json.loads(meta.read_text(encoding="utf-8"))
        return f"{m['provider']} voice '{m['voice']}' ({m['model_id']}, one take per scene)"
    return "recorded takes"


def elevenlabs_takes(
    voice_name: str, model: str, stability: float, similarity: float, speed: float
) -> None:
    """Write narration/scene_<id>.mp3 and its character timings for scenes that have no take yet.

    One continuous take per scene keeps the prosody natural; the character timestamps place the
    subtitles. The API key is read from ELEVENLABS_API_KEY and never stored. Delete a scene's
    .mp3 and .json to regenerate it.
    """
    import base64
    import urllib.error
    import urllib.request

    key = os.environ.get("ELEVENLABS_API_KEY")
    if not key:
        sys.exit("Set ELEVENLABS_API_KEY in this shell to generate ElevenLabs narration.")
    hdr = {
        "xi-api-key": key,
        "Content-Type": "application/json",
        "User-Agent": "portfolio-video/1.0",
    }

    def call(req):
        try:
            with urllib.request.urlopen(req) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            sys.exit(
                f"ElevenLabs {e.code} on {req.full_url.split('?')[0]}: "
                f"{e.read().decode(errors='replace')[:500]}"
            )

    voices = json.loads(
        call(urllib.request.Request("https://api.elevenlabs.io/v1/voices", headers=hdr))
    )["voices"]
    match = [v for v in voices if v["name"].strip().lower() == voice_name.strip().lower()]
    if not match:
        sys.exit(f"Voice {voice_name!r} not found. Voices: {[v['name'] for v in voices]}")
    vid = match[0]["voice_id"]
    scenes = json.loads((SRC / "narration.json").read_text(encoding="utf-8"))["scenes"]
    texts = [scene_text(sc) for sc in scenes]
    NARR.mkdir(exist_ok=True)
    settings = {
        "stability": stability,
        "similarity_boost": similarity,
        "style": 0.0,
        "use_speaker_boost": False,
        "speed": speed,
    }
    for i, sc in enumerate(scenes):
        mp3, js = NARR / f"scene_{sc['id']}.mp3", NARR / f"scene_{sc['id']}.json"
        if mp3.exists() and js.exists():
            continue
        body = {
            "text": texts[i],
            "model_id": model,
            "voice_settings": settings,
            "previous_text": texts[i - 1] if i else None,
            "next_text": texts[i + 1] if i + 1 < len(texts) else None,
        }
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{vid}/with-timestamps?output_format=mp3_44100_128"
        res = json.loads(
            call(
                urllib.request.Request(
                    url, data=json.dumps(body).encode(), headers=hdr, method="POST"
                )
            )
        )
        mp3.write_bytes(base64.b64decode(res["audio_base64"]))
        js.write_text(
            json.dumps({"text": texts[i], "alignment": res["alignment"]}), encoding="utf-8"
        )
        print(f"  ElevenLabs take for scene {sc['id']} written")
    (NARR / "voice.json").write_text(
        json.dumps(
            {
                "provider": "ElevenLabs",
                "voice": voice_name,
                "model_id": model,
                **settings,
                "takes": "one per scene, with character timestamps",
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def build_timeline(voice: str, rate: int) -> tuple[list[Scene], float, str]:
    spec = json.loads((SRC / "narration.json").read_text(encoding="utf-8"))
    scenes, t, sources = [], 0.0, set()
    for s in spec["scenes"]:
        cues = [Cue(c["id"], c["text"], c.get("caption", c["text"])) for c in s["cues"]]
        sc = Scene(s["id"], cues, start=t)
        t += LEAD
        mp3, js = NARR / f"scene_{s['id']}.mp3", NARR / f"scene_{s['id']}.json"
        if mp3.exists() and js.exists():
            sources.add(recorded_label())
            al = json.loads(js.read_text(encoding="utf-8"))
            text, st, en = (
                al["text"],
                al["alignment"]["character_start_times_seconds"],
                al["alignment"]["character_end_times_seconds"],
            )
            if text != scene_text(s):
                sys.exit(
                    f"Scene {s['id']}: narration.json changed; "
                    f"delete {mp3.name} and {js.name} to regenerate."
                )
            audio = decode(mp3)
            t0 = max(0.0, st[0] - 0.15)
            t1 = min(len(audio) / SR, en[-1] + 0.35)
            seg = edge_fades(audio[int(t0 * SR) : int(t1 * SR)], 30)
            pos = 0
            for cue, c in zip(cues, s["cues"], strict=True):
                i = text.index(c["text"], pos)
                j = i + len(c["text"]) - 1
                pos = j + 1
                cue.start, cue.end = t + st[i] - t0, t + en[j] - t0
            for m in re.finditer(r"[\w$'-]+", text):
                sc.words.append((m[0], t + st[m.start()] - t0))
            sc.segments.append((t, seg))
            t += len(seg) / SR
        else:
            for cue, c in zip(cues, s["cues"], strict=True):
                rec = next(
                    (p for e in ("wav", "mp3", "m4a") if (p := NARR / f"{c['id']}.{e}").exists()),
                    None,
                )
                sources.add("recorded clips" if rec else f"draft ({voice})")
                seg = trim_quiet(decode(rec or draft_tts(c["text"], voice, rate)))
                cue.start, cue.end = t + 0.1, t + len(seg) / SR - 0.1
                for m in re.finditer(r"[\w$'-]+", c["text"]):
                    k = m.start() / max(1, len(c["text"]))
                    sc.words.append((m[0], cue.start + k * (cue.end - cue.start)))
                sc.segments.append((t, seg))
                t += len(seg) / SR + GAP
            t -= GAP
        t += TAIL + float(s.get("hold", 0))
        sc.end = t
        scenes.append(sc)
    allc = [c for sc in scenes for c in sc.cues]
    for c, nxt in zip(allc, [*allc[1:], None], strict=True):
        c.show_end = c.end + 0.15 if nxt is None else min(c.end + 0.15, nxt.start - 0.04)
    return scenes, t, " + ".join(sorted(sources))


def write_narration(scenes: list[Scene], total: float) -> Path:
    buf = np.zeros(int(math.ceil(total * SR)) + SR, dtype=np.float32)
    for s in scenes:
        for t, seg in s.segments:
            i = int(round(t * SR))
            buf[i : i + len(seg)] += seg
    pcm = (np.clip(buf[: int(total * SR)], -1, 1) * 32767).astype(np.int16)
    out = CACHE / "narration_raw.wav"
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    clean = CACHE / "narration.wav"
    hp = ffpipe(["-i", out, "-af", "highpass=f=80"], None)
    den = nlmeans(np.frombuffer(hp, np.float32))
    ffpipe(["-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-ar", SR, "-c:a", "pcm_s16le", clean], den)
    return clean


def ts(t: float, sep: str) -> str:
    ms = round(t * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02}{sep}{ms:03}"


def write_subtitles(scenes: list[Scene]) -> None:
    """SRT and VTT: at most two lines of about 46 characters; longer cues are split in time."""
    import textwrap

    srt, vtt, n = [], ["WEBVTT", ""], 0
    for c in (c for s in scenes for c in s.cues):
        lines = textwrap.wrap(c.caption, 46)
        chunks = [lines[i : i + 2] for i in range(0, len(lines), 2)]
        total = sum(len(" ".join(ch)) for ch in chunks)
        t0, span = c.start, c.show_end - c.start
        for ch in chunks:
            t1 = t0 + span * len(" ".join(ch)) / total
            n += 1
            srt += [str(n), f"{ts(t0, ',')} --> {ts(t1, ',')}", *ch, ""]
            vtt += [f"{ts(t0, '.')} --> {ts(t1, '.')}", *ch, ""]
            t0 = t1
    (OUT / f"{NAME}.en.srt").write_text("\n".join(srt), encoding="utf-8")
    (OUT / f"{NAME}.en.vtt").write_text("\n".join(vtt), encoding="utf-8")



# ----------------------------------------------------------------------------- visuals
_img_cache: dict[str, Image.Image] = {}
PAD = 600
FILTER_ROW = (0, 60, 1199, 104)  # static renders draw the filter boxes as bare text: hidden


def fetch_captures() -> None:
    """Download the server-rendered static image of each published dashboard page (en-US)."""
    import io
    import urllib.request

    SHOTS.mkdir(parents=True, exist_ok=True)
    for name, (wb, view) in CAPTURES.items():
        url = (
            f"https://public.tableau.com/views/{wb}/{view}.png"
            "?:display_static_image=y&:showVizHome=n&:language=en-US"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "portfolio-video/1.0"})
        with urllib.request.urlopen(req, timeout=120) as r:
            im = Image.open(io.BytesIO(r.read())).convert("RGB")
        im.save(SHOTS / f"{name}.png", optimize=True)
        print(f"  {name}: {wb}/{view} {im.size}")


def source(name: str) -> Image.Image:
    """A dashboard capture, padded with its own edge colour so the camera can leave its edges."""
    if name not in _img_cache:
        im = Image.open(SHOTS / f"{name}.png").convert("RGB")
        hdr = im.getpixel((im.width - 6, 90))
        ImageDraw.Draw(im).rectangle(FILTER_ROW, fill=hdr)
        bg = Image.new(
            "RGB", (im.width + 2 * PAD, im.height + 2 * PAD), im.getpixel((4, im.height - 4))
        )
        bg.paste(im, (PAD, PAD))
        _img_cache[name] = bg
    return _img_cache[name]


LOGO = Image.open(SRC / "assets" / "sa-monogram-1024.png").convert("RGBA")
LOGO = LOGO.crop(LOGO.getbbox())
_logo_cache: dict[int, Image.Image] = {}


def logo(h: int) -> Image.Image:
    if h not in _logo_cache:
        _logo_cache[h] = LOGO.resize((round(LOGO.width * h / LOGO.height), h), Image.LANCZOS)
    return _logo_cache[h]


# panel (image viewport) geometry
PX, PY, PW, PH = 688, 168, 1136, 720
LX, LW = 96, 520  # left text column


@dataclass
class Cam:
    cx: float
    cy: float
    w: float


def cam_at(a: Cam, b: Cam, e: float) -> Cam:
    return Cam(lerp(a.cx, b.cx, e), lerp(a.cy, b.cy, e), lerp(a.w, b.w, e))


def cam_path(t: float, keys: list[tuple[float, Cam]], dur: float = 1.2) -> Cam:
    """Eased moves: keys are (start time, camera); each move lasts `dur` seconds."""
    cam = keys[0][1]
    for t0, nxt in keys[1:]:
        cam = cam_at(cam, nxt, ease((t - t0) / dur))
    return cam


def panel_view(name: str, cam: Cam, hl: list[tuple[tuple, float]]) -> Image.Image:
    """Image viewport with highlight boxes given in source pixels and opacity."""
    src = source(name)
    h = cam.w * PH / PW
    x0, y0 = cam.cx - cam.w / 2 + PAD, cam.cy - h / 2 + PAD
    view = src.resize((PW, PH), Image.BICUBIC, box=(x0, y0, x0 + cam.w, y0 + h))
    if any(a > 0 for _, a in hl):
        ov = Image.new("RGBA", (PW, PH), (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)
        k = PW / cam.w
        for (bx0, by0, bx1, by1), a in hl:
            if a <= 0:
                continue
            r = [(bx0 + PAD - x0) * k - 6, (by0 + PAD - y0) * k - 6]
            r += [(bx1 + PAD - x0) * k + 6, (by1 + PAD - y0) * k + 6]
            od.rounded_rectangle(r, radius=10, outline=(*hexrgb(BRONZE), round(255 * a)), width=5)
        view = Image.alpha_composite(view.convert("RGBA"), ov).convert("RGB")
    return view


def put_panel(img: Image.Image, view: Image.Image, label: str) -> None:
    img.paste(view, (PX, PY))
    d = ImageDraw.Draw(img)
    d.rectangle((PX - 1, PY - 1, PX + PW, PY + PH), outline=GRID, width=1)
    d.text((PX + PW, PY + PH + 12), label, font=mono(15), fill=MUTED, anchor="ra")


def chrome(img: Image.Image, d: ImageDraw.ImageDraw) -> None:
    lg = logo(46)
    img.paste(lg, (LX, 52), lg)
    x = LX + lg.width + 18
    d.text((x, 50), PROJECT, font=sans_sb(23), fill=FOREST)
    tracked(d, (x, 82), "SIGNAL & STRUCTURE", mono(15), MUTED, 0.18)
    label, f = "PUBLIC DATA  ·  ANM / ANP", mono_m(16)
    wch = f.getlength(label) + 0.16 * 16 * (len(label) - 1) + 40
    d.rounded_rectangle((W - 96 - wch, 56, W - 96, 92), radius=18, outline=FOREST, width=2)
    tracked(d, (W - 96 - wch / 2, 64), label, f, FOREST, 0.16, anchor="m")


def kicker(d, t, t0, num, label, y=210):
    a = fade(t, t0)
    tracked(d, (LX, y), f"{num}  {label}", mono_m(18), mix(BRONZE, IVORY, a), 0.2)


def text_block(d, t, t0, xy, text, f, color, width, lh=1.22, rise=14):
    a = fade(t, t0, 0.5)
    if a <= 0:
        return xy[1]
    x, y = xy
    y += (1 - a) * rise
    for line in wrap(text, f, width):
        d.text((x, y), line, font=f, fill=mix(color, IVORY, a))
        y += f.size * lh
    return y


def stat(d, t, t0, x, y, value, label, color=FOREST, size=64, width=LW):
    a = fade(t, t0, 0.5)
    if a <= 0:
        return
    y += (1 - a) * 12
    d.text((x, y), value, font=serif(size), fill=mix(color, IVORY, a))
    yy = y + size * 1.08
    for line in wrap(label, sans(21), width):
        d.text((x, yy), line, font=sans(21), fill=mix(MUTED, IVORY, a))
        yy += 28


def caption(d: ImageDraw.ImageDraw, scenes: list[Scene], T: float) -> None:
    for s in scenes:
        for c in s.cues:
            if c.start - 0.05 <= T <= c.show_end:
                a = min(fade(T, c.start - 0.05, 0.12), 1 - fade(T, c.show_end - 0.12, 0.12))
                f = sans_m(36)
                lines = wrap(c.caption, f, 1500)
                y = 1012 - len(lines) * 46
                for ln in lines:
                    d.text((W / 2, y), ln, font=f, fill=mix(FOREST, IVORY, a), anchor="ma")
                    y += 46
                return


def card(d, box, a: float) -> None:
    d.rectangle(box, fill=mix(APPBG, IVORY, a), outline=mix(GRID, IVORY, a))


def bn(v: float) -> str:
    return f"R$ {v / 1e9:,.1f} bn"


# ----------------------------------------------------------------------------- scenes
def mini_bars(d, f: Facts, box, grow: float, a: float) -> None:
    """National AMB sales by year, R$ bn nominal (amb_national_year.csv)."""
    x0, y0, x1, y1 = box
    d.text((x0, y0), "Mineral sales, R$ bn (nominal)", font=serif(30), fill=mix(FOREST, APPBG, a))
    tracked(d, (x1, y0 + 8), "ANM · AMB", mono_m(15), mix(MUTED, APPBG, a), 0.16, anchor="r")
    s = f.amb.loc[2010:2025] / 1e9
    top, bottom, lft, rgt = y0 + 70, y1 - 34, x0 + 52, x1
    vmax = 350.0
    for v in (0, 100, 200, 300):
        yy = bottom - (bottom - top) * v / vmax
        d.line((lft, yy, rgt, yy), fill=mix(GRID, APPBG, a), width=1)
        d.text((lft - 10, yy), f"{v}", font=mono(15), fill=mix(MUTED, APPBG, a), anchor="rm")
    n = len(s)
    step = (rgt - lft) / n
    for i, (yr, v) in enumerate(s.items()):
        g = ease((grow - i * 0.04) / 0.45)
        if g <= 0:
            continue
        bx = lft + step * i + step * 0.18
        yy = bottom - (bottom - top) * v * g / vmax
        col = FOREST if yr in (2010, 2025) else SAGE
        d.rectangle((bx, yy, bx + step * 0.64, bottom), fill=mix(col, APPBG, a))
        if yr in (2010, 2015, 2020, 2025):
            d.text((bx + step * 0.32, bottom + 8), str(yr), font=mono(14), fill=MUTED, anchor="ma")


def mini_oil(d, f: Facts, box, grow: float, a: float) -> None:
    """National oil, monthly daily average, million bbl/d (production_monthly.csv)."""
    x0, y0, x1, y1 = box
    d.text((x0, y0), "Oil output, million bbl/d", font=serif(30), fill=mix(FOREST, APPBG, a))
    tracked(d, (x1, y0 + 8), "ANP · MONTHLY", mono_m(15), mix(MUTED, APPBG, a), 0.16, anchor="r")
    o = f.oil[f.oil.period_date >= "2000-01-01"]
    top, bottom, lft, rgt = y0 + 70, y1 - 34, x0 + 52, x1
    vmax = 5.0
    for v in (0, 1, 2, 3, 4, 5):
        yy = bottom - (bottom - top) * v / vmax
        d.line((lft, yy, rgt, yy), fill=mix(GRID, APPBG, a), width=1)
        d.text((lft - 10, yy), f"{v}", font=mono(15), fill=mix(MUTED, APPBG, a), anchor="rm")
    t0, t1 = o.period_date.iloc[0], o.period_date.iloc[-1]
    span = (t1 - t0).days
    pts = [
        (lft + (rgt - lft) * (p - t0).days / span, bottom - (bottom - top) * v / 1e6 / vmax)
        for p, v in zip(o.period_date, o.oil_daily_avg_bbl, strict=True)
    ]
    for yr in (2000, 2010, 2020):
        x = lft + (rgt - lft) * (pd.Timestamp(f"{yr}-01-01") - t0).days / span
        d.text((x, bottom + 8), str(yr), font=mono(14), fill=MUTED, anchor="ma")
    k = max(2, int(len(pts) * ease(grow)))
    if grow > 0:
        d.line(pts[:k], fill=mix(FOREST, APPBG, a), width=3, joint="curve")
    if grow >= 1:
        x, y = pts[-1]
        d.ellipse((x - 7, y - 7, x + 7, y + 7), fill=BRONZE)


def sc_problem(img, d, s: Scene, t, f: Facts):
    chrome(img, d)
    kicker(d, t, 0.1, "01", "THE QUESTION")
    y = text_block(d, t, s.c(1) - 0.2, (LX, 262), "Where does the value", serif(56), FOREST, 900, 1.1)
    y = text_block(d, t, s.c(1) - 0.1, (LX, y), "come from, and how", serif(56), FOREST, 900, 1.1)
    text_block(d, t, s.c(1) + 0.3, (LX, y), "concentrated is it?", serif_i(56), BRONZE, 900, 1.1)
    text_block(
        d,
        t,
        0.5,
        (LX, 640),
        "Two analytics projects on official Brazilian open data: mining from the regulator ANM, "
        "oil and gas from the regulator ANP.",
        sans(23),
        MUTED,
        LW,
        1.4,
    )
    ga, gb = fade(t, s.w("mining") - 0.2, 0.5), fade(t, s.w("oil") - 0.2, 0.5)
    hh = (PH - 24) / 2
    for k, (a, fn, t0) in enumerate(((ga, mini_bars, s.w("mining")), (gb, mini_oil, s.w("oil")))):
        if a <= 0:
            continue
        yb = PY + k * (hh + 24) + (1 - a) * 18
        card(d, (PX, yb, PX + PW, yb + hh), a)
        fn(d, f, (PX + 36, yb + 26, PX + PW - 40, yb + hh - 14), (t - t0) / 1.6, a)


METHOD = [
    (
        "01  SOURCE",
        "Public open data",
        "ANM: AMB mineral sales 2010-2025 and CFEM royalties 2004-2026. ANP: monthly oil and gas "
        "production by state and location, 1997-2026. Raw files kept with SHA-256 manifests.",
    ),
    (
        "02  TRANSFORM",
        "SQL and Python",
        "DuckDB staging and marts with HHI, CR4 and Pareto shares. A modular pandas pipeline for "
        "trends, seasonality, volatility and the gas balance.",
    ),
    (
        "03  TEST & PUBLISH",
        "Tested, then published",
        "pytest checks on raw files, units and every extract. Nine dashboard pages on Tableau "
        "Public, in one design system.",
    ),
]


def sc_method(img, d, s: Scene, t, f: Facts):
    chrome(img, d)
    kicker(d, t, 0.1, "02", "DATA & METHOD")
    text_block(d, t, 0.2, (LX, 262), "Public records, tested end to end.", serif(46), FOREST, LW)
    rows = [
        ("PUBLIC", "ANM AMB: mineral sales by state", s.w("ANM")),
        ("PUBLIC", f"ANM CFEM: royalties, {f.cfem_rows} rows", s.w("royalties")),
        ("PUBLIC", "ANP: monthly oil and gas production", s.w("ANP")),
        ("NOMINAL", "R$ values not adjusted for inflation", s.w("ANP") + 0.6),
    ]
    for i, (tag, txt, t0) in enumerate(rows):
        a = fade(t, t0)
        if a <= 0:
            continue
        y = 440 + i * 52
        col = FOREST if tag == "PUBLIC" else BRONZE
        tracked(d, (LX, y + 3), tag, mono_m(15), mix(col, IVORY, a), 0.16)
        d.text((LX + 130, y), txt, font=sans(21), fill=mix(TEXT, IVORY, a))
    cw, gap = (PW - 2 * 28) / 3, 28
    starts = [s.w("Public") - 0.1, s.w("SQL") - 0.1, s.w("Tableau") - 0.3]
    foot = [
        ["AMB 2010-2025", "CFEM 2004-2026", "ANP 1997-2026"],
        ["sql/10 staging", "sql/20 marts", "src/oilgas/*.py"],
        [f"{f.tests[0]} + {f.tests[1]} tests pass", "4 + 5 Tableau pages", "public.tableau.com"],
    ]
    for i, (k, title, body) in enumerate(METHOD):
        a = fade(t, starts[i], 0.55)
        if a <= 0:
            continue
        x = PX + i * (cw + gap)
        y = PY + (1 - a) * 22
        card(d, (x, y, x + cw, y + PH), a)
        tracked(d, (x + 26, y + 28), k, mono_m(16), mix(BRONZE, IVORY, a), 0.18)
        yy = y + 64
        for ln in wrap(title, serif(32), cw - 52):
            d.text((x + 26, yy), ln, font=serif(32), fill=mix(FOREST, IVORY, a))
            yy += 38
        yy += 10
        for ln in wrap(body, sans(19), cw - 52):
            d.text((x + 26, yy), ln, font=sans(19), fill=mix(MUTED, IVORY, a))
            yy += 27
        by = y + PH - 150
        d.line((x + 26, by - 18, x + cw - 26, by - 18), fill=mix(GRID, IVORY, a))
        for j, ln in enumerate(foot[i]):
            d.text((x + 26, by + j * 34), ln, font=mono(18), fill=mix(FOREST, IVORY, a))


def sc_mining(img, d, s: Scene, t, f: Facts):
    chrome(img, d)
    kicker(d, t, 0.1, "03", "MINING  ·  ANM")
    text_block(
        d, t, 0.2, (LX, 262),
        f"Value {f.amb[2025] / f.amb[2010]:.1f}x in fifteen years, in nominal reais.",
        serif(46), FOREST, LW,
    )
    stat(
        d, t, s.w("sixty"), LX, 430, bn(f.amb[2025]),
        f"beneficiated mineral sales in 2025, from {bn(f.amb[2010])} in 2010 (peak "
        f"{bn(f.amb.max())} in {f.amb.idxmax()})",
        size=72,
    )
    stat(
        d, t, s.w("Iron"), LX, 640, f"{f.iron_share[2025] * 100:.1f}%",
        f"iron ore's share of 2025 value, down from {f.iron_share[2021] * 100:.1f}% in 2021",
        color=BRONZE, size=72,
    )
    full = Cam(600, 395, 1230)
    left = Cam(360, 330, 720)
    mix_ = Cam(600, 500, 1200)
    cam = cam_path(t, [(0, full), (s.w("sixty") - 0.4, left), (s.w("Iron") - 0.3, mix_)])
    hl = [
        ((100, 488, 132, 538), fade(t, s.w("sixty")) * (1 - fade(t, s.w("Iron") - 0.4))),
        ((652, 333, 684, 538), fade(t, s.w("two")) * (1 - fade(t, s.w("Iron") - 0.4))),
        ((28, 122, 299, 214), fade(t, s.w("billion")) * (1 - fade(t, s.w("Iron") - 0.4))),
        ((610, 122, 881, 214), fade(t, s.w("Iron") + 0.6)),
        ((30, 630, 1128, 652), fade(t, s.w("fifty") - 0.1)),
    ]
    put_panel(img, panel_view("mining_overview", cam, hl), "TABLEAU PUBLIC  ·  1 · EXECUTIVE OVERVIEW")


def sc_concentration(img, d, s: Scene, t, f: Facts):
    chrome(img, d)
    kicker(d, t, 0.1, "04", "CONCENTRATION  ·  CFEM 2025")
    text_block(d, t, 0.2, (LX, 262), "Who pays, and where it is collected.", serif(46), FOREST, LW)
    top2 = f.muni.head(2)
    stat(
        d, t, s.w("Vale"), LX, 430, f"{f.conc_iron.cr1_pct:.1f}%",
        f"of iron ore royalties paid by VALE S.A. (legal entity); iron ore HHI "
        f"{f.conc_iron.hhi:,.0f}",
        color=BRONZE, size=72,
    )
    stat(
        d, t, s.w("municipalities"), LX, 640,
        f"{top2.cfem_brl.sum() / f.muni.cfem_brl.sum() * 100:.1f}%",
        f"of all CFEM collected in Canaã dos Carajás and Parauapebas, PA ({len(f.muni):,} "
        "municipalities collect CFEM)",
        size=72,
    )
    text_block(d, t, s.w("total"), (LX, 830), "CFEM is a royalty, not revenue.", sans_m(21), FOREST, LW)
    full = Cam(600, 470, 1230)
    pareto = Cam(308, 630, 600)
    muni = Cam(893, 630, 600)
    cam = cam_path(t, [(0, full), (s.w("Vale") - 0.5, pareto), (s.w("municipalities") - 0.6, muni)])
    hl = [
        ((96, 485, 575, 511), fade(t, s.w("Vale")) * (1 - fade(t, s.w("municipalities") - 0.6))),
        ((610, 483, 1158, 520), fade(t, s.w("thirty") - 0.2)),
    ]
    put_panel(img, panel_view("mining_market", cam, hl), "TABLEAU PUBLIC  ·  3 · MARKET STRUCTURE")


def dq_chart(d, f: Facts, box, grow: float, dup_a: float, gone: float) -> None:
    """CFEM collected per month, 2023-2024, R$ M; the Feb 2024 duplicates stacked in bronze."""
    x0, y0, x1, y1 = box
    d.text((x0, y0), "CFEM collected per month, R$ M", font=serif(32), fill=FOREST)
    d.text(
        (x0, y0 + 46),
        "All substances, 2023-2024. Bronze: identical repeated lines in the February 2024 export.",
        font=sans(19),
        fill=MUTED,
    )
    m = f.cfem_month.loc["2023-01-01":"2024-12-01"] / 1e6
    top, bottom, lft, rgt = y0 + 130, y1 - 50, x0 + 70, x1 - 10
    vmax = 1000.0
    ys = lambda v: bottom - (bottom - top) * v / vmax  # noqa: E731
    for v in range(0, 1001, 250):
        d.line((lft, ys(v), rgt, ys(v)), fill=GRID, width=1)
        d.text((lft - 12, ys(v)), f"{v:,}", font=mono(16), fill=MUTED, anchor="rm")
    step = (rgt - lft) / len(m)
    for i, (p, v) in enumerate(m.items()):
        g = ease((grow - i * 0.025) / 0.4)
        bx = lft + step * i + step * 0.15
        bw = step * 0.7
        if p.month == 1:
            d.text((bx, bottom + 10), str(p.year), font=mono(16), fill=MUTED)
        if g <= 0:
            continue
        feb24 = p == pd.Timestamp("2024-02-01")
        d.rectangle((bx, ys(v * g), bx + bw, bottom), fill=FOREST if feb24 else SAGE)
        if feb24 and dup_a > 0:
            yt = ys(v + f.dup_removed / 1e6)
            if gone < 1:
                d.rectangle((bx, yt, bx + bw, ys(v)), fill=mix(BRONZE, APPBG, dup_a * (1 - gone)))
            if gone > 0:
                for yy in range(int(yt), int(ys(v)), 12):
                    d.line((bx, yy, bx + bw, yy), fill=mix(BRONZE, APPBG, gone * 0.6), width=1)
                d.rectangle((bx, yt, bx + bw, ys(v)), outline=mix(BRONZE, APPBG, gone), width=2)
            lab = f"+R$ {f.dup_removed / 1e6:.1f} M duplicates"
            d.text((bx + bw + 14, yt + 2), lab, font=sans_sb(18), fill=mix(BRONZE, APPBG, dup_a))
            if gone > 0:
                d.text(
                    (bx + bw + 14, yt + 28),
                    "removed by rule T13",
                    font=sans(18),
                    fill=mix(FOREST, APPBG, gone),
                )


def sc_quality(img, d, s: Scene, t, f: Facts):
    chrome(img, d)
    kicker(d, t, 0.1, "05", "DATA QUALITY")
    text_block(d, t, 0.2, (LX, 262), "A check that changed a finding.", serif(46), FOREST, LW)
    stat(
        d, t, s.w("thirteen") - 0.1, LX, 430,
        f"+{growth(f, 2024, f.dup_removed) * 100:.1f}%",
        "2024 royalty growth if the February duplicates stayed in",
        color=BRONZE, size=72,
    )
    stat(
        d, t, s.w("removes"), LX, 640, f"+{growth(f, 2024) * 100:.1f}%",
        f"corrected 2024 growth: rule T13 drops identical repeats when they exceed 5% of a "
        f"month (R$ {f.dup_removed / 1e6:.1f} M)",
        size=72,
    )
    card(d, (PX, PY, PX + PW, PY + PH), 1)
    dq_chart(
        d, f, (PX + 40, PY + 36, PX + PW - 40, PY + PH - 10),
        grow=t / 1.4,
        dup_a=fade(t, s.w("Duplicate"), 0.5),
        gone=fade(t, s.w("removes"), 0.6),
    )


def sc_energy(img, d, s: Scene, t, f: Facts):
    chrome(img, d)
    kicker(d, t, 0.1, "06", "OIL & GAS  ·  ANP")
    text_block(d, t, 0.2, (LX, 262), "Record output, and where the gas goes.", serif(46), FOREST, LW)
    rec = f.oil.loc[f.oil.daily_avg.idxmax()]
    stat(
        d, t, s.w("four"), LX, 430, f"{rec.oil_daily_avg_bbl / 1e6:.2f} M bbl/d",
        f"oil, September 2026, provisional ({rec.daily_avg:,.0f} m³/d; 1 m³ = 6.28981 bbl)",
        size=62,
    )
    stat(
        d, t, s.w("reinjected"), LX, 640, f"{f.reinj[2025] * 100:.1f}%",
        f"of the gas produced in 2025 was reinjected, from {f.reinj[2010] * 100:.1f}% in 2010",
        color=BRONZE, size=72,
    )
    tg = s.w("gas") - 0.5
    cam_o = cam_path(t, [(0, Cam(600, 395, 1230)), (s.w("record") - 0.4, Cam(560, 330, 1150))])
    hl_o = [
        ((28, 122, 299, 214), fade(t, s.w("four") - 0.2)),
        ((1050, 292, 1135, 350), fade(t, s.w("record"))),
    ]
    a = fade(t, tg, 0.6)
    view = panel_view("oil_overview", cam_o, hl_o) if a < 1 else None
    if a > 0:
        cam_g = cam_path(t, [(tg, Cam(600, 395, 1230)), (s.w("nineteen") - 0.8, Cam(410, 272, 820))])
        hl_g = [((28, 228, 445, 250), fade(t, s.w("nineteen") - 0.2))]
        gas = panel_view("oil_gas_use", cam_g, hl_g)
        view = gas if view is None else Image.blend(view, gas, a)
    label = "4 · NATURAL GAS UTILIZATION" if a > 0.5 else "1 · PRODUCTION OVERVIEW"
    put_panel(img, view, f"TABLEAU PUBLIC  ·  {label}")


def sc_close(img, d, s: Scene, t, f: Facts):
    a = fade(t, 0.15, 0.6)
    if a > 0:
        lg = logo(150).copy()
        lg.putalpha(lg.getchannel("A").point(lambda v: round(v * a)))
        img.paste(lg, (W // 2 - lg.width // 2, 210), lg)
    d.text((W / 2, 400), PROJECT, font=serif(96), fill=mix(FOREST, IVORY, a), anchor="ma")
    rw = 160 * ease((t - 0.4) / 0.6)
    if rw > 0:
        d.rectangle((W / 2 - rw / 2, 548, W / 2 + rw / 2, 552), fill=BRONZE)
    b = fade(t, s.w("Signal") - 0.1)
    tracked(
        d, (W / 2, 578), "SIGNAL & STRUCTURE", mono_m(28), mix(FOREST, IVORY, b), 0.3, anchor="m"
    )
    d.text(
        (W / 2, 640),
        "SQL (DuckDB), Python and Tableau Public on Brazilian mining, oil and gas open data",
        font=sans(24),
        fill=mix(MUTED, IVORY, b),
        anchor="ma",
    )
    c = fade(t, s.c(1))
    d.text(
        (W / 2, 724),
        f"{REPO}   ·   dashboards on Tableau Public (stephany.alves)",
        font=mono(22),
        fill=mix(MUTED, IVORY, c),
        anchor="ma",
    )
    d.text(
        (W / 2, 770),
        "Public data from ANM and ANP. Nominal R$; 2026 values provisional. "
        "Findings describe the data and do not establish causes.",
        font=sans_m(22),
        fill=mix(BRONZE, IVORY, c),
        anchor="ma",
    )


SCENES = {
    "problem": sc_problem,
    "method": sc_method,
    "mining": sc_mining,
    "concentration": sc_concentration,
    "quality": sc_quality,
    "energy": sc_energy,
    "close": sc_close,
}


def scene_frame(s: Scene, T: float, f: Facts) -> Image.Image:
    img = Image.new("RGB", (W, H), IVORY)
    d = ImageDraw.Draw(img)
    SCENES[s.id](img, d, s, T - s.start, f)
    return img


def frame(scenes: list[Scene], T: float, f: Facts, captions: bool) -> Image.Image:
    i = next((k for k, s in enumerate(scenes) if s.end > T), len(scenes) - 1)
    s = scenes[i]
    img = scene_frame(s, T, f)
    if i > 0 and T - s.start < XFADE:
        prev = scene_frame(scenes[i - 1], T, f)
        img = Image.blend(prev, img, ease((T - s.start) / XFADE))
    if captions:
        caption(ImageDraw.Draw(img), scenes, T)
    return img


# ----------------------------------------------------------------------------- outputs
def thumbnail(f: Facts) -> None:
    img = Image.new("RGB", (W, H), IVORY)
    d = ImageDraw.Draw(img)
    chrome(img, d)
    tracked(d, (LX, 222), "DATA STORYTELLING", mono_m(20), BRONZE, 0.2)
    y = 272
    for ln, fnt, col in (
        ("Where Brazil's", serif(80), FOREST),
        ("resource value", serif(80), FOREST),
        ("comes from", serif_i(80), BRONZE),
    ):
        d.text((LX, y), ln, font=fnt, fill=col)
        y += 90
    for i, ln in enumerate(
        (
            "ANM mining and ANP oil & gas open data.",
            "SQL, Python and tests behind every figure.",
            "Two dashboards on Tableau Public.",
        )
    ):
        d.text((LX, y + 40 + i * 42), ln, font=sans(27), fill=MUTED)
    put_panel(img, panel_view("mining_overview", Cam(600, 395, 1230), []), "")
    img.save(OUT / f"{NAME}-thumbnail.png", optimize=True)



def render(scenes, total, f, captions, out: Path, audio: Path) -> None:
    n = int(round(total * FPS))
    tmp = out.with_suffix(".partial.mp4")
    cmd = [
        FF,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{W}x{H}",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-i",
        str(audio),
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        "libx264",
        "-preset",
        "slow",
        "-crf",
        "18",
        "-profile:v",
        "high",
        "-level",
        "4.1",
        "-x264-params",
        "colorprim=bt709:transfer=bt709:colormatrix=bt709",
        "-pix_fmt",
        "yuv420p",
        "-g",
        str(FPS * 2),
        "-bf",
        "2",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-colorspace",
        "bt709",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        "-t",
        f"{n / FPS:.3f}",
        "-movflags",
        "+faststart",
        str(tmp),
    ]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert p.stdin
    for k in range(n):
        p.stdin.write(frame(scenes, k / FPS, f, captions).tobytes())
        if k % (FPS * 5) == 0:
            print(f"  {k / FPS:5.1f}s / {total:.1f}s", flush=True)
    p.stdin.close()
    if p.wait():
        sys.exit("ffmpeg failed")
    try:
        os.replace(tmp, out)
    except PermissionError:
        sys.exit(
            f"{out.name} is open in another program; close it and rename {tmp.name} to {out.name}."
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--draft-voice", default="Microsoft Zira Desktop")
    ap.add_argument("--draft-rate", type=int, default=0)
    ap.add_argument(
        "--elevenlabs-voice", help="generate missing takes with this ElevenLabs voice name"
    )
    ap.add_argument("--elevenlabs-model", default="eleven_multilingual_v2")
    ap.add_argument("--stability", type=float, default=0.55)
    ap.add_argument("--similarity", type=float, default=0.7)
    ap.add_argument(
        "--speed", type=float, default=1.12, help="ElevenLabs speaking speed (0.7 to 1.2)"
    )
    ap.add_argument("--fetch-captures", action="store_true", help="re-download the dashboard images")
    ap.add_argument("--stills", action="store_true", help="write key frames to .cache/stills only")
    ap.add_argument(
        "--no-captions",
        action="store_true",
        help="also render a version without burned-in captions",
    )
    a = ap.parse_args()
    if a.fetch_captures:
        fetch_captures()
    f = load_facts()
    check_narration(f)
    if a.elevenlabs_voice:
        elevenlabs_takes(a.elevenlabs_voice, a.elevenlabs_model, a.stability, a.similarity, a.speed)
    scenes, total, source_ = build_timeline(a.draft_voice, a.draft_rate)
    print(f"narration: {source_}; duration {total:.2f} s")
    if a.stills:
        st = CACHE / "stills"
        st.mkdir(parents=True, exist_ok=True)
        for s in scenes:
            for k, T in enumerate((s.start + 0.2, (s.start + s.end) / 2, s.end - 0.1)):
                frame(scenes, T, f, True).save(st / f"{s.id}_{k}.png")
        thumbnail(f)
        return
    audio = write_narration(scenes, total)
    write_subtitles(scenes)
    thumbnail(f)
    render(scenes, total, f, True, OUT / f"{NAME}.mp4", audio)
    if a.no_captions:
        render(scenes, total, f, False, OUT / f"{NAME}-nocaptions.mp4", audio)
    (OUT / f"{NAME}.render.json").write_text(
        json.dumps(
            {
                "duration_s": round(total, 3),
                "fps": FPS,
                "size": [W, H],
                "narration": source_,
                "cues": [
                    {"id": c.id, "start": round(c.start, 3), "end": round(c.end, 3)}
                    for s in scenes
                    for c in s.cues
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print("done")


if __name__ == "__main__":
    main()
