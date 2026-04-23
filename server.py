#!/usr/bin/env python3
"""
Photo Inbox Sorter
A lightweight web UI for sorting NAS inbox photos into event folders.
Uses exiftool for fast EXIF reading and RAW thumbnail extraction.
"""

import os
import json
import shutil
import subprocess
import hashlib
from datetime import datetime
from pathlib import Path
from io import BytesIO
from flask import Flask, jsonify, request, send_file, send_from_directory, Response, stream_with_context
from PIL import Image

# ── Configuration ──────────────────────────────────────────────
PHOTOS_ROOT = os.environ.get("PHOTOS_ROOT", "/volume1/photos/Digital Camera Pics")
INBOX_DIR = os.path.join(PHOTOS_ROOT, "_inbox")
THUMB_CACHE_DIR = os.environ.get("THUMB_CACHE", "/tmp/photo-sorter-thumbs")
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8099"))

SUPPORTED_EXTENSIONS = {
    ".arw", ".cr2", ".cr3", ".nef", ".orf", ".raf", ".rw2", ".dng",  # RAW
    ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".heic", ".heif",       # Standard
    ".mp4", ".mov", ".avi",                                            # Video
}

RAW_EXTENSIONS = {".arw", ".cr2", ".cr3", ".nef", ".orf", ".raf", ".rw2", ".dng"}

app = Flask(__name__)
os.makedirs(THUMB_CACHE_DIR, exist_ok=True)


# ── Helpers ────────────────────────────────────────────────────

def exiftool_batch_dates(filepaths):
    """
    Use exiftool to read dates from many files at once.
    Returns a dict of filepath -> datetime.
    This is MUCH faster than opening each file individually.
    """
    if not filepaths:
        return {}

    try:
        cmd = [
            "exiftool", "-json", "-fast2",
            "-DateTimeOriginal", "-CreateDate", "-FileModifyDate",
            "-d", "%Y-%m-%dT%H:%M:%S",
        ] + filepaths

        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=300
        )

        if result.returncode != 0:
            return {}

        data = json.loads(result.stdout)
        dates = {}

        for entry in data:
            fp = entry.get("SourceFile", "")
            date_str = (
                entry.get("DateTimeOriginal")
                or entry.get("CreateDate")
                or entry.get("FileModifyDate")
            )

            if date_str and date_str != "0000:00:00 00:00:00":
                try:
                    dates[fp] = datetime.fromisoformat(date_str)
                except (ValueError, TypeError):
                    pass

        return dates

    except Exception as e:
        print(f"exiftool batch error: {e}")
        return {}


def extract_raw_thumbnail(filepath, max_size=400):
    """
    Use exiftool to extract the embedded JPEG preview from a RAW file.
    Returns path to cached thumbnail or None.
    """
    # Check cache first
    file_hash = hashlib.md5(filepath.encode()).hexdigest()
    cache_path = os.path.join(THUMB_CACHE_DIR, f"{file_hash}.jpg")

    if os.path.exists(cache_path):
        return cache_path

    try:
        # Extract the largest embedded preview
        result = subprocess.run(
            ["exiftool", "-b", "-PreviewImage", filepath],
            capture_output=True, timeout=30
        )

        if result.returncode == 0 and len(result.stdout) > 1000:
            img = Image.open(BytesIO(result.stdout))
            img.thumbnail((max_size, max_size))
            img.save(cache_path, format="JPEG", quality=75)
            return cache_path

        # Fallback: try JpgFromRaw (some cameras use this tag)
        result = subprocess.run(
            ["exiftool", "-b", "-JpgFromRaw", filepath],
            capture_output=True, timeout=30
        )

        if result.returncode == 0 and len(result.stdout) > 1000:
            img = Image.open(BytesIO(result.stdout))
            img.thumbnail((max_size, max_size))
            img.save(cache_path, format="JPEG", quality=75)
            return cache_path

    except Exception as e:
        print(f"Thumbnail extraction error for {filepath}: {e}")

    return None


def scan_inbox():
    """Scan inbox directory and return file info with EXIF dates."""
    if not os.path.exists(INBOX_DIR):
        return []

    # Collect all supported files
    all_files = []
    for root, dirs, filenames in os.walk(INBOX_DIR):
        dirs[:] = [d for d in dirs if d not in ("@eaDir", "#recycle")]
        for filename in filenames:
            ext = os.path.splitext(filename)[1].lower()
            if ext not in SUPPORTED_EXTENSIONS:
                continue
            filepath = os.path.join(root, filename)
            all_files.append((filepath, filename, ext))

    # Batch read EXIF dates with exiftool (fast!)
    filepaths = [f[0] for f in all_files]

    # Process in batches to avoid command line length limits
    batch_size = 500
    all_dates = {}
    for i in range(0, len(filepaths), batch_size):
        batch = filepaths[i:i + batch_size]
        batch_dates = exiftool_batch_dates(batch)
        all_dates.update(batch_dates)

    # Build file list
    files = []
    for filepath, filename, ext in all_files:
        rel_path = os.path.relpath(filepath, INBOX_DIR)
        date = all_dates.get(filepath)
        size = os.path.getsize(filepath)

        files.append({
            "filename": filename,
            "rel_path": rel_path,
            "date": date.isoformat() if date else None,
            "timestamp": date.timestamp() if date else 0,
            "size": size,
            "ext": ext,
            "is_raw": ext in RAW_EXTENSIONS,
        })

    files.sort(key=lambda f: f["timestamp"])
    return files


def detect_event_boundaries(files, gap_hours=4):
    """
    Group files into events based on time gaps.
    If there's more than `gap_hours` between consecutive photos,
    that's considered a new event.
    """
    if not files:
        return []

    gap_seconds = gap_hours * 3600
    events = []
    current_event = [files[0]]

    for i in range(1, len(files)):
        prev_ts = files[i - 1]["timestamp"]
        curr_ts = files[i]["timestamp"]

        if curr_ts - prev_ts > gap_seconds and prev_ts > 0 and curr_ts > 0:
            events.append(current_event)
            current_event = [files[i]]
        else:
            current_event.append(files[i])

    if current_event:
        events.append(current_event)

    return events


_folder_info_cache = {}  # sub_path -> (dir_mtime, info_dict)


def get_folder_info(sub_path, sub_name):
    """
    Returns {name, file_count, first_date, last_date} for a folder.
    Date range comes from file mtimes (cheap; avoids exiftool).
    Cached by directory mtime so repeated calls are O(1).
    """
    try:
        dir_mtime = os.path.getmtime(sub_path)
    except OSError:
        dir_mtime = 0

    cached = _folder_info_cache.get(sub_path)
    if cached and cached[0] == dir_mtime:
        return cached[1]

    count = 0
    min_mtime = None
    max_mtime = None
    try:
        entries = os.listdir(sub_path)
    except OSError:
        entries = []

    for f in entries:
        ext = os.path.splitext(f)[1].lower()
        if ext not in SUPPORTED_EXTENSIONS:
            continue
        try:
            mtime = os.path.getmtime(os.path.join(sub_path, f))
        except OSError:
            continue
        count += 1
        if min_mtime is None or mtime < min_mtime:
            min_mtime = mtime
        if max_mtime is None or mtime > max_mtime:
            max_mtime = mtime

    info = {
        "name": sub_name,
        "file_count": count,
        "first_date": datetime.fromtimestamp(min_mtime).isoformat() if min_mtime else None,
        "last_date": datetime.fromtimestamp(max_mtime).isoformat() if max_mtime else None,
    }
    _folder_info_cache[sub_path] = (dir_mtime, info)
    return info


def get_existing_folders():
    """Get the existing year/event folder structure with mtime-based date ranges."""
    structure = {}
    if not os.path.exists(PHOTOS_ROOT):
        return structure

    for item in sorted(os.listdir(PHOTOS_ROOT)):
        item_path = os.path.join(PHOTOS_ROOT, item)
        if os.path.isdir(item_path) and item not in ("_inbox", "#recycle", "@eaDir"):
            subfolders = []
            for sub in sorted(os.listdir(item_path)):
                sub_path = os.path.join(item_path, sub)
                if os.path.isdir(sub_path) and sub not in ("#recycle", "@eaDir"):
                    subfolders.append(get_folder_info(sub_path, sub))
            structure[item] = subfolders

    return structure


# ── API Routes ─────────────────────────────────────────────────

@app.route("/")
def index():
    return send_file("static/index.html")


@app.route("/api/scan")
def api_scan():
    """Scan inbox and return a flat file list. Event grouping happens client-side."""
    files = scan_inbox()
    return jsonify({
        "files": files,
        "total_files": len(files),
        "inbox_path": INBOX_DIR,
    })


@app.route("/api/scan-stream")
def api_scan_stream():
    """
    Stream the inbox scan as SSE: emits a 'start' event with the total file
    count, then 'batch' events containing groups of files as exiftool finishes
    each batch, then a 'done' event.
    """
    def sse(event, payload):
        return f"event: {event}\ndata: {json.dumps(payload)}\n\n"

    @stream_with_context
    def generate():
        if not os.path.exists(INBOX_DIR):
            yield sse("start", {"total": 0, "inbox_path": INBOX_DIR})
            yield sse("done", {})
            return

        # Walk the inbox (fast, no EXIF yet)
        all_files = []
        for root, dirs, filenames in os.walk(INBOX_DIR):
            dirs[:] = [d for d in dirs if d not in ("@eaDir", "#recycle")]
            for filename in filenames:
                ext = os.path.splitext(filename)[1].lower()
                if ext not in SUPPORTED_EXTENSIONS:
                    continue
                filepath = os.path.join(root, filename)
                all_files.append((filepath, filename, ext))

        yield sse("start", {"total": len(all_files), "inbox_path": INBOX_DIR})

        batch_size = 100
        for i in range(0, len(all_files), batch_size):
            batch = all_files[i:i + batch_size]
            batch_paths = [fp for fp, _, _ in batch]
            dates = exiftool_batch_dates(batch_paths)

            files_out = []
            for filepath, filename, ext in batch:
                rel_path = os.path.relpath(filepath, INBOX_DIR)
                date = dates.get(filepath)
                try:
                    size = os.path.getsize(filepath)
                except OSError:
                    size = 0
                files_out.append({
                    "filename": filename,
                    "rel_path": rel_path,
                    "date": date.isoformat() if date else None,
                    "timestamp": date.timestamp() if date else 0,
                    "size": size,
                    "ext": ext,
                    "is_raw": ext in RAW_EXTENSIONS,
                })

            yield sse("batch", {"files": files_out})

        yield sse("done", {})

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.route("/api/folders")
def api_folders():
    """Get existing folder structure."""
    return jsonify(get_existing_folders())


@app.route("/api/thumbnail/<path:rel_path>")
def api_thumbnail(rel_path):
    """Serve a thumbnail for a photo."""
    filepath = os.path.join(INBOX_DIR, rel_path)
    if not os.path.exists(filepath):
        return "Not found", 404

    ext = os.path.splitext(filepath)[1].lower()

    # For RAW files, extract embedded JPEG preview via exiftool
    if ext in RAW_EXTENSIONS:
        cache_path = extract_raw_thumbnail(filepath)
        if cache_path:
            return send_file(cache_path, mimetype="image/jpeg")
        return "Cannot generate thumbnail", 500

    # For JPEGs/PNGs, serve a resized version
    if ext in (".jpg", ".jpeg", ".png"):
        try:
            file_hash = hashlib.md5(filepath.encode()).hexdigest()
            cache_path = os.path.join(THUMB_CACHE_DIR, f"{file_hash}.jpg")

            if os.path.exists(cache_path):
                return send_file(cache_path, mimetype="image/jpeg")

            img = Image.open(filepath)
            img.thumbnail((400, 400))
            img.save(cache_path, format="JPEG", quality=75)
            return send_file(cache_path, mimetype="image/jpeg")
        except Exception:
            return "Cannot generate thumbnail", 500

    return "Unsupported format", 415


@app.route("/api/move", methods=["POST"])
def api_move():
    """Move files from inbox to a named event folder."""
    data = request.json
    year = data.get("year")
    event_name = data.get("event_name")
    file_paths = data.get("files", [])

    if not year or not event_name or not file_paths:
        return jsonify({"error": "Missing year, event_name, or files"}), 400

    dest_dir = os.path.join(PHOTOS_ROOT, str(year), event_name)
    os.makedirs(dest_dir, exist_ok=True)

    moved = []
    errors = []

    for rel_path in file_paths:
        src = os.path.join(INBOX_DIR, rel_path)
        dst = os.path.join(dest_dir, os.path.basename(rel_path))

        try:
            if os.path.exists(src):
                if os.path.exists(dst):
                    base, ext = os.path.splitext(os.path.basename(rel_path))
                    counter = 1
                    while os.path.exists(dst):
                        dst = os.path.join(dest_dir, f"{base}_{counter}{ext}")
                        counter += 1

                shutil.move(src, dst)
                moved.append(rel_path)
            else:
                errors.append({"file": rel_path, "error": "File not found"})
        except Exception as e:
            errors.append({"file": rel_path, "error": str(e)})

    return jsonify({
        "moved": len(moved),
        "errors": errors,
        "destination": dest_dir,
    })


@app.route("/api/move-to-existing", methods=["POST"])
def api_move_to_existing():
    """Move files from inbox to an existing event folder."""
    data = request.json
    folder_path = data.get("folder_path")
    file_paths = data.get("files", [])

    if not folder_path or not file_paths:
        return jsonify({"error": "Missing folder_path or files"}), 400

    dest_dir = os.path.join(PHOTOS_ROOT, folder_path)
    if not os.path.exists(dest_dir):
        return jsonify({"error": "Destination folder does not exist"}), 404

    moved = []
    errors = []

    for rel_path in file_paths:
        src = os.path.join(INBOX_DIR, rel_path)
        dst = os.path.join(dest_dir, os.path.basename(rel_path))

        try:
            if os.path.exists(src):
                if os.path.exists(dst):
                    base, ext = os.path.splitext(os.path.basename(rel_path))
                    counter = 1
                    while os.path.exists(dst):
                        dst = os.path.join(dest_dir, f"{base}_{counter}{ext}")
                        counter += 1

                shutil.move(src, dst)
                moved.append(rel_path)
            else:
                errors.append({"file": rel_path, "error": "File not found"})
        except Exception as e:
            errors.append({"file": rel_path, "error": str(e)})

    return jsonify({
        "moved": len(moved),
        "errors": errors,
        "destination": dest_dir,
    })


# ── Main ───────────────────────────────────────────────────────

if __name__ == "__main__":
    os.makedirs(os.path.join(os.path.dirname(__file__), "static"), exist_ok=True)
    print(f"\n📸 Photo Inbox Sorter")
    print(f"   Photos root: {PHOTOS_ROOT}")
    print(f"   Inbox:       {INBOX_DIR}")
    print(f"   Server:      http://{HOST}:{PORT}")
    print(f"   Thumb cache: {THUMB_CACHE_DIR}\n")
    app.run(host=HOST, port=PORT, debug=False)
