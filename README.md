## VPS Pipeline Deployment Guide

This guide assumes you have a Python script version of the notebook (`pipeline.py`).

### 1. VPS Setup
Log into your Linux VPS via SSH and run:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install python3 python3-pip ffmpeg -y
pip3 install google-api-python-client Pillow
```

### 2. Google Drive Service Account
*   Go to Google Cloud Console, create a new project, and enable the **Google Drive API**.
*   Create a **Service Account** (e.g., `pipeline-sa`), grant it the `Editor` role, and download its JSON key file (rename it `service_account_key.json`).
*   **Share your Google Drive 'Inbox' and 'Outbox' folders** with the service account's email address (found on the service account details page), granting `Editor` access.

* Note: ID is in the shared URL itself after the "folder/" and before "?"
Example : "https://drive.google.com/drive/folders/1ODFxe5pL2hLe3g56oaNbY5DKy71tOYJG "                              
Here id is - 1ODFxe5pL2hLe3g56oaNbY5DKy71tOYJG

### 3. Securely Store Credentials
*   Transfer `service_account_key.json` to your VPS (e.g., to `/tmp`).
    `scp /path/to/local/service_account_key.json user@your_vps_ip:/tmp/`
*   On the VPS, move and secure the key:
```bash
sudo mkdir -p /etc/google-credentials/
sudo mv /tmp/service_account_key.json /etc/google-credentials/service_account_key.json
sudo chmod 400 /etc/google-credentials/service_account_key.json
sudo chown your_user:your_user /etc/google-credentials/service_account_key.json
```

### 4. Configure Your `pipeline.py` Script
Edit your `pipeline.py` script to use environment variables for sensitive settings. Add `import os` and modify your config like this:

```python
import os

SERVICE_ACCOUNT_FILE = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "/etc/google-credentials/service_account_key.json")

CONFIG = {
    "INBOX_FOLDER_ID": os.getenv("INBOX_FOLDER_ID", ""),
    "OUTBOX_FOLDER_ID": os.getenv("OUTBOX_FOLDER_ID", ""),
    "TMP_ROOT": os.getenv("TMP_ROOT", "/tmp/house_video_pipeline"),
    # ... keep other CONFIG values as is (e.g., IMAGE_DURATION_SEC, SCALE_W, etc.)
}

# Replace the old google.colab.auth block with:
# from google.oauth2 import service_account
# from googleapiclient.discovery import build
# credentials = service_account.Credentials.from_service_account_file(SERVICE_ACCOUNT_FILE, scopes=['https://www.googleapis.com/auth/drive'])
# drive = build('drive', 'v3', credentials=credentials)
# log("Google Drive authenticated using service account")
```

### 5. Deploy and Run the Script
*   Transfer `pipeline.py` to your VPS (e.g., `~/video_pipeline/`).
    `scp pipeline.py user@your_vps_ip:~/video_pipeline/`
*   On VPS, set environment variables and run:
```bash
cd ~/video_pipeline/
export GOOGLE_APPLICATION_CREDENTIALS="/etc/google-credentials/service_account_key.json"
export INBOX_FOLDER_ID="YOUR_ACTUAL_INBOX_ID"
export OUTBOX_FOLDER_ID="YOUR_ACTUAL_OUTBOX_ID"
export TMP_ROOT="/var/tmp/video_pipeline" # Or use default from script

python3 pipeline.py # For testing
```
*   For background execution:
    `nohup python3 pipeline.py > pipeline.log 2>&1 &`
*   For scheduled runs (e.g., every hour), edit crontab (`crontab -e`) and add:
    `0 * * * * . $HOME/.bashrc; python3 ~/video_pipeline/pipeline.py >> ~/video_pipeline/cron.log 2>&1`

### 6. Monitoring
*   Check `pipeline.log` or `cron.log` for output and errors.
*   Set up system-level alerts for critical errors if needed.
