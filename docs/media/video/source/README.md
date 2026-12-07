# Portfolio video: sources and rendering

Builds `../brazil-resources-intelligence-portfolio.mp4`, its subtitles (`.en.srt`, `.en.vtt`),
the 1920x1080 thumbnail and `../brazil-resources-intelligence-portfolio.render.json` (cue
timings and the narration source). The script, with the source of every figure, is
`../brazil-resources-intelligence-portfolio-script.md`.

## Files

| File | Role |
|---|---|
| `narration.json` | Script: scenes and cues. One cue is one subtitle. `caption` overrides the subtitle text (for example "R$ 61 bn" for "sixty-one billion reais"). |
| `build_video.py` | Checks the spoken figures against the data, builds the timeline from the takes, draws every frame (Pillow) and encodes with ffmpeg. |
| `narration/scene_<id>.mp3` + `.json` | One ElevenLabs take per scene with its character timestamps (voice "Stephany's clone", `eleven_multilingual_v2`, speed 1.12). `voice.json` records the settings. |
| `assets/tableau/*.png` | Static images of the published Tableau Public pages (see below). |
| `assets/sa-monogram-1024.png` | SA monogram, rasterized and unmodified (same file as the FlowForge SLP and Mine-to-Port Planning copies). |
| `.cache/` | Decoded audio, review stills and logs (ignored by git). |

Visual inputs: the four dashboard captures, and charts drawn from the Tableau extracts the
pipelines already wrote (`mining-intelligence/tableau/data/*.csv`,
`oil-gas-intelligence/tableau/data/*.csv`): mineral sales by year, national oil output, and
monthly CFEM around the February 2024 duplicate export. Words in the takes drive the timing of
on-screen elements (each highlight appears when its figure is spoken).

### Dashboard captures

`python docs/media/video/source/build_video.py --fetch-captures` downloads, for each page, the
image Tableau Public renders on its server
(`https://public.tableau.com/views/<workbook>/<view>.png?:display_static_image=y&:language=en-US`):
Executive Overview and Market Structure (`Brazilian_Mining_Performance`), Production Overview and
Natural Gas Utilization (`Brazilian_Oil_Gas_Production`). The en-US request gives US number
separators (281.7, 4,710,975), which the repository screenshots, taken in a pt-BR locale, do not
have. The static renderer draws the filter boxes as bare text, so the build paints that one
header row (y 60 to 104) in the header colour; the rest of each image is unchanged.

## Requirements

- Python 3.11 or later with Pillow, numpy, pandas and imageio-ffmpeg (ffmpeg comes with
  imageio-ffmpeg). DuckDB and the project pipelines are not needed: the video reads the extracts
  already committed.
- Fonts installed: IBM Plex Sans, IBM Plex Mono and Newsreader.
- Windows, for the draft voice only (System.Speech). Recorded takes work anywhere.

## Narration with ElevenLabs

Set the key in your own shell (it is read from the environment and never written to disk), then
generate the missing takes and render in one step:

```powershell
$env:ELEVENLABS_API_KEY = [Environment]::GetEnvironmentVariable('ELEVENLABS_API_KEY','User')
python docs/media/video/source/build_video.py --elevenlabs-voice "Stephany's clone"
```

Each scene is read as one continuous take (endpoint `with-timestamps`, `mp3_44100_128`, with the
neighbouring scenes' text as context), so the voice keeps its rhythm across sentences; the
character timestamps place each subtitle. Options: `--elevenlabs-model` (default
`eleven_multilingual_v2`), `--stability` (0.55), `--similarity` (0.7), `--speed` (1.12); style
0, speaker boost off. Existing takes are kept; delete `narration/scene_<id>.mp3` and `.json` to
regenerate a scene. If a scene's text in `narration.json` changes, the build stops until its take
is regenerated.

## Rendering

```powershell
python docs/media/video/source/build_video.py              # video, subtitles, thumbnail
python docs/media/video/source/build_video.py --stills     # review frames in .cache/stills
python docs/media/video/source/build_video.py --no-captions # also a version without burned-in captions
```

The build first runs `check_narration`: 13 checks that recompute every spoken figure (and the
key on-screen ones) from the committed extracts and docs and stop the build if one no longer
holds. Rerun the project pipelines (see the main README) before the video if the data changes.

Timing follows the takes: each scene adds 0.4 s before its take and 0.45 s after it (plus `hold`
where set), with 0.4 s crossfades and 30 ms fades at every audio edge. Subtitles end before the
next one starts.

Audio clean-up: high-pass at 80 Hz, a light non-local-means denoiser that removes the voice
clone's microphone hiss in pauses, and loudness normalization to −16 LUFS (true peak −1.5 dB).
The denoiser is ffmpeg's `anlmdn` (s=0.0005, p=0.002, r=0.006, m=15) reimplemented in numpy
(`nlmeans`), because `anlmdn` in the bundled ffmpeg 9.0.2 crashes intermittently with heap
corruption on Windows; against `anlmdn`'s own output the numpy version gives a correlation of
0.99999 and the same pause noise.

The MP4 uses `+faststart` for web playback. The render writes `*.partial.mp4` and then replaces
the final file; close any player that has the MP4 open first.
