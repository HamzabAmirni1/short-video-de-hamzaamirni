import os
import sys
import json
import threading
import time
import re
import schedule
import subprocess
from flask import Flask, render_template, request, jsonify

# Set timezone exactly to Morocco time for accurate schedule execution on HF Spaces.
os.environ['TZ'] = 'Africa/Casablanca'
try:
    time.tzset()
except AttributeError:
    pass

app = Flask(__name__)


# Mutable scheduled times (editable from UI)
scheduled_times = ["10:00", "17:30", "21:30"]
schedule_lock = threading.Lock()

STATE_FILE = "state.json"
LOG_FILE = "automation.log"

# In-memory state for the current scheduler session
scheduler_state = {
    "is_running": False,
    "last_run_time": None,
    "last_run_status": None,  # "success" | "error" | None
    "video_history": [],
    "total_auto": 0,
    "total_manual": 0,
    "manual_is_running": False,
    "manual_topic": None,
    "manual_start_time": None,
}
state_lock = threading.Lock()

def save_state():
    with state_lock:
        with schedule_lock:
            data = {
                "scheduled_times": scheduled_times,
                "total_auto": scheduler_state["total_auto"],
                "total_manual": scheduler_state["total_manual"],
                "last_run_time": scheduler_state["last_run_time"],
                "last_run_status": scheduler_state["last_run_status"]
            }
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except Exception as e:
        print(f"[save_state] Error: {e}")

def load_state():
    global scheduled_times
    if not os.path.exists(STATE_FILE):
        return
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        with state_lock:
            scheduler_state["total_auto"] = data.get("total_auto", 0)
            scheduler_state["total_manual"] = data.get("total_manual", 0)
            scheduler_state["last_run_time"] = data.get("last_run_time")
            scheduler_state["last_run_status"] = data.get("last_run_status")
        with schedule_lock:
            scheduled_times = data.get("scheduled_times", scheduled_times)
    except Exception as e:
        print(f"[load_state] Error: {e}")

def init_youtube_cache():
    """Ensure the hardcoded account exists in .mp/youtube.json so cron.py doesn't skip it."""
    try:
        dot_mp = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".mp")
        if not os.path.exists(dot_mp):
            os.makedirs(dot_mp)
        
        yt_json = os.path.join(dot_mp, "youtube.json")
        account_id = "c1f8e912-70b5-4db2-9f32-72cf37fd4a8b"
        
        data = {"accounts": []}
        if os.path.exists(yt_json):
            try:
                with open(yt_json, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except:
                pass
        
        # Check if account exists
        exists = any(acc.get("id") == account_id for acc in data.get("accounts", []))
        if not exists:
            new_acc = {
                "id": account_id,
                "nickname": "hamzaamirni",
                "firefox_profile": "/tmp/yt_profile",
                "niche": "Science and Space",
                "language": "Arabic",
                "videos": []
            }
            if "accounts" not in data: data["accounts"] = []
            data["accounts"].append(new_acc)
            with open(yt_json, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4)
            print(f"[init] Created YouTube account cache for {account_id}")

    except Exception as e:
        print(f"[init] Error initializing YouTube cache: {e}")

load_state()
init_youtube_cache()

def log_to_file(message):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{message}\n")
    except Exception:
        pass

def parse_log_history():
    """Parse automation.log and rebuild video history from it."""
    history = []
    total_auto = scheduler_state["total_auto"]
    total_manual = scheduler_state["total_manual"]
    last_run_time = scheduler_state["last_run_time"]
    last_run_status = scheduler_state["last_run_status"]

    if not os.path.exists(LOG_FILE):
        return history, total_auto, total_manual, last_run_time, last_run_status

    try:
        with open(LOG_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()

        # Track current run block
        current = None
        for line in lines:
            line = line.strip()

            # Scheduler start
            m = re.match(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] ⏰ \[SCHEDULER\]", line)
            if m:
                current = {"time": m.group(1), "type": "auto", "status": "running", "title": ""}
                continue

            # Manual start
            m = re.match(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] 🚀 \[MANUAL\] Starting manual generation for topic '(.*?)'", line)
            if m:
                current = {"time": m.group(1), "type": "manual", "status": "running", "title": m.group(2) or "موضوع عشوائي"}
                continue

            # Success markers
            if current:
                # Attempt to extract YouTube URL if present (watch, shorts, or short link)
                m_yt = re.search(r"(https?://(?:www\.)?(?:youtube\.com/(?:watch\?v=|shorts/)|youtu\.be/)[\w-]+)", line)
                if m_yt:
                    current["url"] = m_yt.group(1)

                if "✅" in line and ("[SCHEDULER]" in line or "[MANUAL]" in line):
                    current["status"] = "success"
                    history.append(dict(current))
                    last_run_time = current["time"]
                    last_run_status = "success"
                    current = None
                elif "❌" in line and ("[SCHEDULER]" in line or "[MANUAL]" in line):
                    current["status"] = "error"
                    history.append(dict(current))
                    last_run_time = current["time"]
                    last_run_status = "error"
                    current = None

        # If there's an unfinished run
        if current:
            history.append(dict(current))

    except Exception as e:
        print(f"[parse_log] Error: {e}")

    # Return newest-first
    history.reverse()
    return history, total_auto, total_manual, last_run_time, last_run_status


def run_scheduler():
    """Background task to run the daily video generation and upload."""
    account_id = "c1f8e912-70b5-4db2-9f32-72cf37fd4a8b"
    cmd = [sys.executable, "-u", os.path.join("src", "cron.py"), "youtube", account_id]

    def job():
        with state_lock:
            scheduler_state["is_running"] = True
            scheduler_state["last_run_time"] = time.strftime('%Y-%m-%d %H:%M:%S')
            scheduler_state["last_run_status"] = None

        log_msg = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ⏰ [SCHEDULER] Starting automated upload for account: {account_id}"
        print(log_msg)
        log_to_file(log_msg)

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"

        try:
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding="utf-8",
                bufsize=1,
                cwd=os.path.dirname(os.path.abspath(__file__)),
                env=env
            )
            
            for line in process.stdout:
                log_to_file(line.rstrip('\n'))
                
            process.wait()

            if process.returncode == 0:
                ok_msg = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ✅ [SCHEDULER] Upload completed successfully."
                print(ok_msg)
                log_to_file(ok_msg)
                with state_lock:
                    scheduler_state["last_run_status"] = "success"
                    scheduler_state["total_auto"] += 1
            else:
                err_msg = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ❌ [SCHEDULER] Error: process exited with code {process.returncode}"
                print(err_msg)
                log_to_file(err_msg)
                with state_lock:
                    scheduler_state["last_run_status"] = "error"
        except Exception as e:
            exc_msg = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ❌ [SCHEDULER] Exception: {e}"
            print(exc_msg)
            log_to_file(exc_msg)
            with state_lock:
                scheduler_state["last_run_status"] = "error"
        finally:
            with state_lock:
                scheduler_state["is_running"] = False
            save_state()


    def rebuild_schedule():
        schedule.clear()
        with schedule_lock:
            times = list(scheduled_times)
        for t in times:
            schedule.every().day.at(t).do(job)
        msg = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 📅 Schedule active: {', '.join(times)}"
        print(msg)
        log_to_file(msg)
        return times

    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 📡 Background scheduler started.")
    log_to_file(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 📡 Background scheduler started.")
    
    current_times = rebuild_schedule()

    while True:
        # Rebuild schedule if times changed
        with schedule_lock:
            new_times = list(scheduled_times)
        if new_times != current_times:
            current_times = rebuild_schedule()
        schedule.run_pending()
        time.sleep(30)


# Start scheduler thread immediately when module is loaded (e.g. by gunicorn)
_scheduler_thread = threading.Thread(target=run_scheduler, daemon=True)
_scheduler_thread.start()

@app.route('/')
def index():
    return render_template('index.html')


@app.route('/status')
def status():
    """JSON API: returns scheduler status + video history from logs."""
    history, total_auto, total_manual, last_run_time, last_run_status = parse_log_history()

    with state_lock:
        is_running = scheduler_state["is_running"]
        mem_last_time = scheduler_state["last_run_time"]
        mem_last_status = scheduler_state["last_run_status"]
        manual_is_running = scheduler_state["manual_is_running"]
        manual_topic = scheduler_state["manual_topic"]
        manual_start_time = scheduler_state["manual_start_time"]

    with schedule_lock:
        current_sched = list(scheduled_times)

    now = time.strftime('%H:%M')
    next_run = None
    for t in sorted(current_sched):
        if t > now:
            next_run = t
            break
    if not next_run:
        next_run = (sorted(current_sched)[0] + ' (الغد)') if current_sched else '—'

    return jsonify({
        "is_running": is_running or manual_is_running,
        "is_scheduler_running": is_running,
        "is_manual_running": manual_is_running,
        "manual_topic": manual_topic,
        "manual_start_time": manual_start_time,
        "last_run_time": mem_last_time or last_run_time,
        "last_run_status": mem_last_status or last_run_status,
        "next_run": next_run,
        "scheduled_times": current_sched,
        "total_auto": total_auto,
        "total_manual": total_manual,
        "total_videos": total_auto + total_manual,
        "history": history[:20],
    })


@app.route('/schedule', methods=['GET', 'POST'])
def manage_schedule():
    """GET: return current schedule. POST: update schedule times."""
    global scheduled_times
    if request.method == 'GET':
        with schedule_lock:
            return jsonify({"scheduled_times": list(scheduled_times)})

    data = request.get_json(force=True, silent=True) or {}
    new_times = data.get('times', [])

    # Validate HH:MM format
    import re as _re
    valid = []
    for t in new_times:
        if _re.match(r'^\d{2}:\d{2}$', str(t).strip()):
            valid.append(str(t).strip())

    valid = sorted(set(valid))
    if not valid:
        return jsonify({"error": "لا توجد أوقات صالحة"}), 400

    with schedule_lock:
        scheduled_times = valid

    save_state()
    log_to_file(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ✏️ Schedule updated: {', '.join(valid)}")
    return jsonify({"ok": True, "scheduled_times": valid})


@app.route('/logs_view')
def view_logs():
    """Endpoint to view the raw automation logs."""
    try:
        with open(LOG_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()
        # Show last 300 lines
        logs = "".join(lines[-300:])
        return (
            f"<html><head><title>Logs</title><meta charset='utf-8'></head>"
            f"<body style='background:#1e1e1e;color:#d4d4d4;padding:20px;font-family:monospace;'>"
            f"<pre>{logs}</pre></body></html>"
        )
    except FileNotFoundError:
        return "No logs found yet.", 404

def background_manual_gen(topic):
    """Worker function for manual generation thread."""
    cmd = [sys.executable, "-u", os.path.join("src", "manual_video_gen.py")]
    if topic:
        cmd.extend(["--topic", topic])

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"

    log_to_file(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] 🚀 [MANUAL] Starting manual generation for topic '{topic}'...")

    try:
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            bufsize=1,
            cwd=os.path.dirname(os.path.abspath(__file__)),
            env=env
        )

        for line in process.stdout:
            log_to_file(line.rstrip('\n'))

        process.wait()
        if process.returncode == 0:
            log_to_file(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ✅ [MANUAL] العملية اكتملت بنجاح.")
            with state_lock:
                scheduler_state["total_manual"] += 1
        else:
            log_to_file(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ❌ [MANUAL] حدث خطأ.")
    except Exception as e:
        log_to_file(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ❌ [MANUAL] Exception: {e}")
    finally:
        with state_lock:
            scheduler_state["manual_is_running"] = False
            scheduler_state["manual_topic"] = None
        save_state()

@app.route('/generate')
def generate():
    topic = request.args.get('topic', '')
    
    with state_lock:
        if scheduler_state["manual_is_running"]:
            return jsonify({"error": "هناك عملية جارية بالفعل"}), 400
        
        scheduler_state["manual_is_running"] = True
        scheduler_state["manual_topic"] = topic or "موضوع عشوائي"
        scheduler_state["manual_start_time"] = time.strftime('%Y-%m-%d %H:%M:%S')
    
    threading.Thread(target=background_manual_gen, args=(topic,), daemon=True).start()
    return jsonify({"ok": True, "message": "بدأت العملية في الخلفية"})

@app.route('/logs')
def get_logs():
    """Regular endpoint to get last N lines of logs."""
    if not os.path.exists(LOG_FILE):
        return jsonify({"logs": []})
    
    try:
        with open(LOG_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()
            return jsonify({"logs": [line.strip() for line in lines[-100:]]})
    except Exception:
        return jsonify({"logs": []})

def keep_alive():
    """Background thread to ping the server and prevent sleeping on Hugging Face Spaces."""
    while True:
        try:
            import requests
            space_id = os.environ.get("SPACE_ID") # e.g., hamzaamirni16/shorts-generator-ai
            if space_id:
                hf_url = f"https://{space_id.replace('/', '-')}.hf.space/keep_alive"
                requests.get(hf_url, timeout=10)
            else:
                port = int(os.environ.get("PORT", 7860))
                requests.get(f"http://127.0.0.1:{port}/keep_alive", timeout=10)
        except Exception:
            pass
        time.sleep(300) # Ping every 5 minutes

threading.Thread(target=keep_alive, daemon=True).start()

@app.route('/keep_alive')
def keep_alive_route():
    return jsonify({"status": "alive", "time": time.strftime('%Y-%m-%d %H:%M:%S')})

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 7860))
    print(f"🌍 Starting Web Server at: http://0.0.0.0:{port}")
    app.run(host='0.0.0.0', port=port, debug=False)
