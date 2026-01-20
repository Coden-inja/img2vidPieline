import os
import sys
import json
import shutil
import subprocess
from pathlib import Path
from datetime import datetime
from PIL import Image
from google.oauth2 import service_account
from googleapiclient.discovery import build

def log(msg):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)

log("Notebook started")

def gpu_available():
    try:
        result = subprocess.run(
            ["nvidia-smi"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True
        )
        return result.returncode == 0
    except FileNotFoundError:
        return False

GPU_ENABLED = gpu_available()

log(f"GPU available: {GPU_ENABLED}")

def check_ffmpeg():
    try:
        subprocess.run(
            ["ffmpeg", "-version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True
        )
        return True
    except Exception:
        return False

assert check_ffmpeg(), "FFmpeg not found"
log("FFmpeg is available")

# --- Google Drive Authentication (using Service Account for VPS) ---
# Define the path to your service account key JSON file
# This path will be set via environment variable in a production VPS environment
SERVICE_ACCOUNT_FILE = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "/etc/google-credentials/service_account_key.json")

# Define the required Google Drive API scopes
SCOPES = ['https://www.googleapis.com/auth/drive'] # Full Drive access

log(f"Attempting Google Drive authentication using service account file: {SERVICE_ACCOUNT_FILE}")

try:
    # Create credentials using the service account file
    credentials = service_account.Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE, scopes=SCOPES
    )

    # Build the Drive service using these credentials
    drive = build('drive', 'v3', credentials=credentials)

    log("Google Drive authenticated using service account successfully.")

except FileNotFoundError:
    log(f"ERROR: Service account key file not found at '{SERVICE_ACCOUNT_FILE}'. "
        "Please ensure the file exists and the path is correct. "
        "Refer to the 'Secure Credentials Handling' instructions.")
    raise # Re-raise to stop script execution if authentication is critical
except Exception as e:
    log(f"ERROR: Failed to authenticate Google Drive with service account: {e}")
    raise # Re-raise to stop script execution if authentication is critical

# --- Configuration ---
CONFIG = {
    "INBOX_FOLDER_ID": os.getenv("INBOX_FOLDER_ID"), # Replace with your inbox folder ID
    "OUTBOX_FOLDER_ID": os.getenv("OUTBOX_FOLDER_ID"), # Replace with your outbox folder ID
    "TMP_ROOT": os.getenv("TMP_ROOT", "/tmp/house_video_pipeline"),
    "IMAGE_DURATION_SEC": 3,
    "SCALE_W": 1080,
    "SCALE_H": 1920,
    "CROP_W": 1080,
    "CROP_H": 1920,
    "FPS": 30,
    "TRANSITION": "fade"
}

Path(CONFIG["TMP_ROOT"]).mkdir(parents=True, exist_ok=True)

log("Config loaded")

# --- Drive Helper Functions ---
def list_subfolders(parent_id):
    query = f"'{parent_id}' in parents and mimeType='application/vnd.google-apps.folder'"
    res = drive.files().list(q=query, fields="files(id, name)").execute()
    return res.get("files", [])

def list_images(folder_id):
    query = f"'{folder_id}' in parents and mimeType contains 'image/'"
    res = drive.files().list(q=query, fields="files(id, name)").execute()
    return res.get("files", [])

def download_file(file_id, dest):
    request = drive.files().get_media(fileId=file_id)
    with open(dest, "wb") as f:
        f.write(request.execute())

def upload_file(src, parent_id):
    from googleapiclient.http import MediaFileUpload
    file_metadata = {"name": Path(src).name, "parents": [parent_id]}
    media = MediaFileUpload(src, resumable=True)
    drive.files().create(body=file_metadata, media_body=media).execute()

def delete_folder(folder_id):
    drive.files().delete(fileId=folder_id).execute()

# --- Image Processing Functions ---
def normalize_and_rename_images(input_dir, output_dir):
    os.makedirs(output_dir, exist_ok=True)

    files = sorted(
        f for f in os.listdir(input_dir)
        if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
    )

    if not files:
        raise ValueError("No valid images found")

    for idx, fname in enumerate(files):
        src = os.path.join(input_dir, fname)
        dst = os.path.join(output_dir, f"{idx:04d}.jpg")

        try:
            with Image.open(src) as img:
                img = img.convert("RGB")   # critical
                img.save(
                    dst,
                    format="JPEG",
                    quality=95,
                    subsampling=0,          # baseline JPEG
                    optimize=True
                )
        except Exception as e:
            raise RuntimeError(f"Invalid image: {fname}") from e

def images_to_video(image_dir, output_path):
    img_pattern = os.path.join(image_dir, "%04d.jpg")

    vf_filter = (
        f"scale={CONFIG['SCALE_W']}:{CONFIG['SCALE_H']}:"  # Scale up/down
        f"force_original_aspect_ratio=increase,"
        f"crop={CONFIG['CROP_W']}:{CONFIG['CROP_H']}"       # Crop to desired aspect ratio
    )

    cmd = [
        "ffmpeg",
        "-y",
        "-framerate", str(1 / CONFIG["IMAGE_DURATION_SEC"]), # Input framerate based on image duration
        "-i", img_pattern,
        "-vf", vf_filter,
        "-r", str(CONFIG["FPS"]),
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        output_path
    ]

    log(f"Running FFmpeg: {' '.join(cmd)}")
    subprocess.run(cmd, check=True)

def assert_video_valid(path):
    result = subprocess.check_output([
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        path
    ]).decode().strip()

    if float(result) < 0.1:
        raise RuntimeError(f"Invalid or zero-length video: {path}")

    log(f"Video OK: {path}, duration={result}s")

# --- Main Pipeline Logic ---
def process_house(folder):
    house_id = folder["id"]
    house_name = folder["name"]

    log(f"Processing house: {house_name}")

    work_dir = Path(CONFIG["TMP_ROOT"]) / house_name

    raw_img_dir = work_dir / "raw_images"
    clean_img_dir = work_dir / "images"
    vid_dir = work_dir / "videos"

    raw_img_dir.mkdir(parents=True, exist_ok=True)
    clean_img_dir.mkdir(parents=True, exist_ok=True)
    vid_dir.mkdir(parents=True, exist_ok=True)

    log("Listing images...")
    images = list_images(house_id)
    log(f"Found {len(images)} images")
    images.sort(key=lambda x: x["name"])

    for i, img in enumerate(images):
        log(f"Downloading image {i+1}/{len(images)}: {img['name']}")
        # Use original filename extension for download for better compatibility
        dest = raw_img_dir / img["name"]
        download_file(img["id"], dest)

    # Normalize and rename images into sequential JPGs
    normalize_and_rename_images(
        input_dir=str(raw_img_dir),
        output_dir=str(clean_img_dir)
    )

    video_path = vid_dir / f"{house_name}.mp4"

    images_to_video(
        image_dir=str(clean_img_dir),
        output_path=str(video_path)
    )
    assert_video_valid(str(video_path))

    upload_file(str(video_path), CONFIG["OUTBOX_FOLDER_ID"])
    delete_folder(house_id)

    shutil.rmtree(work_dir)
    log(f"Completed house: {house_name}")

def main():
    try:
        houses = list_subfolders(CONFIG["INBOX_FOLDER_ID"])
    except UnicodeDecodeError as e:
        log(f"ERROR: Could not list subfolders due to a decoding error. This usually means the INBOX_FOLDER_ID is incorrect, inaccessible, or points to a non-folder item. Please verify CONFIG['INBOX_FOLDER_ID']. Original error: {e}")
        return
    except Exception as e:
        log(f"ERROR: An unexpected error occurred while listing subfolders: {e}")
        return

    if not houses:
        log("No houses found in inbox")
        return

    for house in houses:
        try:
            process_house(house)
        except Exception as e:
            log(f"ERROR processing {house['name']}: {e}")

log("Starting pipeline")
main()
log("Pipeline finished")
