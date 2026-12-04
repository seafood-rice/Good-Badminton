# Good-Badminton: AI Badminton Hawk-Eye System 🏸

<div align="center">

[![GitHub stars](https://img.shields.io/github/stars/yo-WASSUP/Good-Badminton?style=social)](https://github.com/yo-WASSUP/Good-Badminton/stargazers)
[![GitHub forks](https://img.shields.io/github/forks/yo-WASSUP/Good-Badminton?style=social)](https://github.com/yo-WASSUP/Good-Badminton/network/members)
[![GitHub license](https://img.shields.io/github/license/yo-WASSUP/Good-Badminton)](https://github.com/yo-WASSUP/Good-Badminton/blob/main/LICENSE)
[![RedNote](https://img.shields.io/badge/RedNote-ff2442)](https://www.xiaohongshu.com/explore/6a37b1d20000000011016229?xsec_token=ABod3wXBTiDppp6W2Ou0QHlu2eotUkeu27-ha64nFRR74=&xsec_source=pc_user)

**A computer-vision toolkit for badminton match video analysis**

[中文](README.md) | [English](README_EN.md)

</div>

## 🎬 Preview

![Good-Badminton analysis preview](assets/demo_en.gif)

Video preview: `assets/demo_en.mp4`.

## 🆕 Changelog

- **2026-06-23**: Added automatic court boundary detection.
- **2026-06-20**: Initial open-source release.
- **2026-06-17**: Project documentation cleanup.
- **Current version**: Supports player pose detection, shuttlecock detection, court coordinate mapping, trajectory statistics, heatmaps, scatter plots, and annotated video output.
- **Experimental features**: Hit-point analysis and stroke statistics are still under active iteration and are mainly intended for research and secondary development.

## 🔮 Roadmap

- [x] Frame-by-frame badminton match video analysis
- [x] RTMPose / RTMO / YOLO Pose model support
- [x] YOLO shuttlecock detection model integration
- [x] Manual court annotation and court coordinate mapping
- [x] Player movement trajectory, speed, distance, and rally statistics
- [x] Chinese / English visualization text
- [x] Heatmap, scatter plot, and detection data export
- [ ] More stable hit-point recognition
- [ ] More accurate shuttlecock detection model
- [ ] More complete stroke statistics
- [x] Automatic court keypoint detection
- [ ] Batch video analysis workflow

---

## ✨ Features

- **Player pose detection** - Supports RTMPose, RTMO, and Ultralytics YOLO Pose for human keypoint and skeleton detection.
- **Shuttlecock detection** - Uses a YOLO model to detect shuttlecock positions and draw trajectories in the output video.
- **Court coordinate mapping** - Manually annotates court keypoints and maps image coordinates to standard badminton court coordinates.
- **Player position tracking** - Tracks upper-court and lower-court players separately and records movement trajectories.
- **Rally detection** - Detects rally start/end states from continuous court-view matching and records rally IDs in overlays and detection data.
- **Motion statistics** - Computes movement distance, current speed, maximum speed, and rally counts.
- **Visual output** - Generates annotated videos with skeletons, trajectories, statistics, and court trajectory overlays.
- **Position charts** - Automatically generates player position heatmaps and scatter plots.
- **Chinese / English display** - Switch visualization text with `--language zh/en`.
- **Local execution** - Videos, models, and analysis outputs stay on your local machine.
- **Stroke technique analysis** - Detects stroke types, analyzes key joint angles, generates biomechanical scores and improvement suggestions.
- **Intelligent training plan** - Generates progressive multi-week training plans targeting detected weaknesses, with on-court and at-home exercises.
- **Match strategy report** - After a match analysis finishes, a local LLM writes a coaching and scouting report (singles and doubles, English and Chinese) from the measured facts. Every claim cites its numbers and is checked against them. It appears in the Strategy tab of Match details; see [Match strategy report](#match-strategy-report-docker-and-ollama).
- **Stroke correction and retraining** - Correct detected strokes from the video; corrections apply at once and retrain the stroke classifier on demand, keeping a new model only if it scores at least as well. See [Correcting strokes](#correcting-strokes-and-retraining-the-classifier).

> 📄 For training data, metrics, and licensing notes behind the racket detector and AI form-scoring models, see the [model cards](docs/model-cards.md).

## 🎯 Stroke Technique Analysis

Enable technique analysis to automatically detect stroke types, analyze key joint angles, generate biomechanical scores with improvement suggestions, and create personalized training plans.

Stroke types come from one learned classifier that recognises 12 types (short serve, long serve, clear, lift, smash, drop, net shot, block, cross-court net, net rush, drive, push, plus unknown), grouped into 7 groups: serve, clear, drop, net, lift, drive, and smash. The model is trained with `scripts/train_stroke_classifier.py` and installed as `weights/stroke-classifier.pt` and `weights/stroke-classifier.json`; use `--stroke-model` to point at another path. Older results can be re-labelled with `python -m badminton_analysis.stroke.relabel <result_dir>`.

### Enabling Technique Analysis

Add the `--analyze-technique` flag to the command line:

```bash
python main.py --video-path videos/demo.mp4 --analyze-technique
```

#### Optional Parameters

- `--racket-model weights/yolo11s-racket.pt` — Path to a YOLO racket detection model. **Optional**: If not provided or the file does not exist, the system automatically falls back to a kinematic inference method that estimates racket position from elbow and wrist keypoints. Technique analysis still works (with slightly lower precision).
- `--dominant-hand right|left` — Player's racket hand (default `right`).

### Output Files

When technique analysis is enabled, the following files are generated in `outputs/<video_name>/`:

| File | Description |
|------|---|
| `strokes.jsonl` | Biomechanical report for each detected stroke (stroke type, overall score, per-joint scores, weaknesses with descriptions, strengths) |
| `technique_summary.json` | Match-level summary: stroke counts by type, average scores, recurring weaknesses |
| `training_plan.json` | Generated when requested via Web UI; a progressive multi-week plan targeting detected weaknesses |

### Web UI Technique Panel

After analysis completes with `--analyze-technique`, the results page displays a **Technique Analysis** panel featuring:

- **Stroke list** — All detected strokes with overall scores
- **Stroke detail** — Key joint angles vs. ideal ranges, improvement suggestions
- **Match summary** — Stroke type statistics, average scores, recurring weaknesses
- **Training plan** — Multi-week progressive plan targeting detected weaknesses, toggleable on-court/at-home modes, regenerate button

### Supported Stroke Types

- High Clear
- Smash
- Drop Shot
- Serve

### Notes

- Racket detection is **optional**. If `--racket-model` is not provided or the file does not exist, the system automatically uses kinematic inference (estimating racket position from elbow and wrist keypoints).
- Biomechanical reference ranges in `badminton_analysis/analysis/reference_ranges.py` are indicative first-release starting values and can be tuned to match your training objectives.
- Biomechanical scores are based on key joint angles including shoulder, elbow, wrist, hip, knee, and ankle.

## 🧍 Posture Drill — Repetition Practice Mode

In addition to match analysis, the system supports a **single-player posture drill mode** for practicing a single stroke type repeatedly and receiving real-time feedback.

### What Is Posture Drill

- **Court-free practice** — No need to annotate a court; ideal for daily training and at-home drills
- **Single stroke focus** — Choose one stroke type (High Clear, Smash, Drop Shot, or Serve) and repeat it multiple times
- **Side-view format** — Film from a **side / profile view** to capture key joint angles clearly
- **Automatic segmentation** — The system automatically detects each repetition from wrist-speed peaks in the swing motion; no manual marking required
- **Optional shuttlecock** — If a shuttlecock is visible in the video, the system uses it to refine the stroke contact moment; shadow practice (no ball) is also supported

### Enabling Posture Drill

Use the command-line tool `main_posture.py`:

```bash
python main_posture.py --video-path videos/drill.mov --stroke-type high_clear --dominant-hand right
```

#### Required Parameters

- `--video-path` — Input video path
- `--stroke-type` — Stroke type: `high_clear` (High Clear) / `smash` (Smash) / `drop_shot` (Drop Shot) / `serve` (Serve)

#### Optional Parameters

- `--dominant-hand` — Racket hand: `right` (right-handed) or `left` (left-handed), default `right`
- `--output-dir` — Output directory, default `outputs/<video_name>/posture`
- `--ball-model` — Shuttlecock detection model path, optional
- `--display` — Show OpenCV preview window, default `false`

### Output Files

When posture drill analysis completes, the output directory `outputs/<video_name>/posture/` contains:

| File | Description |
|------|---|
| `detect_<video_name>.mp4` | Annotated video with live joint-angle overlay |
| `drill_reps.jsonl` | Biomechanical report for each repetition (per-joint-angle scores, weaknesses with suggestions) |
| `drill_summary.json` | Drill summary: rep count, mean/best/worst score, consistency (standard deviation of per-rep scores; lower = more consistent), recurring weaknesses |
| `training_plan.json` | Generated when requested via Web UI; progressive training plan targeting detected weaknesses |

### Web UI Posture Drill Panel

Select **🧍 Posture Drill** from the top mode switch to enter the drill workflow:

1. **Choose stroke type and dominant hand** — High Clear, Smash, Drop Shot, or Serve; left-handed or right-handed
2. **Upload video and analyze** — No court annotation needed; the system automatically detects repetitions
3. **Review drill results** —
   - **Repetition list** — All detected reps with score badges
   - **Rep details** — Click a rep to see its key joint angles, comparison with ideal ranges, and improvement suggestions
   - **Drill summary** — Overall score, consistency, recurring weaknesses
4. **Generate training plan** — Supports **on-court / at-home** toggle; can be regenerated

### Supported Stroke Types

Same as match mode: High Clear, Smash, Drop Shot, Serve.

### Skeleton Overlay and Pose Model Selection

Posture drill mode supports a **human skeleton overlay** that draws skeletal structure and keypoints in real time on the output video. You can choose from different pose model families via the command line:

```bash
python main_posture.py --video-path videos/drill.mov --stroke-type high_clear \
  --pose-family rtmpose --pose-mode balanced
```

#### Pose Model Families

- `yolo-pose` (default) — Ultralytics YOLO Pose, built into YOLOv11
- `rtmpose` — Two-stage RTMPose model, more accurate
- `rtmo` — Lightweight one-stage RTM model

#### Optional Parameters

- `--pose-family` — Model family: `yolo-pose` / `rtmpose` / `rtmo` (default `yolo-pose`)
- `--pose-mode` — Processing mode for RTMPose/RTMO (only applicable to these two families):
  - `lightweight` — Lightweight, prioritizes speed
  - `balanced` — Balanced mode (default), tradeoff between speed and accuracy
  - `performance` — Performance mode, larger model, higher accuracy but slower

RTMPose/RTMO ONNX weights download automatically on first run (same as match mode).

> 💡 **Web UI Model Selection**: In the Web UI Posture Drill panel, you can select the model family and processing mode from dropdown menus without memorizing command-line arguments.

### Notes

- **Side-view is the tuned/supported view for this release**; other camera angles (front, rear, etc.) are future work
- Biomechanical reference ranges are shared with match mode and based on key joint angles (shoulder, elbow, wrist, hip, knee, ankle, etc.)

### 📊 Professional Coach Report — Tri-Lingual Versions

Upon completion of posture drill analysis, the system automatically generates a **professional coach report** that correlates every biomechanical finding to shot-quality impact (power, accuracy, consistency, and injury risk). The report includes an overall verdict, strengths, weaknesses (measured values vs. ideal ranges + why it affects performance + corrective drills), a per-repetition data table, and a targeted training plan. Reports are automatically generated in **three languages**:

- **English**
- **Traditional Chinese (繁體)**
- **Simplified Chinese (简体)**

#### Output Files

Reports are generated in `outputs/<video_name>/posture/` and include:

| File | Description |
|------|---|
| `coach_report_en.json` | English coach report (structured data) |
| `coach_report_en.html` | English coach report (web version) |
| `coach_report_en.pdf` | English coach report (PDF, if weasyprint is installed) |
| `coach_report_zh-Hant.json` | Traditional Chinese coach report (structured data) |
| `coach_report_zh-Hant.html` | Traditional Chinese coach report (web version) |
| `coach_report_zh-Hant.pdf` | Traditional Chinese coach report (PDF, if weasyprint is installed) |
| `coach_report_zh-Hans.json` | Simplified Chinese coach report (structured data) |
| `coach_report_zh-Hans.html` | Simplified Chinese coach report (web version) |
| `coach_report_zh-Hans.pdf` | Simplified Chinese coach report (PDF, if weasyprint is installed) |

> 📝 **PDF Generation is Best-Effort** — PDF support requires the optional `weasyprint` library. If not installed, the system still generates JSON and HTML versions; PDF is skipped without error. Traditional Chinese PDF glyph rendering depends on CJK fonts installed on your system.

#### Web UI Coach Report Panel

After analysis completes, the results page displays a **Coach Report** panel featuring:

- **Language switcher** — Instantly toggle between EN / 繁體 / 简体 without page reload
- **Download links** — Download HTML version or PDF version (PDF only shown if generation succeeded)
- **Content overview** — Overall verdict, shot strengths, areas for improvement, key weaknesses with corresponding corrective drills, per-repetition score table, multi-week training plan

#### Optional LLM Prose Polish

By default, the coach report is generated entirely from a carefully curated built-in knowledge base and **runs completely offline with no external service calls**. Optionally, you can use an LLM to add human-friendly prose polish to report text sections (numbers and scores are never changed):

```bash
python main_posture.py --video-path videos/drill.mov --stroke-type high_clear \
  --report-llm claude:claude-opus-4-1-20250805
```

#### Supported LLM Providers

- **Anthropic Claude** — Format: `claude:<model_id>` (e.g., `claude:claude-opus-4-1-20250805`)
- **OpenAI** — Format: `openai:<model_id>` (e.g., `openai:gpt-4o`)
- **Google Gemini** — Format: `google:<model_id>` (e.g., `google:gemini-2.0-flash`)
- **Local Compatible Endpoint** — Format: `local:<base_url>` (e.g., `local:http://localhost:8000`) with no authentication required

#### Authentication Mechanism

**Important**: The system **does not implement** any login, OAuth flow, or subscription payment. Instead, it reuses credentials already stored by each provider's official CLI tool (e.g., Claude Code), or reads API keys from environment variables, or uses local authentication-free endpoints:

- **Anthropic (Claude)** — Reuses Claude Code login credentials; or environment variable `ANTHROPIC_API_KEY`
- **OpenAI** — Environment variable `OPENAI_API_KEY`
- **Google Gemini** — Environment variable `GOOGLE_API_KEY`
- **Local endpoint** — No authentication required

If `--report-llm` is not specified or credentials are unavailable, the system uses the default offline knowledge base. The LLM is only used for optional prose polish and never changes any report data or scores.

#### Examples

```bash
# Default offline mode, no LLM calls
python main_posture.py --video-path videos/drill.mov --stroke-type high_clear

# Use Claude for prose polish (requires Claude Code login or ANTHROPIC_API_KEY environment variable)
python main_posture.py --video-path videos/drill.mov --stroke-type high_clear \
  --report-llm claude:claude-opus-4-1-20250805

# Use local OpenAI-compatible endpoint (no credentials needed)
python main_posture.py --video-path videos/drill.mov --stroke-type high_clear \
  --report-llm local:http://localhost:8000
```

## Requirements

- Python 3.8+
- FFmpeg available in system `PATH`
- Shuttlecock YOLO detection weight, downloaded from [GitHub Releases](https://github.com/yo-WASSUP/Good-Badminton/releases/latest)

## Performance Requirements and Reference Speed

Recommended setup:

- GPU with 6GB+ VRAM. More VRAM helps with higher-resolution videos and larger pose models.
- 16GB+ system RAM.
- SSD storage for output videos, `detections.jsonl`, and visualization images.
- CPU execution is supported, but pose detection and shuttlecock detection will be much slower. It is best suited for short clips or feature checks.

Actual speed depends on the GPU, video resolution, pose model, preview display, and audio export settings.

For a 720p video with `--pose-family yolo-pose --yolo-pose-model yolo11n-pose.pt` and `weights/yolo11s-ball.pt`, GPU timing logs are typically close to:

```text
pose 0.02s, shuttlecock 0.02s, shuttle draw 0.00s, players draw 0.01s, court draw 0.00s
```

Use `--performance-stats` to print a compact timing summary about every 5 seconds and identify whether the bottleneck is pose inference, shuttlecock detection, or drawing.

## 🚀 Installation

> 🐳 Prefer containers? Jump to [Docker](#-docker).

The default dependencies use CPU PyTorch and ONNX Runtime.

### Windows

```bash
python -m venv .venv
.\.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### Linux / macOS

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### GPU Acceleration (Windows / NVIDIA)

Prerequisites:

- NVIDIA driver installed, and `nvidia-smi` works correctly.
- CUDA 12.1 PyTorch wheels are recommended.

PowerShell:

```bash
.\.venv\Scripts\activate

pip uninstall -y torch torchvision onnxruntime onnxruntime-gpu
pip install torch==2.5.1+cu121 torchvision==0.20.1+cu121 --index-url https://download.pytorch.org/whl/cu121
pip install onnxruntime-gpu==1.20.1
```

Verify GPU availability:

```bash
python -c "import torch; print('torch:', torch.__version__); print('cuda:', torch.cuda.is_available()); print('gpu:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'not available')"
python -c "import onnxruntime as ort; print(ort.__version__); print(ort.get_available_providers())"
```

Expected output includes:

```text
cuda: True
CUDAExecutionProvider
```

> Note: after installing GPU ONNX Runtime, `pip check` may report `rtmlib requires onnxruntime, which is not installed`. If provider verification shows `CUDAExecutionProvider`, do not reinstall CPU `onnxruntime`, because it may overwrite the GPU package.

Switch back to CPU dependencies:

```bash
pip install --force-reinstall -r requirements.txt
```


## 🐳 Docker

The whole application (Flask UI, analysis pipeline, FFmpeg) ships as one image, so the Docker host needs no Python or FFmpeg.

### Prerequisites

- Docker Engine or Docker Desktop with Compose v2 (`docker compose`, 2.24+ recommended).
- **GPU (default):** NVIDIA driver plus the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html) (Docker Desktop with WSL2 needs nothing extra). Check with `docker run --rm --gpus all ubuntu nvidia-smi`.
- No GPU? Use the CPU override file below.

### Start

```bash
git clone https://github.com/seafood-rice/Good-Badminton.git
cd Good-Badminton

# 1. Download model weights into ./weights (skips files already there)
docker compose --profile tools run --rm fetch-weights

# 2. Build and start (GPU)
python scripts/docker_build.py          # builds origin/main, never this checkout
docker compose up -d

# No GPU: layer the CPU override on top
python scripts/docker_build.py --cpu
docker compose -f docker-compose.yml -f docker-compose.cpu.yml up -d
```

Open http://localhost:5050. Put videos in `./videos` (or drag and drop them in the page).

```bash
docker compose logs -f app     # follow logs
docker compose down            # stop and remove the container (data is kept)
```

### Verify the GPU

```bash
docker compose exec app python -c "import torch, onnxruntime as ort; print(torch.cuda.is_available(), ort.get_available_providers())"
```

Expect `True` and `CUDAExecutionProvider` in the output.

### Data and configuration

| Host folder | In container | Contents |
|---|---|---|
| `./videos` | `/app/videos` | Input videos |
| `./outputs` | `/app/outputs` | Analysis results, annotated video, reports |
| `./data` | `/app/data` | Library tags, athlete profiles |
| `./weights` | `/app/weights` | Model weights (`.pt` / `.onnx`, never baked into the image) |

- Optional trained models (racket detector, AI form score, stroke classifier, TrackNet, hit detector) are picked up automatically when placed in `./weights`; no rebuild needed.
- Change the port: `GB_PORT=8080 docker compose up -d`.
- Reuse existing folders: set `GB_STATE_DIR=/path/to/dir` in a `.env` file and `videos/ outputs/ data/ weights/` are mounted from there (default: the repo folder).
- The GPU image uses CUDA 12.1 PyTorch and `onnxruntime-gpu==1.20.2` (1.20.1 has no Python 3.12 wheel; otherwise the same recipe as the GPU section above); the CPU image uses the CPU pins from `requirements.txt`, which is left unchanged.
- The container runs as root to avoid bind-mount permission problems on Windows and Docker Desktop; on Linux hosts, files created in `outputs/` are owned by root.
- The server listens on all interfaces. Every route except the sign-in page needs a signed-in session (an emailed link; the owner creates accounts). First run: `python -m badminton_analysis.auth.migrate --owner-email <your email>`; see the [pilot accounts runbook](docs/runbooks/pilot-accounts.md).

### Match strategy report (Docker and Ollama)

Each finished match analysis queues a strategy report job. It needs an OpenAI-compatible LLM endpoint; the default is [Ollama](https://ollama.com) on the Docker host, which the compose file reaches through `host.docker.internal`. Pull the model once on the host: `ollama pull qwen3.8:27b`.

| Variable | Default in Docker | Purpose |
|---|---|---|
| `GB_STRATEGY_LLM_URL` | `http://host.docker.internal:11434/v1` | LLM endpoint |
| `GB_STRATEGY_LLM_MODEL` | `qwen3.8:27b` | Model name served by Ollama |
| `GB_STRATEGY_REPORT` | `on` | Set `off` to disable the report and its auto-queue |

More settings (`GB_STRATEGY_LLM_KEY`, `GB_STRATEGY_LLM_TIMEOUT`, `GB_STRATEGY_LANGS`) and an optional `strategy` object in `data/settings.json` are described in the design spec. A report problem (Ollama down, model missing) never changes the match job's status; the Strategy tab shows the reason and any fallback text.

The report also has a **Rally tactics** part: how effective each stroke type was (effective / neutral / ineffective / unknown), the opening 3-shot exchanges and who gained the advantage, active play time and rally lengths. Openings and sequences need complete shot lists, so they get much better once strokes are corrected (below).

### Correcting strokes and retraining the classifier

On Match details, the **Strokes** block under the rally summary lists the detected shots of the selected rally (or of the whole video in the all-shots view). Click a shot to jump the video to it, then press a key: a stroke-type key (shown on the buttons), `P` swap player, `X` not a hit, `?` unsure, `Enter` confirm and go to the next shot. "Add missed shot here" adds a shot at the current video time. Corrections are saved to `data/stroke_labels/<stem>.json`, apply to the stats and the strategy report at once, and survive a re-analysis. Mark each match **train** or **test**; test matches are only used to measure accuracy.

The **Stroke model** card on the Pipeline page shows the current model's accuracy on your test matches and the label counts. **Retrain** unlocks at 50 new train labels and 20 labelled test shots. A new model is kept only if it scores at least as well as the current one on the same test shots; every match is then relabelled with your corrections kept. **Roll back** restores the previous model. Weights and history live in `weights/` (a mounted volume in Docker).

### Scoring format and learned rally models

Each match has a **scoring format** in the match editor: BWF 21x3 (the default: 21 points, win by 2, capped at 30, ends change after each game and at 11 in the third), one game to 30 (first to 30 wins, ends change at 15), 15x3 (15 points; win-by and cap editable), or custom. Rally-outcome checks against the recorded result use it, and a result that is impossible under the format is accepted with a warning.

The **Rally model** card on the Pipeline page trains two models from your point labels (the Point block): a rally segmenter (where points end, from the hit sequence) and a winner decoder (the score sequence under the match's format, with each signal's reliability learned from your labels). Each is measured leave-one-match-out and kept only if it beats today's behaviour: the segmenter's point-end F1 must reach the swing segmenter's, the decoder needs >= 85 % precision and at least as many correct winners as the rule cascade. Retrain unlocks with 2 labelled matches of 20+ points each and 20 new point labels. A kept model re-segments every finished match offline. Until a model is kept, analyses behave exactly as before.

## 📝 Usage


### First Run Workflow

1. Prepare the input video and shuttlecock detection weight.
2. Run the basic command:

```bash
python main.py --video-path videos/demo.mp4
```

3. If `--template-path` is not provided, the program opens a file picker for a court template image. Usually, choose a stable frame with clear court lines.
4. The program first tries to detect the court boundary automatically and saves `outputs/<video_name>/auto_court_preview.png`. Press Enter/Y in the preview window to accept it, or press M/R/Esc to switch to manual four-corner annotation.
5. If manual annotation is used, follow the prompt at the top of the image and click the four court corners in order: top-left, top-right, bottom-right, bottom-left.

![Court annotation example](assets/label_court_example.png)

6. After the four points are selected, the window shows a green court box and a blue pose-detection ROI. The ROI is generated automatically from the court area.
7. The annotation is saved to `outputs/<video_name>/court_annotations.txt`. Re-running with the same output directory reuses this file.
8. After analysis finishes, check `outputs/<video_name>/detect_<video_name>.mp4`, `detections.jsonl`, and `position_visualizations/`.

Why four court points are required:

- The four corners establish the mapping from image coordinates to standard badminton court coordinates.
- Player filtering mainly depends on court coordinates, which helps remove spectators, referees, and people outside the court.
- Upper/lower court player assignment, movement distance, speed, rally statistics, heatmaps, and scatter plots all depend on this mapping.
- Rally detection uses court template matching: consecutive court-view frames start a rally, and consecutive non-court-view frames end it.
- The pose ROI only reduces the inference area and improves speed. It is automatically expanded from the court area.
- Shuttlecock detection still runs on the full frame, with basic filtering based on the horizontal court range plus padding.

If the video angle, crop, or template image changes, delete the corresponding `court_annotations.txt` and annotate the four points again.


### Pose Model Selection

```bash
# Default: two-stage RTMPose balanced
python main.py --video-path videos/demo.mp4 --pose-family rtmpose --pose-mode balanced

# Lighter one-stage RTMO
python main.py --video-path videos/demo.mp4 --pose-family rtmo --pose-mode lightweight

# Use Ultralytics YOLO Pose
python main.py --video-path videos/demo.mp4 --pose-family yolo-pose --yolo-pose-model yolo11n-pose.pt
```

RTMPose / RTMO modes:

- `lightweight`: prioritizes speed.
- `balanced`: default tradeoff between speed and quality.
- `performance`: larger model, slower, usually better for detection quality.

### Common Arguments

```text
--video-path                 Input video path, required
--output-dir                 Output directory, default outputs/<video_name>
--ball-model                 YOLO shuttlecock detection model path, default weights/yolo11s-ball.pt
--pose-family                Pose model family: rtmpose, rtmo, or yolo-pose
--pose-mode                  RTMPose / RTMO mode: lightweight, balanced, performance
--yolo-pose-model            YOLO pose model path or model name, default yolo11n-pose.pt
--template-path              Court template image path; opens a file picker if omitted
--pose-roi true|false                Show pose-detection ROI box, default true
--display true|false                 Show OpenCV preview window, default true
--skeletons true|false               Show human skeletons, default true
--player-trajectories true|false     Show player trajectories, default true
--court-trajectory true|false        Show court trajectory overlay, default true
--shuttlecock-trajectory true|false  Show shuttlecock trajectory, default true
--player-stats true|false            Show player statistics, default true
--performance-stats                  Print performance timings
--save-images                        Save processed frame images
--visualize-positions true|false     Generate heatmaps and scatter plots, default true
--audio true|false                   Keep original video audio, default true
--language {zh,en}                   Visualization language
--analyze-technique                  Enable stroke technique analysis (disabled by default)
--racket-model                       Path to YOLO racket detection model; optional, kinematic inference is used if not provided
--stroke-model                        Path to stroke classifier weights; optional
--dominant-hand                      Player's racket hand: right or left (default right)
```

## 📊 Outputs

Default output directory: `outputs/<video_name>/`.

- `metadata.json`: metadata for video, models, court annotation, and output files.
- `detections.jsonl`: per-frame detection records, including rally ID, players, hands, court coordinates, speed, and shuttlecock coordinates.
- `detect_<video_name>.mp4`: annotated output video with skeletons, trajectories, statistics, and rally IDs.
- `court_annotations.txt`: cached court annotation coordinates.
- `position_visualizations/heatmaps/`: player position heatmaps.
- `position_visualizations/scatter_plots/`: player position scatter plots.

### Position Visualization Examples

| Heatmap | Scatter Plot |
| --- | --- |
| ![Player position heatmap example](assets/match_heatmap_en.png) | ![Player position scatter plot example](assets/match_scatter_en.png) |

## 🧩 Project Structure

```text
main.py              # CLI entry and argument parsing; keeps python main.py ... usage
badminton_analysis/
├── system.py        # Main video analysis pipeline: BadmintonAnalysisSystem
├── court/           # Court annotation and coordinate mapping
├── data/            # JSON / JSONL output
├── detection/       # Shuttlecock detection and pose detection
├── media/           # Video/audio processing
├── tracking/        # Player tracking
├── stroke/          # Stroke detection and classification
├── analysis/        # Biomechanical analysis and scoring
├── training/        # Training plan generation
└── visualization/   # Video overlays, statistics charts, and position plots
```

## Acknowledgements

Thanks to the RTMPose, RTMO, and OpenMMLab ecosystem for the pose-estimation foundations, and to [Tau-J/rtmlib](https://github.com/Tau-J/rtmlib) for the lightweight pose-estimation runtime.

Thanks to [Ultralytics](https://github.com/ultralytics/ultralytics) for the YOLO object-detection algorithms and tooling.

Thanks to [yastrebksv/TrackNet](https://github.com/yastrebksv/TrackNet) for organizing and releasing badminton datasets, which provided important references for shuttlecock detection and trajectory analysis in this project.

## 📄 License

Project code and `weights/yolo11s-ball.pt` are licensed under Apache License 2.0. RTMPose / RTMO / YOLOX ONNX weights provided in Releases come from the OpenMMLab / RTMPose ecosystem, are used under their upstream Apache License 2.0, and retain their original attribution.

## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=yo-WASSUP/Good-Badminton&type=Date)](https://www.star-history.com/#yo-WASSUP/Good-Badminton&Date)

