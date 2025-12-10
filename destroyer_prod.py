import sys
import os
import json
import time
import logging
import logging.handlers
import random
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from datetime import datetime

# --- 1. DEPENDENCY CHECK ---
# We wrap imports in try/except to give friendly errors if libraries are missing.
try:
    import streamlit as st
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
    import imagehash
    from PIL import Image, ImageOps, ImageFile, ImageFilter, ImageStat
except ImportError:
    print("❌ CRITICAL: Missing dependencies.")
    print("Please run: pip install streamlit requests imagehash Pillow")
    sys.exit(1)

# --- 2. SECURITY & CONFIGURATION ---
# Prevent Decompression Bomb Attacks: 
# Malicious or corrupted images can report massive dimensions (e.g. 50k x 50k pixels)
# to crash the server. We limit this to ~178 MP.
Image.MAX_IMAGE_PIXELS = 178_956_970 
ImageFile.LOAD_TRUNCATED_IMAGES = True # Allow loading partially corrupted JPEGs

# Set up Rotating Logs to avoid filling up disk space
log_handler = logging.handlers.RotatingFileHandler(
    "destroyer.log", maxBytes=5_000_000, backupCount=5
)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[log_handler]
)

# Streamlit Page Config - Sets the tab title and wide layout
st.set_page_config(
    page_title="Immich Duplicate Destroyer (Pro)", 
    layout="wide", 
    page_icon="🛡️",
    initial_sidebar_state="expanded"
)

# Constants
SESSION_FILE = "prod_session.json"
CONFIG_FILE = ".immich_config.json"
TEMP_DIR = "temp_thumbs" # Folder to cache thumbnails during scan
REQUEST_TIMEOUT = (5, 30) # (Connect timeout, Read timeout)
LARGE_FILE_THRESHOLD_MB = 25 # If >25MB, we fetch preview instead of original to save RAM
BURST_TIME_THRESHOLD = 1.0 # Seconds between photos to count as a "Burst" sequence

if not os.path.exists(TEMP_DIR):
    os.makedirs(TEMP_DIR)

# --- ANIMATION ASSETS ---
# Used for the center-screen loading animation
FUNNY_GIFS = [
    "https://media.giphy.com/media/JIX9t2j0ZTN9S/giphy.gif",
    "https://media.giphy.com/media/unQ3IJU2RG7UOJyNOt/giphy.gif",
    "https://media.giphy.com/media/26n6WywJyh39n1pBu/giphy.gif",
    "https://media.giphy.com/media/l0HlBO7eyXdAmQyGS/giphy.gif",
    "https://media.giphy.com/media/APqEbxBsVqlW/giphy.gif",
]

# --- CUSTOM CSS (CYBERPUNK / GLASSMORPHISM) ---
st.markdown("""
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;800&display=swap');
    
    html, body, [class*="css"] {
        font-family: 'Inter', sans-serif;
    }
    
    .stApp {
        background: radial-gradient(circle at top right, #1e293b, #0f172a);
    }
    
    /* GLASSMORPHISM CONTAINERS */
    .css-1r6slb0, .css-12oz5g7, div[data-testid="stExpander"], div[data-testid="stForm"] {
        background: rgba(30, 41, 59, 0.7) !important;
        backdrop-filter: blur(12px);
        -webkit-backdrop-filter: blur(12px);
        border: 1px solid rgba(255, 255, 255, 0.08);
        border-radius: 16px;
        box-shadow: 0 4px 30px rgba(0, 0, 0, 0.1);
    }

    /* CSS SCANNER ANIMATION (No external images required) */
    .scanner-box {
        position: relative;
        width: 100%;
        height: 200px;
        background: rgba(0,0,0,0.3);
        border-radius: 12px;
        overflow: hidden;
        display: flex;
        align-items: center;
        justify-content: center;
        border: 1px solid rgba(59, 130, 246, 0.3);
        box-shadow: 0 0 20px rgba(59, 130, 246, 0.1);
    }
    .scanner-line {
        position: absolute;
        top: 0;
        left: 0;
        width: 100%;
        height: 100%;
        background: linear-gradient(to bottom, transparent, rgba(59, 130, 246, 0.5), transparent);
        animation: scan 2s linear infinite;
    }
    .scanner-text {
        color: #60a5fa;
        font-family: monospace;
        font-size: 1.2rem;
        z-index: 2;
        background: rgba(15, 23, 42, 0.8);
        padding: 5px 15px;
        border-radius: 4px;
    }
    @keyframes scan {
        0% { transform: translateY(-100%); }
        100% { transform: translateY(100%); }
    }

    /* BUTTON STYLING */
    .stButton>button {
        width: 100%; border-radius: 12px; height: 3.5em; font-weight: 700; font-size: 1rem;
        border: none; transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1); text-transform: uppercase;
    }
    
    div[data-testid="column"] button[kind="primary"] {
        background: linear-gradient(135deg, #3b82f6 0%, #2563eb 100%);
        color: white; box-shadow: 0 4px 15px rgba(37, 99, 235, 0.4);
    }
    div[data-testid="column"] button[kind="primary"]:hover {
        transform: translateY(-2px); box-shadow: 0 8px 25px rgba(37, 99, 235, 0.6);
    }
    div[data-testid="column"] button[kind="secondary"] {
        background: transparent; border: 2px solid #475569; color: #94a3b8;
    }
    div[data-testid="column"] button[kind="secondary"]:hover {
        border-color: #cbd5e1; color: #fff; background: rgba(255,255,255,0.05);
    }
    
    /* WINNER BADGES */
    .winner-badge {
        background: linear-gradient(90deg, #059669 0%, #10b981 100%);
        color: white; padding: 10px 20px; border-radius: 30px;
        font-size: 0.85rem; font-weight: 800; text-align: center;
        box-shadow: 0 4px 12px rgba(16, 185, 129, 0.3); margin-bottom: 15px; display: inline-block;
        border: 1px solid rgba(255,255,255,0.2);
    }
    .identical-badge {
        background: linear-gradient(90deg, #475569 0%, #64748b 100%);
        color: white; padding: 10px 20px; border-radius: 30px;
        font-size: 0.85rem; font-weight: 800; text-align: center;
        margin-bottom: 15px; display: inline-block;
        border: 1px solid rgba(255,255,255,0.2);
    }

    /* COMPARISON TABLE */
    .comp-table { width: 100%; border-collapse: separate; border-spacing: 0 8px; margin: 10px 0; color: #e2e8f0; }
    .comp-table tr { background: rgba(255,255,255,0.03); transition: background 0.2s; }
    .comp-table tr:hover { background: rgba(255,255,255,0.06); }
    .comp-table td { padding: 16px; border: none; }
    .comp-table td:first-child { border-radius: 10px 0 0 10px; }
    .comp-table td:last-child { border-radius: 0 10px 10px 0; }
    .comp-table .label { color: #94a3b8; font-weight: 600; text-transform: uppercase; font-size: 0.75rem; letter-spacing: 1px; }
    .comp-table .val-win { color: #34d399; font-weight: 700; text-shadow: 0 0 10px rgba(52, 211, 153, 0.4); }
    .comp-table .val-lose { color: #64748b; font-weight: 500; }
    img { border-radius: 12px; box-shadow: 0 10px 30px rgba(0,0,0,0.3); }
    
    /* Connection Status Badge */
    .status-connected {
        color: #34d399; font-weight: bold; border: 1px solid #059669; 
        background: rgba(5, 150, 105, 0.1); padding: 8px; border-radius: 8px; text-align: center;
    }
    </style>
""", unsafe_allow_html=True)

# State Init
if 'matches' not in st.session_state: st.session_state.matches = []
if 'kill_list' not in st.session_state: st.session_state.kill_list = []
if 'scanned' not in st.session_state: st.session_state.scanned = False
if 'connected' not in st.session_state: st.session_state.connected = False
if 'auth_config' not in st.session_state: st.session_state.auth_config = {}

# --- 3. ROBUST NETWORKING ---

def make_session():
    """ Creates a requests session with auto-retry logic for network stability """
    s = requests.Session()
    retry = Retry(
        total=5, connect=5, read=5, status=5, 
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET", "POST", "DELETE", "PUT", "HEAD", "OPTIONS"]),
        backoff_factor=0.5
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=50, pool_maxsize=50)
    s.mount("http://", adapter)
    s.mount("https://", adapter)
    return s

HTTP = make_session()

# --- 4. CONFIG & AUTH MANAGEMENT ---

def load_config():
    """ Loads credentials from local file OR Environment Variables (Secured for EXE) """
    env_url = os.getenv("IMMICH_URL")
    env_key = os.getenv("IMMICH_API_KEY")
    config = {}
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r') as f:
                config = json.load(f)
        except:
            pass
    if env_url: config["url"] = env_url
    if env_key: config["key"] = env_key
    return config

def save_config_securely(url, key):
    """ Saves config locally and sets file permissions to User-Only (0o600) """
    try:
        with open(CONFIG_FILE, 'w') as f:
            json.dump({"url": url, "key": key}, f)
        if os.name == 'posix':
            os.chmod(CONFIG_FILE, 0o600)
        return True
    except Exception as e:
        logging.error(f"Config save failed: {e}")
        return False

def verify_connection(url, key):
    """
    Robust connection verifier with detailed error messages.
    Steps:
    1. Clean URL
    2. Try simple network ping
    3. Try authentication endpoint
    """
    try:
        clean = clean_immich_url(url)
        headers = get_headers(key)
        
        # 1. NETWORK CHECK (Ping)
        try:
            HTTP.get(f"{clean}/api/server-info/ping", timeout=3)
        except requests.exceptions.ConnectionError:
            return False, f"❌ Network Error: Could not reach {clean}. Check IP/Port."
        except:
            pass 

        # 2. AUTH CHECK
        r = HTTP.get(f"{clean}/api/user/me", headers=headers, timeout=5)
        
        if r.status_code == 200:
            return True, clean
        elif r.status_code == 401:
            return False, "❌ Authentication Failed: Invalid API Key."
        elif r.status_code == 404:
            # Fallback for older APIs
            r_old = HTTP.get(f"{clean}/api/users/me", headers=headers, timeout=5)
            if r_old.status_code == 200:
                return True, clean
            return False, "❌ Endpoint Not Found: Check if URL includes '/api' or is correct."
        else:
            return False, f"❌ Server Error {r.status_code}: {r.text[:50]}"
            
    except Exception as e:
        return False, f"❌ Unexpected Error: {str(e)}"

def handle_logout():
    st.session_state.connected = False
    st.session_state.auth_config = {}
    st.session_state.scanned = False
    st.session_state.matches = []
    st.session_state.kill_list = []

# --- 5. CORE LOGIC ---

def get_headers(api_key):
    return {
        'x-api-key': api_key, 
        'Accept': 'application/json', 
        'Content-Type': 'application/json'
    }

def clean_immich_url(url):
    url = url.strip().rstrip('/')
    if url.endswith('/api'):
        url = url[:-4]
    return url

def refresh_asset_metadata(asset_id, url_base, api_key):
    """ Fetches fresh metadata for comparison to avoid stale 0x0 size data """
    try:
        url = f"{url_base}/api/assets/{asset_id}"
        r = HTTP.get(url, headers=get_headers(api_key), timeout=5)
        if r.status_code == 200:
            return r.json()
    except:
        pass
    return None

def calculate_visual_metrics(img):
    """ 
    Smart Analysis Engine:
    1. Resize massive images to 2048px to prevent OOM
    2. Convert to Grayscale
    3. Calculate Brightness (Mean)
    4. Calculate Sharpness (Laplacian Variance of edges)
    """
    if not img: return 0, 0
    try:
        if img.width > 2048 or img.height > 2048:
            img.thumbnail((2048, 2048))
        gray = img.convert('L')
        stat = ImageStat.Stat(gray)
        brightness = stat.mean[0]
        edges = gray.filter(ImageFilter.FIND_EDGES)
        edge_stat = ImageStat.Stat(edges)
        sharpness = edge_stat.var[0]
        return round(sharpness, 2), round(brightness, 2)
    except Exception as e:
        logging.warning(f"Metric calc failed: {e}")
        return 0, 0

def fetch_image_for_display(asset, url_base, api_key):
    """
    Intelligent Fetcher:
    - If VIDEO -> Fetch Thumbnail.
    - If PHOTO > 25MB -> Fetch High-Res Preview (Save RAM).
    - If PHOTO < 25MB -> Fetch Original (Best Quality).
    """
    aid = asset.get('id')
    headers = get_headers(api_key)
    is_video = asset.get('type') == 'VIDEO'
    
    file_size_mb = int(asset.get('exifInfo', {}).get('fileSizeInByte', 0)) / (1024*1024)
    use_preview_fallback = is_video or (file_size_mb > LARGE_FILE_THRESHOLD_MB)

    image_bytes = None
    if not use_preview_fallback:
        urls_to_try = [
            f"{url_base}/api/assets/{aid}/original",
            f"{url_base}/api/asset/file/{aid}",
            f"{url_base}/api/download/asset/{aid}"
        ]
        for url in urls_to_try:
            try:
                r = HTTP.get(url, headers=headers, timeout=REQUEST_TIMEOUT, stream=True)
                if r.status_code == 200:
                    image_bytes = r.content
                    break
            except:
                continue
        if image_bytes:
            try:
                final_image = Image.open(BytesIO(image_bytes))
                final_image.load() 
                return final_image, len(image_bytes)
            except Exception as e:
                pass
    
    try:
        url = f"{url_base}/api/assets/{aid}/thumbnail?format=JPEG"
        r = HTTP.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
        if r.status_code == 200:
            final_image = Image.open(BytesIO(r.content))
            return final_image, int(asset.get('exifInfo', {}).get('fileSizeInByte', 0) or 0)
    except:
        pass
    return None, 0

def fetch_and_hash(asset, url_base, api_key):
    """ 
    Optimized Hashing for Scanning:
    - Uses 'preview' thumbnail to speed up download.
    - Resizes to 32x32 for Phash (Standard for 64-bit hash, light on CPU).
    """
    aid = asset.get('id')
    if not aid or asset.get('type') not in ('IMAGE', 'PHOTO', 'VIDEO'): 
        return None
    local_path = os.path.join(TEMP_DIR, f"{aid}_thumb.jpg")
    img = None
    try:
        # Check Cache
        if os.path.exists(local_path):
            try:
                with Image.open(local_path) as im: img = im.copy()
            except: pass
        
        # Download if not cached
        if img is None:
            headers = get_headers(api_key)
            url = f"{url_base}/api/assets/{aid}/thumbnail?format=JPEG&size=preview"
            try:
                r = HTTP.get(url, headers=headers, timeout=10)
                if r.status_code != 200:
                     # Fallback for older API
                     url = f"{url_base}/api/asset/thumbnail/{aid}?format=JPEG"
                     r = HTTP.get(url, headers=headers, timeout=10)
                if r.status_code == 200:
                    img = Image.open(BytesIO(r.content))
                    with open(local_path, "wb") as f: f.write(r.content)
            except:
                return None
        
        # Hash
        if img:
            img_small = ImageOps.exif_transpose(img).convert("RGB").resize((32, 32), Image.Resampling.BILINEAR)
            ph = imagehash.phash(img_small, hash_size=8)
            dh = imagehash.dhash(img_small, hash_size=8) 
            return (aid, ph, dh, asset)
    except Exception as e:
        return None
    return None

def parse_date(date_str):
    if not date_str: return None
    try:
        return datetime.fromisoformat(date_str.replace('Z', '+00:00'))
    except:
        return None

def analyze_winner(asset_a, asset_b, sharp_a=0, sharp_b=0, bright_a=0, bright_b=0):
    """
    The BRAIN of the operation. Decides which image is 'better'.
    Priorities:
    1. Burst Detection (Time delta < 1s) -> Prioritize Sharpness heavily.
    2. Resolution -> Higher is better.
    3. File Size -> Higher implies less compression.
    4. Duration (Video) -> Longer is better.
    5. Format -> RAW > HEIC > JPG.
    """
    score_a = 0
    score_b = 0
    reasons = []

    def get_meta(a):
        exif = a.get('exifInfo', {}) or {}
        w = exif.get('exifImageWidth') or exif.get('imageWidth') or 0
        h = exif.get('exifImageHeight') or exif.get('imageHeight') or 0
        s = exif.get('fileSizeInByte') or exif.get('fileSize') or 0
        dur = a.get('duration') or 0
        dt = parse_date(a.get('fileCreatedAt'))
        return (w * h), s, a.get('originalFileName', '').lower(), dur, dt

    res_a, size_a, name_a, dur_a, date_a = get_meta(asset_a)
    res_b, size_b, name_b, dur_b, date_b = get_meta(asset_b)
    is_video = asset_a.get('type') == 'VIDEO'

    # Check for Burst (Time delta < 1s)
    is_burst = False
    if date_a and date_b:
        delta = abs((date_a - date_b).total_seconds())
        if delta < BURST_TIME_THRESHOLD:
            is_burst = True

    # 1. SHARPNESS
    if not is_video and (sharp_a > 10 or sharp_b > 10):
        diff = abs(sharp_a - sharp_b)
        avg = (sharp_a + sharp_b) / 2
        pct_diff = (diff / avg) * 100 if avg > 0 else 0
        # If burst, we are extremely sensitive to sharpness (10% diff matters)
        threshold = 10 if is_burst else 15
        if pct_diff > threshold:
            weight = 5 if is_burst else 4
            if sharp_a > sharp_b:
                score_a += weight
                reasons.append(f"Left is sharper (+{int(pct_diff)}%)")
            else:
                score_b += weight
                reasons.append(f"Right is sharper (+{int(pct_diff)}%)")

    # 2. RESOLUTION
    if res_a > res_b:
        score_a += 3
        reasons.append("Left has higher resolution")
    elif res_b > res_a:
        score_b += 3
        reasons.append("Right has higher resolution")

    # 3. FILE SIZE
    if size_a > size_b:
        score_a += 1
        reasons.append("Left file is larger")
    elif size_b > size_a:
        score_b += 1
        reasons.append("Right file is larger")
    
    # 4. VIDEO DURATION / PHOTO FORMAT
    if is_video:
        if str(dur_a) > str(dur_b):
             score_a += 3
             reasons.append("Left is longer duration")
        elif str(dur_b) > str(dur_a):
             score_b += 3
             reasons.append("Right is longer duration")
    else:
        raw_formats = ['dng', 'cr2', 'nef', 'arw', 'rw2']
        fmt_a = name_a.split('.')[-1] if '.' in name_a else ''
        fmt_b = name_b.split('.')[-1] if '.' in name_b else ''
        if fmt_a in raw_formats and fmt_b not in raw_formats:
            score_a += 5
            reasons.append("Left is RAW format")
        elif fmt_b in raw_formats and fmt_a not in raw_formats:
            score_b += 5
            reasons.append("Right is RAW format")
        
    if score_a == 0 and score_b == 0:
        return "equal", ["Identical technical specs"]
    if score_a > score_b: return "left", reasons
    elif score_b > score_a: return "right", reasons
    return "equal", ["Specs are balanced"]

def render_comparison_row(label, val_a, val_b, better="none"):
    class_a = "val-win" if better == "left" else "val-lose"
    class_b = "val-win" if better == "right" else "val-lose"
    if better == "equal": class_a = class_b = "val-lose"
    return f"""<tr><td class='{class_a}' style='text-align:right;'>{val_a}</td><td class='label' style='text-align:center;'>{label}</td><td class='{class_b}' style='text-align:left;'>{val_b}</td></tr>"""

def inject_hotkey_script(winner):
    """ Injects JS to map Enter/Space to the winner's button """
    target_text = "Keep Left" if winner == "left" else "Keep Right" if winner == "right" else ""
    if target_text:
        js = f"""
        <script>
        document.addEventListener('keydown', function(e) {{
            if (e.key === 'Enter' || e.key === ' ') {{
                const buttons = Array.from(window.parent.document.querySelectorAll('button'));
                const targetBtn = buttons.find(b => b.innerText && b.innerText.includes("{target_text}"));
                if (targetBtn) {{
                    e.preventDefault();
                    targetBtn.click();
                }}
            }}
        }});
        </script>
        """
        st.components.v1.html(js, height=0, width=0)

# --- 7. MAIN UI ---
main_placeholder = st.empty()

st.title("🛡️ Duplicate Destroyer")

with st.sidebar:
    st.header("Configuration")
    
    if not st.session_state.connected:
        # LOGIN SCREEN
        saved_config = load_config()
        default_url = saved_config.get("url", "http://192.168.0.186:30041")
        default_key = saved_config.get("key", "")
        
        with st.form("login_form"):
            immich_url = st.text_input("Server URL", value=default_url)
            api_key = st.text_input("API Key", value=default_key, type="password")
            save_creds = st.checkbox("Save Details (Securely)", value=True)
            submitted = st.form_submit_button("🔌 Connect to Immich")
            
            if submitted:
                if not immich_url or not api_key:
                    st.error("Please fill in both URL and API Key.")
                else:
                    valid, result = verify_connection(immich_url, api_key)
                    if valid:
                        st.session_state.connected = True
                        st.session_state.auth_config = {"url": result, "key": api_key}
                        if save_creds:
                            save_config_securely(immich_url, api_key)
                        st.rerun()
                    else:
                        st.error(result)
    else:
        # LOGGED IN
        st.markdown(f"<div class='status-connected'>🟢 Connected</div>", unsafe_allow_html=True)
        st.caption(f"Server: {st.session_state.auth_config.get('url')}")
        
        if st.button("❌ Disconnect", type="primary"):
            handle_logout()
            st.rerun()
            
        st.divider()
        st.header("Scanner")
        scan_mode = st.radio("Mode", ["Photos 📷", "Videos 🎥"], index=0)
        asset_type = "IMAGE" if "Photos" in scan_mode else "VIDEO"
        st.session_state['scan_mode'] = scan_mode
        fetch_limit = st.number_input("Limit", 100, 50000, 500, step=100)
        sensitivity = st.slider("Strictness", 0, 10, 7)
        st.caption(f"Hash Threshold: {14 - sensitivity}")
        
        if st.button("🚀 Start Scan", type="primary", on_click=lambda: [st.session_state.update(scanned=False, matches=[], kill_list=[])]):
            clean_url = st.session_state.auth_config['url']
            api_key = st.session_state.auth_config['key']
            
            # Show Animation
            with main_placeholder.container():
                 st.markdown("""
                 <div class="scanner-box">
                    <div class="scanner-line"></div>
                    <div class="scanner-text">ANALYZING NEURAL HASHES...</div>
                 </div>
                 """, unsafe_allow_html=True)
            
            status = st.status(f"Scanning {scan_mode}...", expanded=True)
            
            try:
                # 1. Fetch Metadata
                url = f"{clean_url}/api/asset?take={fetch_limit}&order=desc&type={asset_type}"
                r = HTTP.get(url, headers=get_headers(api_key), timeout=20)
                if r.status_code != 200:
                    url = f"{clean_url}/api/search/metadata"
                    r = HTTP.post(url, json={"size": fetch_limit, "order": "desc", "type": asset_type}, headers=get_headers(api_key))
                
                try: assets = r.json()
                except: 
                    st.error("API Error: Server returned non-JSON.") 
                    st.stop()

                if isinstance(assets, dict): assets = assets.get('items', []) or assets.get('assets', {}).get('items', [])
                if not assets:
                    st.warning("No assets found.")
                    st.stop()

                # 2. Parallel Hashing
                bar = status.progress(0, "Analyzing...")
                valid_hashes = []
                with ThreadPoolExecutor(max_workers=8) as executor: 
                    futures = [executor.submit(fetch_and_hash, a, clean_url, api_key) for a in assets]
                    for i, f in enumerate(as_completed(futures)):
                        res = f.result()
                        if res: valid_hashes.append(res)
                        bar.progress((i+1)/len(assets))
                
                # 3. Compare Hashes
                status.write("Comparing...")
                records = [{"aid":h[0], "ph":h[1], "dh":h[2], "ph_int":int(str(h[1]), 16), "asset":h[3]} for h in valid_hashes]
                records.sort(key=lambda x: x["ph_int"])
                duplicates = []
                PH_THR = 14 - sensitivity # Higher Strictness = Lower Threshold
                if PH_THR < 2: PH_THR = 2
                WINDOW_SIZE = 200 
                for i in range(len(records)):
                    for j in range(i+1, min(len(records), i + WINDOW_SIZE)):
                        r1, r2 = records[i], records[j]
                        if (r1["ph"] - r2["ph"]) <= PH_THR and (r1["dh"] - r2["dh"]) <= PH_THR:
                            duplicates.append((r1["asset"], r2["asset"]))
                
                st.session_state.matches = duplicates
                st.session_state.scanned = True
                main_placeholder.empty()
                status.update(label="Complete!", state="complete", expanded=False)
                st.rerun()
            except Exception as e:
                st.error(str(e))

# Logic Branching for Main UI
if not st.session_state.connected:
    main_placeholder.info("👈 Please **Connect** to your Immich server in the sidebar.")
    
elif st.session_state.scanned:
    tab1, tab2 = st.tabs([f"🔍 Review ({len(st.session_state.matches)})", f"🗑️ Kill List ({len(st.session_state.kill_list)})"])
    
    with tab1:
        if not st.session_state.matches:
            st.success("🎉 No duplicates found!")
        else:
            pair = st.session_state.matches[0]
            initial_a1, initial_a2 = pair
            clean_url = st.session_state.auth_config['url']
            api_key = st.session_state.auth_config['key']

            fresh_a1 = refresh_asset_metadata(initial_a1['id'], clean_url, api_key)
            fresh_a2 = refresh_asset_metadata(initial_a2['id'], clean_url, api_key)
            a1 = fresh_a1 if fresh_a1 else initial_a1
            a2 = fresh_a2 if fresh_a2 else initial_a2

            with ThreadPoolExecutor(2) as pool:
                f1 = pool.submit(fetch_image_for_display, a1, clean_url, api_key)
                f2 = pool.submit(fetch_image_for_display, a2, clean_url, api_key)
                i1, size1_real = f1.result()
                i2, size2_real = f2.result()
            
            sharp1, bright1 = calculate_visual_metrics(i1)
            sharp2, bright2 = calculate_visual_metrics(i2)

            winner, reasons = analyze_winner(a1, a2, sharp1, sharp2, bright1, bright2)
            
            def get_meta_safe(asset):
                exif = asset.get('exifInfo', {}) or {}
                w = exif.get('exifImageWidth') or exif.get('imageWidth') or 0
                h = exif.get('exifImageHeight') or exif.get('imageHeight') or 0
                mp = round((w * h) / 1_000_000, 1)
                sz = asset.get('exifInfo', {}).get('fileSizeInByte', 0)
                fmt = asset.get('originalFileName', '').split('.')[-1].upper()
                dur = asset.get('duration', 'N/A')
                return w, h, mp, sz, fmt, dur

            w1, h1, mp1, s1, fmt1, dur1 = get_meta_safe(a1)
            w2, h2, mp2, s2, fmt2, dur2 = get_meta_safe(a2)

            # --- SINGLE WINDOW UI ---
            col_head_1, col_head_2 = st.columns(2)
            with col_head_1:
                if winner == "left": st.markdown("<div class='winner-badge'>🏆 RECOMMENDED</div>", unsafe_allow_html=True)
                elif winner == "equal": st.markdown("<div class='identical-badge'>⚖️ BALANCED</div>", unsafe_allow_html=True)
            with col_head_2:
                if winner == "right": st.markdown("<div class='winner-badge'>🏆 RECOMMENDED</div>", unsafe_allow_html=True)
                elif winner == "equal": st.markdown("<div class='identical-badge'>⚖️ BALANCED</div>", unsafe_allow_html=True)

            c1, c2 = st.columns(2)
            with c1:
                if i1: st.image(i1, use_container_width=True, caption=f"Sharpness: {sharp1}" if "Photos" in st.session_state.get('scan_mode', 'Photos') else None)
            with c2:
                if i2: st.image(i2, use_container_width=True, caption=f"Sharpness: {sharp2}" if "Photos" in st.session_state.get('scan_mode', 'Photos') else None)

            # --- ACTION BUTTONS (Placed Directly Below Images) ---
            st.markdown("<br>", unsafe_allow_html=True)
            b1, b2, b3, b4 = st.columns([1.5, 1, 1, 1.5])
            
            if b1.button("⬅️ KEEP LEFT", type="primary" if winner=="left" else "secondary"):
                st.session_state.matches.pop(0)
                st.session_state.kill_list.append(a2['id'])
                st.rerun()
            if b4.button("➡️ KEEP RIGHT", type="primary" if winner=="right" else "secondary"):
                st.session_state.matches.pop(0)
                st.session_state.kill_list.append(a1['id'])
                st.rerun()
            if b2.button("🤷 SKIP"):
                st.session_state.matches.pop(0)
                st.rerun()
            if b3.button("🗑️ BOTH"):
                st.session_state.matches.pop(0)
                st.session_state.kill_list.append(a1['id'])
                st.session_state.kill_list.append(a2['id'])
                st.rerun()

            # --- DATA BELOW BUTTONS (For Detail Check) ---
            st.divider()
            rows = render_comparison_row("Dimensions", f"{w1} x {h1}", f"{w2} x {h2}", "left" if (w1*h1) > (w2*h2) else "right" if (w2*h2) > (w1*h1) else "equal")
            if "VIDEO" in a1.get('type', 'IMAGE'):
                 rows += render_comparison_row("Duration", dur1, dur2, "left" if str(dur1) > str(dur2) else "right" if str(dur2) > str(dur1) else "equal")
            else:
                rows += render_comparison_row("Megapixels", f"{mp1} MP", f"{mp2} MP", "left" if mp1 > mp2 else "right" if mp2 > mp1 else "equal")
                rows += render_comparison_row("Sharpness", f"{sharp1}", f"{sharp2}", "left" if sharp1 > sharp2 * 1.1 else "right" if sharp2 > sharp1 * 1.1 else "equal")
            rows += render_comparison_row("File Size", f"{s1/1024/1024:.2f} MB", f"{s2/1024/1024:.2f} MB", "left" if s1 > s2 else "right" if s2 > s1 else "equal")
            st.markdown(f"""<table class="comp-table">{rows}</table>""", unsafe_allow_html=True)

            inject_hotkey_script(winner)

    with tab2:
        if st.session_state.kill_list:
            st.markdown(f"### 🗑️ Pending Deletion: {len(st.session_state.kill_list)} items")
            st.dataframe(st.session_state.kill_list, use_container_width=True)
            if st.button("🔥 CONFIRM DELETE", type="primary"):
                clean_url = st.session_state.auth_config['url']
                api_key = st.session_state.auth_config['key']
                headers = get_headers(api_key)
                payload = {"ids": st.session_state.kill_list}
                try:
                    res = HTTP.delete(f"{clean_url}/api/assets", json=payload, headers=headers)
                    if res.status_code == 404: res = HTTP.delete(f"{clean_url}/api/asset", json=payload, headers=headers)
                    if res.status_code in [200, 201, 204]:
                        st.balloons()
                        st.success("Deleted!")
                        st.session_state.kill_list = []
                        st.rerun()
                    else: st.error(f"Failed: {res.text}")
                except Exception as e: st.error(str(e))
        else:
            st.info("Kill list is empty.")
else:
    if st.session_state.connected:
        main_placeholder.info("👆 Start a scan in the sidebar.")