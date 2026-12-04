"""Measure what one analysed match costs in GPU time (commercialisation Phase 0).

Spec: docs/superpowers/specs/2026-11-22-kestrel-commercialisation-design.md section 6, Phase 0.
Results: docs/superpowers/plans/2026-12-03-commercialisation-phase0-results.md.

Three measurements, each appending one record per run to a JSON file:

  run       cut a clip from each source video, downscale it to each short-side height (and
            optionally a lower frame rate), then time the match pipeline the app runs:
            court_detect.py -> main.py -> the H.264 re-encode. Also records whether the court
            was found with no manual marking and how usable the output is.
  strategy  time the strategy report (main_strategy.py, local Ollama) on a COPY of an
            analysed match, so the owner's report is never overwritten. Ollama cold/warm
            state is read before each run.
  court     auto court detection only (CPU, seconds per video), at several heights, compared
            with the owner's manual corners when they exist.
  summary   print the records of a results file as markdown tables.

By default every step runs inside the live ``kestrel`` container (``docker exec``), the
environment real analyses use; ``--container ''`` runs it with this Python instead (a cloud
box without Docker). Work files live in ``/tmp/phase0`` inside the container, never under
the shared ``outputs/`` (the app scans that folder), and are deleted after each run.

The script never pauses or stops anyone's job. Before each timed run it waits until the
app's job slots are empty and the GPU has been quiet for ``--idle-sec`` seconds; it records
the slots and GPU samples during the run so contention is visible in the results.

Examples:
  python scripts/measure_pipeline_cost.py run --source K:/kestrel/videos/DJI_..._0003_D.mp4 \
      --start 60 --duration 120 --heights 2160 1080 720 --out phase0.json
  python scripts/measure_pipeline_cost.py strategy --result-dir K:/kestrel/outputs/DJI_..._0009_D \
      --repeat 2 --out phase0.json
  python scripts/measure_pipeline_cost.py court --video K:/kestrel/videos/IMG_1270.mov --out phase0.json
  python scripts/measure_pipeline_cost.py summary phase0.json
"""
import argparse
import ast
import datetime as dt
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTAINER_WORK = "/tmp/phase0"
CONTAINER_ROOT = "/app"
OLLAMA_URL = "http://localhost:11434"
# An auto court within 3 % of the frame diagonal of the owner's corners counts as the right court.
COURT_MATCH_DIAG = 0.03


# --------------------------------------------------------------------------- helpers

def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _get_json(url, timeout=5):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def _state_outputs():
    base = os.environ.get("GB_STATE_DIR")
    return Path(base) / "outputs" if base else ROOT / "outputs"


def probe(path):
    """Width, height (as displayed, rotation applied), fps, duration, codec of a video."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=codec_name,width,height,r_frame_rate:stream_side_data=rotation:format=duration",
         "-of", "json", str(path)], capture_output=True, text=True, check=True)
    info = json.loads(out.stdout)
    st = info["streams"][0]
    num, den = st["r_frame_rate"].split("/")
    rot = 0
    for side in st.get("side_data_list", []) or []:
        if "rotation" in side:
            rot = int(side["rotation"])
    w, h = int(st["width"]), int(st["height"])
    if abs(rot) % 180 == 90:
        w, h = h, w
    return {"width": w, "height": h, "fps": round(float(num) / float(den), 3),
            "duration_sec": round(float(info["format"]["duration"]), 3),
            "codec": st["codec_name"], "rotation": rot}


def host_info(container):
    gpu = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total",
                          "--format=csv,noheader"], capture_output=True, text=True)
    commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
                            capture_output=True, text=True)
    info = {"gpu": gpu.stdout.strip(), "cpu": platform.processor(), "os": platform.platform(),
            "logical_cpus": os.cpu_count(), "script_commit": commit.stdout.strip()}
    if container:
        img = subprocess.run(["docker", "inspect", container, "--format",
                              "{{.Config.Image}} {{.Image}}"], capture_output=True, text=True)
        info["container"] = container
        info["container_image"] = img.stdout.strip()
        cpus = subprocess.run(["docker", "exec", container, "nproc"], capture_output=True, text=True)
        info["container_cpus"] = cpus.stdout.strip()
    return info


class Runner:
    """Runs a command inside the container (docker exec) or on this host."""

    def __init__(self, container):
        self.container = container
        self.root = CONTAINER_ROOT if container else str(ROOT)
        self.python = "python" if container else sys.executable
        self.work = CONTAINER_WORK if container else str(Path(tempfile.gettempdir()) / "phase0")

    def argv(self, args):
        return (["docker", "exec", "-w", self.root, self.container] + list(args)
                if self.container else list(args))

    def run(self, args, timeout=None):
        return subprocess.run(self.argv(args), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout,
                              cwd=None if self.container else self.root)

    def popen(self, args, log_fh):
        return subprocess.Popen(self.argv(args), stdout=log_fh, stderr=subprocess.STDOUT,
                                cwd=None if self.container else self.root)

    def sh(self, script, timeout=None):
        return self.run(["sh", "-c", script] if self.container else
                        ["bash", "-c", script], timeout=timeout)

    def put(self, host_path, dest):
        if self.container:
            self.sh(f"mkdir -p '{os.path.dirname(dest)}'")
            subprocess.run(["docker", "cp", str(host_path), f"{self.container}:{dest}"], check=True,
                           capture_output=True)
        else:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copy2(host_path, dest)

    def read_text(self, path):
        if self.container:
            r = self.run(["cat", path])
            return r.stdout if r.returncode == 0 else None
        try:
            return Path(path).read_text(encoding="utf-8")
        except OSError:
            return None

    def write_text(self, path, text):
        if self.container:
            p = subprocess.run(["docker", "exec", "-i", self.container, "sh", "-c", f"cat > '{path}'"],
                               input=text, text=True, capture_output=True)
            p.check_returncode()
        else:
            Path(path).write_text(text, encoding="utf-8")

    def exists(self, path):
        if self.container:
            return self.run(["test", "-e", path]).returncode == 0
        return Path(path).exists()

    def rm(self, path):
        if self.container:
            self.run(["rm", "-rf", path])
        else:
            shutil.rmtree(path, ignore_errors=True) if Path(path).is_dir() else Path(path).unlink(missing_ok=True)

    def py(self, code, *args, timeout=600):
        r = self.run([self.python, "-c", code, *args], timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError(f"python helper failed: {r.stderr[-800:]}")
        return json.loads(r.stdout.strip().splitlines()[-1])


class GpuSampler:
    """Samples whole-GPU utilisation, memory and power once a second (nvidia-smi -l 1)."""

    def __init__(self):
        self.samples = []
        self._proc = None
        self._thread = None

    def start(self):
        self._proc = subprocess.Popen(
            ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,power.draw",
             "--format=csv,noheader,nounits", "-l", "1"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()
        return self

    def _read(self):
        for line in self._proc.stdout:
            parts = [p.strip() for p in line.split(",")]
            try:
                self.samples.append((time.time(), float(parts[0]), float(parts[1]), float(parts[2])))
            except (ValueError, IndexError):
                continue

    def stop(self):
        if self._proc:
            self._proc.terminate()
            self._proc.wait(timeout=10)

    def window(self, t0, t1):
        return [s for s in self.samples if t0 <= s[0] <= t1]

    @staticmethod
    def stats(samples):
        if not samples:
            return {"samples": 0}
        util = [s[1] for s in samples]
        dt_s = 1.0  # one sample per second
        return {"samples": len(samples), "util_mean_pct": round(statistics.fmean(util), 1),
                "util_busy_sec": round(sum(u / 100.0 for u in util) * dt_s, 1),
                "mem_max_mib": max(s[2] for s in samples),
                "mem_min_mib": min(s[2] for s in samples),
                "power_mean_w": round(statistics.fmean(s[3] for s in samples), 1),
                "energy_wh": round(sum(s[3] for s in samples) * dt_s / 3600.0, 2)}


def app_slots(app_url):
    snap = _get_json(f"{app_url}/api/jobs/slots") if app_url else None
    if not snap:
        return None
    return {"running": len(snap.get("running") or []), "queued": len(snap.get("queued") or [])}


def other_containers_busy(skip, min_cpu=20.0):
    """Other Docker containers above min_cpu % CPU (a sign of GPU or CPU contention)."""
    try:
        r = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}} {{.CPUPerc}}"],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    busy = {}
    for line in r.stdout.splitlines():
        name, _, cpu = line.rpartition(" ")
        try:
            val = float(cpu.rstrip("%"))
        except ValueError:
            continue
        if name and name != skip and val >= min_cpu:
            busy[name] = val
    return busy


def wait_until_idle(sampler, app_url, idle_sec, util_max, max_wait, mem_max=None):
    """Block until the app runs no job and, for idle_sec, the GPU stayed under util_max % and (when
    mem_max is set) under mem_max MiB used. The memory check catches an idle but resident model (an
    Ollama LLM) or a paused job that keeps its VRAM, either of which would slow the timed run."""
    t_start = time.time()
    while True:
        slots = app_slots(app_url)
        busy_app = bool(slots and (slots["running"] or slots["queued"]))
        recent = sampler.window(time.time() - idle_sec, time.time())
        quiet = (bool(recent) and len(recent) >= idle_sec * 0.8
                 and max(s[1] for s in recent) <= util_max
                 and (mem_max is None or max(s[2] for s in recent) <= mem_max))
        if not busy_app and quiet:
            return {"waited_sec": round(time.time() - t_start), "baseline": GpuSampler.stats(recent),
                    "app_slots": slots}
        if time.time() - t_start > max_wait:
            return {"waited_sec": round(time.time() - t_start), "timed_out": True,
                    "baseline": GpuSampler.stats(recent), "app_slots": slots}
        time.sleep(5)


def append_record(out_path, record):
    out_path = Path(out_path)
    doc = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {"records": []}
    doc["records"].append(record)
    out_path.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  -> appended to {out_path}", flush=True)


# --------------------------------------------------------------------------- clips

def make_clip(src, dest, start, duration, height, fps):
    """Cut [start, start+duration] of src; scale its short side to height unless it is native."""
    info = probe(src)
    short = min(info["width"], info["height"])
    native = height >= short and not fps
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-i", str(src)]
    if duration:
        cmd += ["-t", str(duration)]
    if native:
        cmd += ["-c", "copy"]  # the source itself: same codec and bitrate the user uploaded
    else:
        h = min(height, short)
        portrait = info["height"] > info["width"]
        scale = f"scale={h}:-2" if portrait else f"scale=-2:{h}"
        vf = scale + (f",fps={fps}" if fps else "")
        cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k"]
    cmd.append(str(dest))
    t0 = time.time()
    subprocess.run(cmd, check=True)
    clip = probe(dest)
    clip["transcode_sec"] = round(time.time() - t0, 1)
    clip["native_copy"] = native
    clip["size_mb"] = round(Path(dest).stat().st_size / 2**20, 1)
    return info, clip


def owner_annotations(src, outputs_dir, src_info, clip):
    """The owner's court corners for src scaled to the clip, or None."""
    path = Path(outputs_dir) / Path(src).stem / "court_annotations.txt"
    if not path.is_file():
        return None
    lines = path.read_text(encoding="utf-8").splitlines()
    corners = ast.literal_eval(lines[0].split("=", 1)[1].strip())  # same format system.py reads
    mid = ast.literal_eval(lines[2].split("=", 1)[1].strip())
    sx = clip["width"] / src_info["width"]
    sy = clip["height"] / src_info["height"]
    scaled = [[int(x * sx), int(y * sy)] for x, y in corners]
    return {"corners": scaled, "mid_height": int(mid * sy),
            "text": (f"corners={scaled}\nroi_corners=[(0, 0), ({clip['width'] - 1}, {clip['height'] - 1})]\n"
                     f"mid_height={int(mid * sy)}\n")}


def corner_error(auto, owner, width, height):
    """Largest auto-vs-owner corner distance as a fraction of the frame diagonal."""
    if not auto or not owner:
        return None
    diag = (width ** 2 + height ** 2) ** 0.5
    return round(max(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
                     for a, b in zip(auto, owner)) / diag, 4)


# --------------------------------------------------------------------------- run

USABILITY_PY = r"""
import json, sys, os
d = sys.argv[1]
out = {}
n = both = one = shuttle = 0
with open(os.path.join(d, 'detections.jsonl'), encoding='utf-8') as fh:
    for line in fh:
        rec = json.loads(line)
        n += 1
        players = rec.get('players') or {}
        seen = sum(1 for p in players.values() if p and p.get('image'))
        both += seen >= 2
        one += seen >= 1
        if (rec.get('shuttlecock') or {}).get('image'):
            shuttle += 1
out['frames'] = n
out['both_players_frac'] = round(both / n, 3) if n else 0
out['any_player_frac'] = round(one / n, 3) if n else 0
out['shuttle_yolo_frac'] = round(shuttle / n, 3) if n else 0
def load(name):
    try:
        with open(os.path.join(d, name), encoding='utf-8') as fh:
            return json.load(fh)
    except Exception:
        return None
rs = load('rally_segments.json') or {}
det = rs.get('detection') or {}
out['rallies'] = len(rs.get('rallies') or [])
out['rally_signal'] = det.get('signal')
out['rally_degraded'] = det.get('degraded')
out['court_view_pass_frac'] = (det.get('court_view') or {}).get('pass_frac')
hits = load('hits.json') or {}
out['hits'] = len(hits.get('hits') or [])
out['hit_source'] = hits.get('source')
out['shuttle_coverage_in_play'] = hits.get('shuttle_coverage_in_play')
st = load('strokes.json') or {}
out['strokes'] = len(st.get('strokes') or [])
print(json.dumps(out))
"""


def _weights(runner):
    w = f"{runner.root}/weights"
    found = {}
    for flag, name, sidecar in (("--racket-model", "yolo11n-racket.pt", None),
                                ("--stroke-model", "stroke-classifier.pt", "stroke-classifier.json"),
                                ("--tracknet-model", "tracknet.pt", None),
                                ("--inpaintnet-model", "inpaintnet.pt", None),
                                ("--hit-model", "hit-detector.pt", "hit-detector.json")):
        if runner.exists(f"{w}/{name}") and (sidecar is None or runner.exists(f"{w}/{sidecar}")):
            found[flag] = f"{w}/{name}"
        elif flag == "--racket-model" and runner.exists(f"{w}/yolo11s-racket.pt"):
            found[flag] = f"{w}/yolo11s-racket.pt"  # app.py _racket_weights accepts either
    return found


def main_cmd(runner, clip, template, out_dir, args):
    """The main.py command api_analyze builds (app.py), with the owner's usual options."""
    w = f"{runner.root}/weights"
    cmd = [runner.python, "main.py", "--video-path", clip, "--template-path", template,
           "--output-dir", out_dir, "--display", "false", "--language", "en",
           "--pose-family", args.pose_family,
           "--yolo-pose-model", f"{w}/yolo11n-pose.pt", "--ball-model", f"{w}/yolo11s-ball.pt",
           "--visualize-positions", "true", "--performance-stats",
           "--analysis-quality", args.quality, "--match-format", args.match_format]
    if not args.no_technique:
        cmd.append("--analyze-technique")
    if args.tracknet_mode:
        cmd += ["--tracknet-mode", args.tracknet_mode]
    for flag, path in _weights(runner).items():
        cmd += [flag, path]
    return cmd


def run_one(runner, sampler, src, height, fps, args, work_host):
    label = (f"p0_{Path(src).stem.replace(' ', '_')[:40]}_{height}p{int(fps) if fps else ''}"
             f"{'_' + args.pose_family if args.pose_family != 'rtmpose' else ''}"
             f"{'_' + args.tracknet_mode if args.tracknet_mode else ''}")
    print(f"\n== {label}", flush=True)
    host_clip = work_host / f"{label}.mp4"
    src_info, clip = make_clip(src, host_clip, args.start, args.duration, height, fps)
    print(f"  clip {clip['width']}x{clip['height']} {clip['fps']} fps {clip['duration_sec']} s "
          f"{clip['codec']} {clip['size_mb']} MB", flush=True)

    work = f"{runner.work}/{label}"
    out_dir = f"{work}/out"
    rclip = f"{work}/{label}.mp4"
    runner.rm(work)
    runner.sh(f"mkdir -p '{out_dir}'")
    runner.put(host_clip, rclip)
    template = f"{runner.root}/templates/_auto_{label}.png"
    rec = {"kind": "run", "label": label, "source": str(src), "source_info": src_info, "clip": clip,
           "start_sec": args.start, "height": height, "fps_override": fps,
           "options": {"pose_family": args.pose_family, "quality": args.quality,
                       "match_format": args.match_format, "technique": not args.no_technique,
                       "court": args.court, "tracknet_mode": args.tracknet_mode or "weight"},
           "started": _now()}
    try:
        rec["idle_wait"] = wait_until_idle(sampler, args.app_url, args.idle_sec, args.idle_util,
                                           args.max_wait, args.idle_mem_mib)
        t0 = time.time()
        r = runner.run([runner.python, "court_detect.py", rclip, out_dir], timeout=600)
        t_court = time.time()
        auto = None
        try:
            auto = json.loads(r.stdout[r.stdout.rfind("{"):]) if "{" in r.stdout else None
        except ValueError:
            pass
        owner = owner_annotations(src, args.outputs_dir, src_info, clip)
        rec["court"] = {"auto_success": bool(auto and auto.get("success")),
                        "auto_corners": (auto or {}).get("corners"),
                        "owner_corners": owner and owner["corners"],
                        "auto_vs_owner_err_diag": corner_error((auto or {}).get("corners"),
                                                               owner and owner["corners"],
                                                               clip["width"], clip["height"]),
                        "court_detect_sec": round(t_court - t0, 1)}
        if args.court == "owner" and owner:
            runner.write_text(f"{out_dir}/court_annotations.txt", owner["text"])
            rec["court"]["used"] = "owner"
        elif rec["court"]["auto_success"]:
            rec["court"]["used"] = "auto"
        else:
            rec["court"]["used"] = None
            rec["error"] = "court not detected and no owner corners: main.py would stop"
            print("  court not found; skipping main.py", flush=True)
            return rec
        if not runner.exists(template):
            template = f"{runner.root}/templates/demo.png"

        log_path = work_host / f"{label}.analyze.log"
        stages, slots_seen, others_seen = [], [], {}
        with open(log_path, "wb") as log_fh:
            t_main = time.time()
            proc = runner.popen(main_cmd(runner, rclip, template, out_dir, args), log_fh)
            last_stage, last_slots = None, 0
            while proc.poll() is None:
                time.sleep(2)
                txt = runner.read_text(f"{out_dir}/progress.json")
                try:
                    stage = json.loads(txt).get("stage") if txt else None
                except ValueError:
                    stage = None
                if stage and stage != last_stage:
                    stages.append({"stage": stage, "t": round(time.time() - t_main, 1)})
                    print(f"  [{time.time() - t_main:7.0f} s] {stage}", flush=True)
                    last_stage = stage
                if time.time() - last_slots > 15:
                    s = app_slots(args.app_url)
                    if s:
                        slots_seen.append(s)
                    for name, cpu in (other_containers_busy(args.container) or {}).items():
                        others_seen[name] = max(cpu, others_seen.get(name, 0))
                    last_slots = time.time()
            t_main_end = time.time()
        rec["main_exit"] = proc.returncode
        if proc.returncode != 0:
            rec["error"] = "main.py failed"
            rec["log_tail"] = log_path.read_text(encoding="utf-8", errors="replace")[-1500:]
        stem = label
        t_enc = time.time()
        enc = runner.run(["ffmpeg", "-y", "-v", "error", "-i", f"{out_dir}/detect_{stem}.mp4",
                          "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-movflags", "+faststart",
                          f"{out_dir}/detect_{stem}_h264.mp4"]) if proc.returncode == 0 else None
        t_end = time.time()
        stage_sec = {}
        for i, s in enumerate(stages):
            nxt = stages[i + 1]["t"] if i + 1 < len(stages) else round(t_main_end - t_main, 1)
            stage_sec[s["stage"]] = round(stage_sec.get(s["stage"], 0) + nxt - s["t"], 1)
        rec["timing"] = {"court_detect_sec": round(t_court - t0, 1),
                         "main_sec": round(t_main_end - t_main, 1),
                         "reencode_sec": round(t_end - t_enc, 1) if enc else None,
                         "total_sec": round(t_end - t0, 1),
                         "stages_sec": stage_sec}
        dur_min = clip["duration_sec"] / 60.0
        rec["timing"]["total_sec_per_video_min"] = (round((t_end - t0) / dur_min, 1)
                                                    if proc.returncode == 0 else None)
        rec["gpu"] = GpuSampler.stats(sampler.window(t0, t_end))
        rec["gpu"]["busy_sec_per_video_min"] = round(rec["gpu"].get("util_busy_sec", 0) / dur_min, 1)
        rec["app_slots_during"] = {"max_running": max((s["running"] for s in slots_seen), default=None),
                                   "max_queued": max((s["queued"] for s in slots_seen), default=None)}
        rec["other_containers_max_cpu"] = others_seen
        if proc.returncode == 0:
            rec["usability"] = runner.py(USABILITY_PY, out_dir)
        print(f"  total {rec['timing']['total_sec']} s = {rec['timing']['total_sec_per_video_min']} s "
              f"per video minute; GPU mean {rec['gpu'].get('util_mean_pct')} %", flush=True)
        return rec
    except Exception as exc:  # keep the record (and the batch) going; the error is in the JSON
        rec["error"] = repr(exc)
        print(f"  error: {exc!r}", flush=True)
        return rec
    finally:
        rec["finished"] = _now()
        # docker exec does not forward signals: on Ctrl-C or a timeout the process inside the
        # container keeps running. Kill only processes that use this run's own work dir.
        if args.container:
            subprocess.run(["docker", "exec", args.container, "pkill", "-f", "--", f"{work}/"],
                           capture_output=True)
        if not args.keep:
            runner.rm(work)
            runner.rm(f"{runner.root}/templates/_auto_{label}.png")
            host_clip.unlink(missing_ok=True)


def cmd_run(args):
    runner = Runner(args.container)
    work_host = Path(args.work_dir)
    work_host.mkdir(parents=True, exist_ok=True)
    sampler = GpuSampler().start()
    try:
        host = host_info(args.container)
        fps_list = args.fps or [None]
        for src in args.source:
            for height in args.heights:
                for fps in fps_list:
                    rec = run_one(runner, sampler, src, height, fps, args, work_host)
                    rec["host"] = host
                    append_record(args.out, rec)
    finally:
        sampler.stop()


# --------------------------------------------------------------------------- strategy

def ollama_loaded(model):
    ps = _get_json(f"{OLLAMA_URL}/api/ps")
    if ps is None:
        return None
    return [m.get("name") for m in ps.get("models", [])], any(
        m.get("name") == model for m in ps.get("models", []))


def cmd_strategy(args):
    runner = Runner(args.container)
    sampler = GpuSampler().start()
    host = host_info(args.container)
    try:
        for result_dir in args.result_dir:
            stem = Path(result_dir).name
            src = (f"/app/outputs/{stem}" if args.container else str(result_dir))
            work = f"{runner.work}/strategy/{stem}"
            for i in range(args.repeat):
                runner.rm(work)
                # Copy the analysis results only (no videos or images): the report reads JSON.
                runner.sh(f"mkdir -p '{work}' && cd '{src}' && "
                          f"find . -maxdepth 1 -type f \\( -name '*.json' -o -name '*.jsonl' -o -name '*.npz' \\) "
                          f"! -name 'strategy_report.json' -exec cp {{}} '{work}/' \\;")
                rec = {"kind": "strategy", "stem": stem, "run": i + 1, "model": args.model,
                       "started": _now(), "host": host}
                rec["idle_wait"] = wait_until_idle(sampler, args.app_url, args.idle_sec,
                                                   args.idle_util, args.max_wait, args.idle_mem_mib)
                # Read Ollama's state right before the run: the idle wait can outlast its keep-alive.
                loaded = ollama_loaded(args.model)
                rec["ollama_before"] = loaded and {"loaded_models": loaded[0], "warm": loaded[1]}
                print(f"\n== strategy {stem} run {i + 1}: ollama loaded={loaded}", flush=True)
                t0 = time.time()
                try:
                    r = runner.run([runner.python, "main_strategy.py", work,
                                    "--athletes", f"{runner.root}/data/athletes.json",
                                    "--model", args.model], timeout=7200)
                except subprocess.TimeoutExpired:
                    if args.container:  # docker exec does not forward the kill
                        subprocess.run(["docker", "exec", args.container, "pkill", "-f", "--",
                                        f"main_strategy.py {work}"], capture_output=True)
                    r = subprocess.CompletedProcess([], -1, "", "timed out after 7200 s")
                t1 = time.time()
                rec["exit"] = r.returncode
                rec["wall_sec"] = round(t1 - t0, 1)
                rec["log"] = (r.stdout + r.stderr)[-800:]
                rec["gpu"] = GpuSampler.stats(sampler.window(t0, t1))
                txt = runner.read_text(f"{work}/strategy_report.json")
                if txt:
                    doc = json.loads(txt)
                    rec["status"] = doc.get("status")
                    rec["report_duration_sec"] = doc.get("duration_sec")
                    rec["facts"] = len(doc.get("facts") or [])
                    rec["langs"] = list((doc.get("by_lang") or {}).keys())
                print(f"  {rec.get('status')} in {rec['wall_sec']} s, GPU mean "
                      f"{rec['gpu'].get('util_mean_pct')} %", flush=True)
                rec["finished"] = _now()
                append_record(args.out, rec)
                runner.rm(work)
    finally:
        sampler.stop()


# --------------------------------------------------------------------------- court

COURT_PY = r"""
import json, os, sys
sys.path.insert(0, '.')
from badminton_analysis.system import load_runtime_dependencies
load_runtime_dependencies()
import cv2
from court_detect import detect_court
work = sys.argv[1]
# Same frame choice as court_detect.auto_extract_template: most edges in the lower two thirds.
best = None
for name in sorted(n for n in os.listdir(work) if n.startswith('cand_')):
    gray = cv2.imread(os.path.join(work, name), cv2.IMREAD_GRAYSCALE)
    edges = cv2.Canny(gray, 50, 150)
    lower = edges[gray.shape[0] // 3:, :]
    score = float((lower > 0).sum()) / lower.size
    if best is None or score > best[0]:
        best = (score, name)
res = detect_court(os.path.join(work, best[1]), work)
res['frame'] = best[1]
print(json.dumps(res, default=str))
"""


def cmd_court(args):
    """Auto court detection on the frames court_detect.py would pick, at each height (CPU only)."""
    runner = Runner(args.container)
    work_host = Path(args.work_dir)
    work_host.mkdir(parents=True, exist_ok=True)
    for video in args.video:
        info = probe(video)
        short = min(info["width"], info["height"])
        portrait = info["height"] > info["width"]
        for height in args.heights:
            h = min(height, short)
            label = f"court_{Path(video).stem.replace(' ', '_')[:40]}_{h}p"
            work = f"{runner.work}/{label}"
            runner.rm(work)
            runner.sh(f"mkdir -p '{work}'")
            scale = f"scale={h}:-2" if portrait else f"scale=-2:{h}"
            for i in range(10):  # 10 frames between 15 % and 60 %, as auto_extract_template samples
                frac = 0.15 + i * 0.05
                cand = work_host / f"{label}_cand_{i:02d}.png"
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss",
                                f"{info['duration_sec'] * frac:.3f}", "-i", str(video),
                                "-frames:v", "1", "-vf", scale, str(cand)], check=True)
                runner.put(cand, f"{work}/cand_{i:02d}.png")
                cand.unlink()
            t0 = time.time()
            res = runner.py(COURT_PY, work)
            w_px = h if portrait else int(round(info["width"] * h / short / 2) * 2)
            h_px = int(round(info["height"] * h / short / 2) * 2) if portrait else h
            clip = {"width": w_px, "height": h_px}
            owner = owner_annotations(video, args.outputs_dir, info, clip)
            rec = {"kind": "court", "video": str(video), "source_info": info, "height": h,
                   "auto_success": bool(res.get("success")), "auto_corners": res.get("corners"),
                   "owner_corners": owner and owner["corners"],
                   "auto_vs_owner_err_diag": corner_error(res.get("corners"), owner and owner["corners"],
                                                          w_px, h_px),
                   "frame": res.get("frame"), "sec": round(time.time() - t0, 1), "at": _now()}
            if args.keep_previews:
                prev = work_host / f"{label}_preview.png"
                with open(prev, "wb") as fh:
                    subprocess.run(runner.argv(["cat", f"{work}/auto_court_preview.png"]),
                                   stdout=fh, check=False)
                rec["preview"] = str(prev)
            print(f"{label}: auto={rec['auto_success']} err={rec['auto_vs_owner_err_diag']}", flush=True)
            runner.rm(work)
            append_record(args.out, rec)


# --------------------------------------------------------------------------- summary

def cmd_summary(args):
    doc = json.loads(Path(args.results).read_text(encoding="utf-8"))
    recs = doc["records"]
    runs = [r for r in recs if r["kind"] == "run"]
    if runs:
        print("| clip | res | fps | video s | court auto | total s | s per video min | GPU mean % "
              "| GPU busy s per min | other jobs | rallies | both players | exit |")
        print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for r in runs:
            c, t, g, u = r["clip"], r.get("timing", {}), r.get("gpu", {}), r.get("usability", {})
            print(f"| {Path(r['source']).stem} | {c['width']}x{c['height']} | {c['fps']} | "
                  f"{c['duration_sec']} | {r.get('court', {}).get('auto_success')} | {t.get('total_sec')} | "
                  f"{t.get('total_sec_per_video_min')} | {g.get('util_mean_pct')} | "
                  f"{g.get('busy_sec_per_video_min')} | {r.get('app_slots_during', {}).get('max_running')} | "
                  f"{u.get('rallies')} | {u.get('both_players_frac')} | {r.get('main_exit')} |")
    strat = [r for r in recs if r["kind"] == "strategy"]
    if strat:
        print("\n| match | run | Ollama warm | status | wall s | GPU mean % |")
        print("|---|---|---|---|---|---|")
        for r in strat:
            print(f"| {r['stem']} | {r['run']} | {(r.get('ollama_before') or {}).get('warm')} | "
                  f"{r.get('status')} | {r['wall_sec']} | {r['gpu'].get('util_mean_pct')} |")
    court = [r for r in recs if r["kind"] == "court"]
    if court:
        print("\n| video | height | detector says found | error vs owner (diag) | matches owner |")
        print("|---|---|---|---|---|")
        for r in court:
            err = r["auto_vs_owner_err_diag"]
            ok = None if err is None else err <= COURT_MATCH_DIAG
            print(f"| {Path(r['video']).stem} | {r['height']} | {r['auto_success']} | {err} | {ok} |")


# --------------------------------------------------------------------------- cli

def _parser():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--out", required=True, help="results JSON (records are appended)")
        p.add_argument("--container", default="kestrel", help="'' runs on this host instead")
        p.add_argument("--app-url", default="http://localhost:5050",
                       help="Kestrel app whose job slots must be empty before a run ('' to skip)")
        p.add_argument("--idle-sec", type=int, default=60)
        p.add_argument("--idle-util", type=float, default=15.0, help="max GPU %% while waiting idle")
        p.add_argument("--idle-mem-mib", type=float, default=None,
                       help="also wait until GPU memory used stays under this many MiB (e.g. 6144, so "
                            "a resident Ollama model or a paused job does not share the GPU)")
        p.add_argument("--max-wait", type=int, default=6 * 3600)
        p.add_argument("--work-dir", default=str(Path(tempfile.gettempdir()) / "phase0"))
        p.add_argument("--outputs-dir", default=str(_state_outputs()),
                       help="where the owner's outputs/<stem>/court_annotations.txt live")

    p = sub.add_parser("run", help="time the match pipeline on clips")
    common(p)
    p.add_argument("--source", nargs="+", required=True)
    p.add_argument("--start", type=float, default=0.0)
    p.add_argument("--duration", type=float, default=120.0, help="0 = to the end")
    p.add_argument("--heights", type=int, nargs="+", default=[2160, 1080, 720])
    p.add_argument("--fps", type=float, nargs="*", help="also re-time at these frame rates")
    p.add_argument("--court", choices=["owner", "auto"], default="owner",
                   help="owner: use the owner's corners when they exist (timing); auto: never")
    p.add_argument("--pose-family", default="rtmpose", choices=["rtmpose", "yolo-pose", "rtmo"])
    p.add_argument("--quality", default="accurate", choices=["accurate", "fast"])
    p.add_argument("--match-format", default="singles", choices=["singles", "doubles"])
    p.add_argument("--no-technique", action="store_true")
    p.add_argument("--tracknet-mode", choices=["weight", "nonoverlap"],
                   help="main.py --tracknet-mode (the app never passes it, so it runs 'weight')")
    p.add_argument("--keep", action="store_true", help="keep work files (debugging)")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("strategy", help="time the strategy report on copies of analysed matches")
    common(p)
    p.add_argument("--result-dir", nargs="+", required=True)
    p.add_argument("--repeat", type=int, default=2, help="run 1 is cold unless the model is loaded")
    p.add_argument("--model", default="qwen3.8:27b")
    p.set_defaults(func=cmd_strategy)

    p = sub.add_parser("court", help="auto court detection only, per video and height")
    common(p)
    p.add_argument("--video", nargs="+", required=True)
    p.add_argument("--heights", type=int, nargs="+", default=[2160, 1080, 720])
    p.add_argument("--keep-previews", action="store_true")
    p.set_defaults(func=cmd_court)

    p = sub.add_parser("summary", help="print a results file as markdown tables")
    p.add_argument("results")
    p.set_defaults(func=cmd_summary)
    return ap


def main(argv=None):
    args = _parser().parse_args(argv)
    if getattr(args, "container", None) == "":
        args.container = None
    if getattr(args, "app_url", None) == "":
        args.app_url = None
    args.func(args)


if __name__ == "__main__":
    main()
