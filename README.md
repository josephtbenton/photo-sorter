# Photo Inbox Sorter

A lightweight web UI for sorting NAS inbox photos into event folders.

## What it does

- Scans your `_inbox` folder and reads EXIF dates from all photos
- Auto-detects event boundaries based on time gaps between shots
- Lets you name each event and choose a year folder
- Moves files into your `YYYY/Event Name/` folder structure
- Can also move files into existing event folders
- Shows thumbnails for JPEGs (RAW thumbnail support via Pillow)

## Setup on Synology NAS

### Option A: Docker Compose (recommended)

1. SSH into your NAS or use Container Manager
2. Copy this folder to your NAS (e.g., `/volume1/docker/photo-sorter/`)
3. If your photo library isn't at `/volume1/photos/Digital Camera Pics`, create a `.env` next to `docker-compose.yml`:

   ```bash
   cp .env.example .env
   # edit .env to point PHOTOS_DIR at your library
   ```

4. Run:

   ```bash
   cd /volume1/docker/photo-sorter
   docker compose up -d
   ```

5. Access at `http://your-nas-ip:8099`

### Option B: Run directly with Python

1. SSH into your NAS
2. Install dependencies: `pip install flask pillow`
3. Set `PHOTOS_ROOT` to your library path and run:

   ```bash
   PHOTOS_ROOT="/path/to/photos" python3 server.py
   ```

4. Access at `http://your-nas-ip:8099`

### Deploying from your laptop (optional)

A `deploy.sh` script is included that syncs this folder to the NAS over SSH and
restarts or rebuilds the container in one command.

1. On first use: `cp deploy.config.example deploy.config` and fill in your NAS IP / user.
2. Make sure you can `ssh <user>@<nas>` without a password (run `ssh-copy-id` once).
3. Run:

   ```bash
   ./deploy.sh restart   # sync + restart (picks up static/ and server.py changes)
   ./deploy.sh rebuild   # sync + full rebuild (needed for Dockerfile changes)
   ```

`deploy.config` is gitignored so your personal NAS details don't leave your machine.

## Configuration

Environment variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `PHOTOS_ROOT` | `/volume1/photos/Digital Camera Pics` | Root photo directory |
| `HOST` | `0.0.0.0` | Server bind address |
| `PORT` | `8099` | Server port |

## Workflow

1. `rsync` photos from SD card to `_inbox/` folder on NAS
2. Open the web UI
3. Adjust the time gap slider to tune event detection
4. Name each event group
5. Click "Move" to sort files into `YYYY/Event Name/` folders
6. Rescan to process remaining files

## File support

- **RAW**: ARW, CR2, CR3, NEF, ORF, RAF, RW2, DNG
- **Image**: JPG, JPEG, PNG, TIFF, HEIC
- **Video**: MP4, MOV, AVI

## Tips

- The time gap slider controls how many hours of silence between shots triggers a new event. 4 hours is a good default — increase it if your events are getting split unnecessarily.
- You can select individual files within an event if you need to split one event into multiple folders.
- The 📁 button lets you move files into an existing event folder.
