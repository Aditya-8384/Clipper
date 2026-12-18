from __future__ import annotations
import os, uuid, shutil, zipfile, subprocess, json, re
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, BackgroundTasks
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

BASE = Path(__file__).resolve().parent.parent
DATA = Path(os.getenv("CLIPFORGE_DATA", BASE / "data")).resolve()
UPLOADS = DATA / "uploads"
OUTPUTS = DATA / "outputs"
for p in (UPLOADS, OUTPUTS): p.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="ClipForge", version="1.0.0", description="Local AI video clipper")
app.mount("/static", StaticFiles(directory=BASE / "app" / "static"), name="static")
JOBS = {}

def run(cmd: list[str], timeout: int = 3600):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout or "Command failed")[-2500:])
    return p.stdout

def duration(path: Path) -> float:
    out = run(["ffprobe","-v","error","-show_entries","format=duration","-of","default=noprint_wrappers=1:nokey=1",str(path)], 120)
    return max(0.0, float(out.strip()))

def transcribe(path: Path):
    try:
        from faster_whisper import WhisperModel
        model_name = os.getenv("WHISPER_MODEL", "small")
        model = WhisperModel(model_name, device=os.getenv("WHISPER_DEVICE","cpu"),
                             compute_type=os.getenv("WHISPER_COMPUTE_TYPE","int8"))
        segments, info = model.transcribe(str(path), vad_filter=True, word_timestamps=False)
        return [{"start":float(s.start),"end":float(s.end),"text":s.text.strip()} for s in segments]
    except ImportError:
        return None

def score_windows(transcript, total, length, max_clips):
    # Candidate windows every half clip length; speech density and emphasis words are a lightweight,
    # deterministic local ranking heuristic, not a claim of human-level semantic understanding.
    candidates=[]
    step=max(10.0, length*0.5)
    start=0.0
    while start < total:
        end=min(total,start+length)
        if end-start >= min(8.0,length*0.5):
            text=" ".join(s["text"] for s in (transcript or []) if s["end"] > start and s["start"] < end)
            words=re.findall(r"\b[\w']+\b", text.lower())
            emphasis={"why","how","secret","mistake","never","best","worst","truth","because","important","first","finally","imagine","actually"}
            density=len(words)/max(1,end-start)
            score=density + 0.12*sum(1 for w in words if w in emphasis) + (0.5 if "?" in text else 0)
            candidates.append({"start":start,"end":end,"score":score,"text":text})
        start += step
    candidates.sort(key=lambda x:x["score"], reverse=True)
    chosen=[]
    for c in candidates:
        if all(abs(c["start"]-x["start"]) >= length*0.65 for x in chosen):
            chosen.append(c)
        if len(chosen)>=max_clips: break
    if not chosen:
        chosen=[{"start":s,"end":min(total,s+length),"score":0,"text":""}
                for s in [i*length for i in range(min(max_clips,int(total//max(1,length))+1))] if s<total]
    return sorted(chosen,key=lambda x:x["start"])

def make_clip(src: Path, dest: Path, start: float, end: float, aspect: str):
    dur=max(0.1,end-start)
    vf="scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920" if aspect=="9:16" else "scale=1920:-2:force_original_aspect_ratio=decrease"
    run(["ffmpeg","-y","-ss",f"{start:.3f}","-i",str(src),"-t",f"{dur:.3f}",
         "-vf",vf,"-c:v","libx264","-preset","veryfast","-crf","23",
         "-c:a","aac","-b:a","160k","-movflags","+faststart",str(dest)], 3600)

def process_job(job_id: str, src: Path, clip_length: int, max_clips: int, aspect: str, do_transcribe: bool):
    job=JOBS[job_id]
    try:
        job["status"]="processing"
        total=duration(src)
        if total < 2: raise ValueError("Video is too short or has no readable duration.")
        transcript=transcribe(src) if do_transcribe else None
        job["transcription_available"]=transcript is not None
        windows=score_windows(transcript,total,clip_length,max_clips) if transcript is not None else [
            {"start":s,"end":min(total,s+clip_length),"score":0,"text":""}
            for s in [i*clip_length for i in range(min(max_clips, max(1,int(total//clip_length)+(1 if total%clip_length else 0))))] if s<total
        ]
        outdir=OUTPUTS/job_id
        outdir.mkdir(parents=True,exist_ok=True)
        clips=[]
        for i,w in enumerate(windows,1):
            dest=outdir/f"clip_{i:02d}.mp4"
            make_clip(src,dest,w["start"],w["end"],aspect)
            clips.append({"id":f"{job_id}_{i}","name":dest.name,"start":round(w["start"],2),
                          "end":round(w["end"],2),"score":round(w["score"],3),
                          "transcript":w.get("text",""),"path":str(dest)})
            job["progress"]=int(i/len(windows)*100)
        job["clips"]=clips
        job["status"]="completed"
        job["progress"]=100
    except Exception as e:
        job["status"]="error"; job["error"]=str(e)

@app.get("/", response_class=HTMLResponse)
def home():
    return (BASE/"app"/"static"/"index.html").read_text(encoding="utf-8")

@app.get("/api/health")
def health():
    ffmpeg=shutil.which("ffmpeg") is not None
    ffprobe=shutil.which("ffprobe") is not None
    try:
        import faster_whisper  # noqa
        whisper=True
    except ImportError: whisper=False
    return {"ok":ffmpeg and ffprobe,"ffmpeg":ffmpeg,"ffprobe":ffprobe,"faster_whisper":whisper}

@app.post("/api/jobs")
async def create_job(background_tasks: BackgroundTasks, video: UploadFile=File(...),
                     clip_length: int=Form(45), max_clips: int=Form(5),
                     aspect: str=Form("9:16"), transcribe_audio: bool=Form(False)):
    if not video.filename: raise HTTPException(400,"Choose a video file.")
    ext=Path(video.filename).suffix.lower()
    if ext not in {".mp4",".mov",".mkv",".webm",".m4v",".avi"}: raise HTTPException(400,"Unsupported video format.")
    if not 10 <= clip_length <= 180: raise HTTPException(400,"Clip length must be 10–180 seconds.")
    if not 1 <= max_clips <= 20: raise HTTPException(400,"Number of clips must be 1–20.")
    if aspect not in {"9:16","original"}: raise HTTPException(400,"Invalid aspect ratio.")
    jid=uuid.uuid4().hex[:12]
    safe_name=re.sub(r"[^A-Za-z0-9._-]","_",Path(video.filename).name)[:100]
    src=UPLOADS/f"{jid}_{safe_name}"
    size=0
    with src.open("wb") as f:
        while chunk:=await video.read(1024*1024):
            size+=len(chunk)
            if size>2*1024*1024*1024:
                f.close(); src.unlink(missing_ok=True); raise HTTPException(413,"Maximum upload size is 2 GB.")
            f.write(chunk)
    JOBS[jid]={"id":jid,"status":"queued","progress":0,"filename":safe_name,"clips":[]}
    background_tasks.add_task(process_job,jid,src,clip_length,max_clips,aspect,transcribe_audio)
    return {"job_id":jid,"status":"queued"}

@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    if job_id not in JOBS: raise HTTPException(404,"Job not found.")
    j=JOBS[job_id]
    return {k:v for k,v in j.items() if k not in {"clips"}}

@app.get("/api/jobs/{job_id}/clips")
def get_clips(job_id: str):
    if job_id not in JOBS: raise HTTPException(404,"Job not found.")
    return [{"id":c["id"],"name":c["name"],"start":c["start"],"end":c["end"],
             "score":c["score"],"transcript":c["transcript"],
             "download":f"/api/clips/{c['id']}/download"} for c in JOBS[job_id].get("clips",[])]

@app.get("/api/clips/{clip_id}/download")
def download_clip(clip_id: str):
    for j in JOBS.values():
        for c in j.get("clips",[]):
            if c["id"]==clip_id and Path(c["path"]).exists():
                return FileResponse(c["path"],filename=c["name"],media_type="video/mp4")
    raise HTTPException(404,"Clip not found.")

@app.get("/api/jobs/{job_id}/download-all")
def download_all(job_id: str):
    if job_id not in JOBS: raise HTTPException(404,"Job not found.")
    clips=JOBS[job_id].get("clips",[])
    if not clips: raise HTTPException(409,"No clips are ready.")
    zpath=OUTPUTS/job_id/"all_clips.zip"
    with zipfile.ZipFile(zpath,"w",zipfile.ZIP_DEFLATED) as z:
        for c in clips:
            if Path(c["path"]).exists(): z.write(c["path"],c["name"])
    return FileResponse(zpath,filename=f"clipforge_{job_id}.zip",media_type="application/zip")
