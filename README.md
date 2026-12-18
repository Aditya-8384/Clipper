# ClipForge — Free local AI video clipper

An independent, self-hosted alternative for turning long videos into vertical short clips.
Runs on a PC or Linux server and can be controlled from Android/iPhone browsers on the same network.

## What works
- Upload MP4/MOV/MKV/WebM videos (subject to FFmpeg codec support).
- Generate multiple vertical 9:16 clips with FFmpeg.
- Optional local transcription with Faster-Whisper (no paid API).
- When transcription is installed, rank candidate segments using speech density and keyword emphasis.
- Download clips individually or download all clips as a ZIP.
- No watermark, subscription, usage credits, or external API required.

## Important limitations
- This first release uses a center crop, not intelligent face tracking.
- If Faster-Whisper is not installed, clips are evenly spaced rather than AI-ranked.
- Local AI speed depends on your CPU/GPU and available RAM. It is not a hosted cloud service.
- You are responsible for having rights to videos you upload.

## Requirements
- Python 3.10–3.12
- FFmpeg and FFprobe installed and available on PATH
- 4 GB RAM minimum; 8 GB+ recommended for local transcription
- A PC is required for processing. Android can upload/control/download through its browser.

## Run on Linux
```bash
sudo apt update
sudo apt install -y ffmpeg python3 python3-venv
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# Optional local AI transcription:
pip install -r requirements-ai.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Open `http://127.0.0.1:8000` on the PC.
On Android connected to the same Wi-Fi, open `http://PC-LAN-IP:8000`.
Find the PC IP with `hostname -I`.

## Run on Windows
1. Install Python 3.10–3.12.
2. Install FFmpeg from https://ffmpeg.org/download.html and add its `bin` folder to PATH.
3. In PowerShell, from this folder:
```powershell
py -3 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
# Optional:
pip install -r requirements-ai.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Open `http://127.0.0.1:8000`.

## Android-only note
Android can operate the app through Chrome, but this build does not run FFmpeg/Whisper directly inside Android. Run the backend on a PC on the same Wi-Fi. A Termux setup may work on some devices, but FFmpeg/Python model dependencies vary by device and are not the supported path.

## Configuration
Environment variables:
- `CLIPFORGE_DATA` — data directory (default `./data`)
- `WHISPER_MODEL` — Faster-Whisper model, default `small`; use `tiny` for faster CPU processing
- `WHISPER_DEVICE` — `cpu` by default; use `cuda` only with a compatible NVIDIA setup
- `WHISPER_COMPUTE_TYPE` — `int8` by default

## API
- `GET /api/health`
- `POST /api/jobs` multipart: `video`, `clip_length` (seconds), `max_clips`, `aspect` (`9:16` or `original`), `transcribe` (`true`/`false`)
- `GET /api/jobs/{job_id}`
- `GET /api/jobs/{job_id}/clips`
- `GET /api/jobs/{job_id}/download-all`
- `GET /api/clips/{clip_id}/download`

## Privacy
Processing is local. Uploaded files and generated clips remain in the configured data directory until you delete that directory. Do not expose port 8000 to the public internet without adding authentication and HTTPS.
