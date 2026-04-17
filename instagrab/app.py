import re

import instaloader
import yt_dlp
from flask import Flask, render_template, request, jsonify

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


def get_post_media_urls(shortcode: str) -> dict:
    """Extract direct media URLs from an Instagram post (no downloading).

    Returns dict with 'images' and 'videos' lists of URLs.
    """
    loader = instaloader.Instaloader(
        download_pictures=False,
        download_videos=False,
        download_video_thumbnails=False,
        download_geotags=False,
        download_comments=False,
        save_metadata=False,
        compress_json=False,
    )

    post = instaloader.Post.from_shortcode(loader.context, shortcode)

    images = []
    videos = []

    if post.typename == "GraphSidecar":
        for node in post.get_sidecar_nodes():
            if node.is_video:
                videos.append(node.video_url)
            else:
                images.append(node.display_url)
    elif post.is_video:
        videos.append(post.video_url)
    else:
        images.append(post.url)

    return {"images": images, "videos": videos}


def get_reel_direct_url(url: str) -> str:
    """Extract the direct video URL for a reel using yt-dlp (no downloading)."""
    ydl_opts = {
        "format": "best[ext=mp4]/best",
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)
        return info["url"]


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
        media = get_post_media_urls(shortcode)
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
        direct_url = get_reel_direct_url(url)
        return jsonify({
            "shortcode": shortcode,
            "url": direct_url,
        })
    except Exception as e:
        return jsonify({"error": f"Failed to fetch reel: {str(e)}"}), 500


# Proxy endpoint — browser can't fetch Instagram CDN directly (CORS)
@app.route("/proxy")
def proxy_media():
    """Proxy Instagram CDN media to bypass CORS restrictions."""
    import requests as req

    media_url = request.args.get("url", "")
    if not media_url:
        return "Missing url param", 400

    # Only allow Instagram CDN domains
    allowed = ("instagram", "cdninstagram", "fbcdn")
    if not any(domain in media_url for domain in allowed):
        return "URL not allowed", 403

    try:
        resp = req.get(media_url, timeout=30, stream=True)
        from flask import Response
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
    debug = os.environ.get("RENDER") is None
    app.run(debug=debug, host="0.0.0.0", port=port)
