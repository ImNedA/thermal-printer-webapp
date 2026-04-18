from flask import Flask, request, jsonify, render_template
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.exceptions import RequestEntityTooLarge
from PIL import Image
import subprocess
import datetime
import json
import os
import tempfile
import threading

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

# ===== ENV CONFIG =====
PRINTER_NAME = os.getenv("PRINTER_NAME", "tm_t20")
COUNTS_FILE = os.getenv("COUNTS_FILE", "./print_counts.json")
DAILY_LIMIT = int(os.getenv("DAILY_LIMIT", "10"))
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "10"))
ADMIN_IPS = set(filter(None, os.getenv("ADMIN_IPS", "").split(",")))

app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024

ALLOWED_MIME_TYPES = {"image/jpeg", "image/png", "image/webp"}

printer_lock = threading.Lock()

# ===== HELPERS =====
def load_counts():
    if not os.path.exists(COUNTS_FILE):
        return {}
    try:
        with open(COUNTS_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return {}

def save_counts(counts):
    with open(COUNTS_FILE, "w") as f:
        json.dump(counts, f)

def sanitize_text(text):
    return ''.join(c for c in text if c == '\n' or 32 <= ord(c) <= 126)

def is_allowed_to_print(client_ip):
    is_admin = client_ip in ADMIN_IPS
    today = datetime.date.today().isoformat()
    counts = load_counts()

    if today not in counts:
        counts = {today: {}}

    today_counts = counts[today]
    used = today_counts.get(client_ip, 0)

    if not is_admin and used >= DAILY_LIMIT:
        return False, is_admin, counts, today_counts, used

    return True, is_admin, counts, today_counts, used

def record_print(client_ip, is_admin, counts, today_counts, used):
    if is_admin:
        return "unlimited"

    today_counts[client_ip] = used + 1
    save_counts(counts)
    return DAILY_LIMIT - today_counts[client_ip]

def prepare_image(file_storage):
    img = Image.open(file_storage).convert("L")

    max_width = 576
    w, h = img.size

    if w > max_width:
        new_height = int(h * (max_width / w))
        img = img.resize((max_width, new_height))

    img = img.convert("1")

    padding = 120
    padded = Image.new("1", (img.width, img.height + padding), 1)
    padded.paste(img, (0, 0))

    return padded

def image_to_escpos_bytes(img):
    width, height = img.size
    width_bytes = (width + 7) // 8

    data = bytearray()
    data += b"\x1dv0\x00"
    data += bytes([
        width_bytes & 0xFF,
        (width_bytes >> 8) & 0xFF,
        height & 0xFF,
        (height >> 8) & 0xFF
    ])

    pixels = img.load()

    for y in range(height):
        for x_byte in range(width_bytes):
            byte = 0
            for bit in range(8):
                x = x_byte * 8 + bit
                if x < width and pixels[x, y] == 0:
                    byte |= (1 << (7 - bit))
            data.append(byte)

    return bytes(data)

# ===== ROUTES =====
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/print", methods=["POST"])
def print_text():
    data = request.get_json()
    text = sanitize_text(data.get("text", ""))[:700]

    if not text.strip():
        return jsonify({"error": "Empty message"}), 400

    client_ip = request.remote_addr or "unknown"

    allowed, is_admin, counts, today_counts, used = is_allowed_to_print(client_ip)
    if not allowed:
        return jsonify({"error": "Limit reached"}), 429

    formatted = f"{text}\n\n\n\n\n\n\n\n\x1dV1"

    with printer_lock:
        subprocess.run(["lp", "-d", PRINTER_NAME], input=formatted, text=True)

    remaining = record_print(client_ip, is_admin, counts, today_counts, used)

    return jsonify({"status": "printed", "remaining": remaining})

@app.route("/print-image", methods=["POST"])
def print_image():
    file = request.files["image"]

    if file.mimetype not in ALLOWED_MIME_TYPES:
        return jsonify({"error": "Invalid file"}), 400

    client_ip = request.remote_addr or "unknown"

    allowed, is_admin, counts, today_counts, used = is_allowed_to_print(client_ip)
    if not allowed:
        return jsonify({"error": "Limit reached"}), 429

    img = prepare_image(file)
    data = image_to_escpos_bytes(img) + b"\n\n\n\n\n\n\n\n\x1dV1"

    with tempfile.NamedTemporaryFile(delete=False) as tmp:
        tmp.write(data)
        temp_path = tmp.name

    with printer_lock:
        subprocess.run(["lp", "-d", PRINTER_NAME, "-o", "raw", temp_path])

    os.remove(temp_path)

    remaining = record_print(client_ip, is_admin, counts, today_counts, used)

    return jsonify({"status": "image printed", "remaining": remaining})

# ===== MAIN =====
if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000)