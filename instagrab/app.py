import re

import yt_dlp
from flask import Flask, render_template, request, jsonify, Response
import requests as req

app = Flask(__name__)


def extract_shortcode(url: str) -> str | None:
    """Extract the shortcode from an Instagram post/reel URL."""
    patterns = [
        r"instagram\.com/p/([A-Za-z0-9_-]+)",
        r"instagram\.com/reel/([A-Za-z0-9_-]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return None


def get_media_urls_ytdlp(url: str) -> dict:
    """Extract direct media URLs from an Instagram post/reel using yt-dlp.

    Works for single posts, carousels, and reels without authentication.
    Returns dict with 'images' and 'videos' lists of URLs.
    """
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": False,
        "no_check_certificates": True,
        "socket_timeout": 10,
        "extractor_args": {"instagram": {"skip": ["dash"]}},
    }

    images = []
    videos = []

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)

        if info is None:
            return {"images": [], "videos": []}

        # Carousel / multi-post — yt-dlp returns entries
        if "entries" in info and info["entries"]:
            for entry in info["entries"]:
                if entry is None:
                    continue
                if entry.get("ext") in ("mp4", "webm") or entry.get("vcodec", "none") != "none":
                    videos.append(entry["url"])
                else:
                    img_url = entry.get("url") or entry.get("thumbnail")
                    if img_url:
                        images.append(img_url)
        else:
            # Single item
            if info.get("ext") in ("mp4", "webm") or info.get("vcodec", "none") != "none":
                videos.append(info["url"])
            else:
                img_url = info.get("url") or info.get("thumbnail")
                if img_url:
                    images.append(img_url)

    return {"images": images, "videos": videos}


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/get-post-urls", methods=["POST"])
def get_post_urls():
    """Extract media URLs from an Instagram post (fast, no download)."""
    url = request.form.get("post_url", "").strip()
    if not url:
        return jsonify({"error": "Please provide an Instagram post URL"}), 400

    shortcode = extract_shortcode(url)
    if not shortcode:
        return jsonify({"error": "Invalid Instagram URL"}), 400

    try:
        media = get_media_urls_ytdlp(url)
        if not media["images"] and not media["videos"]:
            return jsonify({"error": "No content found in this post"}), 404

        return jsonify({
            "shortcode": shortcode,
            "images": media["images"],
            "videos": media["videos"],
        })
    except Exception as e:
        return jsonify({"error": f"Failed to fetch post: {str(e)}"}), 500


@app.route("/get-reel-url", methods=["POST"])
def get_reel_url():
    """Extract the direct video URL for a reel (fast, no download)."""
    url = request.form.get("reel_url", "").strip()
    if not url:
        return jsonify({"error": "Please provide an Instagram reel URL"}), 400

    shortcode = extract_shortcode(url)
    if not shortcode:
        return jsonify({"error": "Invalid Instagram URL"}), 400

    try:
        ydl_opts = {
            "format": "best[ext=mp4]/best",
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
        }

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            direct_url = info["url"]

        return jsonify({
            "shortcode": shortcode,
            "url": direct_url,
        })
    except Exception as e:
        return jsonify({"error": f"Failed to fetch reel: {str(e)}"}), 500


@app.route("/proxy")
def proxy_media():
    """Proxy Instagram CDN media to bypass CORS restrictions."""
    media_url = request.args.get("url", "")
    if not media_url:
        return "Missing url param", 400

    # Only allow Instagram/Facebook CDN domains
    allowed = ("instagram", "cdninstagram", "fbcdn", "scontent")
    if not any(domain in media_url for domain in allowed):
        return "URL not allowed", 403

    try:
        resp = req.get(media_url, timeout=30, stream=True, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        })
        return Response(
            resp.iter_content(chunk_size=8192),
            content_type=resp.headers.get("Content-Type", "application/octet-stream"),
            headers={
                "Cache-Control": "public, max-age=3600",
                "Access-Control-Allow-Origin": "*",
            },
        )
    except Exception:
        return "Failed to fetch media", 502


if __name__ == "__main__":
    import os
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("VERCEL") is None
    app.run(debug=debug, host="0.0.0.0", port=port)
