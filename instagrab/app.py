import json
import re

import requests as req
from flask import Flask, render_template, request, jsonify, Response

app = Flask(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.instagram.com/",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "same-origin",
}


def extract_shortcode(url: str) -> str | None:
    """Extract the shortcode from an Instagram post/reel URL."""
    patterns = [
        r"instagram\.com/p/([A-Za-z0-9_-]+)",
        r"instagram\.com/reel/([A-Za-z0-9_-]+)",
        r"instagram\.com/reels?/([A-Za-z0-9_-]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return None


def scrape_embed_page(shortcode: str) -> dict:
    """Scrape media URLs from Instagram's public embed page.

    Uses multiple extraction strategies to handle different HTML formats
    that Instagram may serve to different IPs/regions.
    """
    embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned/"
    resp = req.get(embed_url, headers=HEADERS, timeout=10)
    resp.raise_for_status()
    html = resp.text

    images = []
    videos = []

    # Strategy 1: Double-escaped JSON (most common format)
    # Pattern: \"display_url\":\"https:\/\/scontent...\"
    display_matches = re.findall(r'\\"display_url\\":\\"(.*?)\\"', html)
    seen = set()
    for raw in display_matches:
        clean = _unescape_url(raw)
        if clean and clean not in seen:
            seen.add(clean)
            images.append(clean)

    video_matches = re.findall(r'\\"video_url\\":\\"(.*?)\\"', html)
    seen_v = set()
    for raw in video_matches:
        clean = _unescape_url(raw)
        if clean and clean not in seen_v:
            seen_v.add(clean)
            videos.append(clean)

    # Strategy 2: Single-escaped JSON (alternate format)
    if not images:
        display_matches2 = re.findall(r'"display_url"\s*:\s*"(https?://[^"]+)"', html)
        for raw in display_matches2:
            clean = _unescape_url(raw)
            if clean and clean not in seen:
                seen.add(clean)
                images.append(clean)

    if not videos:
        video_matches2 = re.findall(r'"video_url"\s*:\s*"(https?://[^"]+)"', html)
        for raw in video_matches2:
            clean = _unescape_url(raw)
            if clean and clean not in seen_v:
                seen_v.add(clean)
                videos.append(clean)

    # Strategy 3: EmbeddedMediaImage class on img tags
    if not images:
        img_tags = re.findall(
            r'class="EmbeddedMediaImage"[^>]*src="(https?://[^"]+)"', html
        )
        for url in img_tags:
            clean = url.replace("&amp;", "&")
            if clean not in images:
                images.append(clean)

    # Strategy 4: Any scontent CDN image in src attributes
    if not images:
        scontent_urls = re.findall(r'src="(https://scontent[^"]+)"', html)
        for url in scontent_urls:
            clean = url.replace("&amp;", "&")
            if "/v/t51.2885-19/" not in clean and clean not in images:
                images.append(clean)

    # Strategy 5: Look for image URLs in any context (last resort)
    if not images:
        all_scontent = re.findall(
            r'(https?://scontent[a-z0-9-]*\.cdninstagram\.com/[^\s"\\]+)', html
        )
        for url in all_scontent:
            clean = _unescape_url(url)
            if clean and "/v/t51.2885-19/" not in clean and clean not in images:
                images.append(clean)

    return {"images": images, "videos": videos}


def _unescape_url(raw: str) -> str:
    """Clean up escaped URL from Instagram's embed page."""
    return (raw
        .replace("\\\\/", "/")
        .replace("\\/", "/")
        .replace("\\\\u0026", "&")
        .replace("\\u0026", "&")
        .replace("&amp;", "&")
        .replace("\\u0025", "%"))


def _extract_from_media_obj(media: dict, images: list, videos: list):
    """Extract URLs from a shortcode_media JSON object."""
    if not media:
        return

    if media.get("is_video") and media.get("video_url"):
        url = media["video_url"]
        if url not in videos:
            videos.append(url)
    elif media.get("display_url"):
        url = media["display_url"]
        if url not in images:
            images.append(url)

    edges = media.get("edge_sidecar_to_children", {}).get("edges", [])
    for edge in edges:
        node = edge.get("node", {})
        if node.get("is_video") and node.get("video_url"):
            url = node["video_url"]
            if url not in videos:
                videos.append(url)
        elif node.get("display_url"):
            url = node["display_url"]
            if url not in images:
                images.append(url)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/get-post-urls", methods=["POST"])
def get_post_urls():
    """Extract media URLs from an Instagram post via embed page scraping."""
    url = request.form.get("post_url", "").strip()
    if not url:
        return jsonify({"error": "Please provide an Instagram post URL"}), 400

    shortcode = extract_shortcode(url)
    if not shortcode:
        return jsonify({"error": "Invalid Instagram URL"}), 400

    try:
        media = scrape_embed_page(shortcode)
        if not media["images"] and not media["videos"]:
            return jsonify({"error": "No content found. The post may be private or unavailable."}), 404

        return jsonify({
            "shortcode": shortcode,
            "images": media["images"],
            "videos": media["videos"],
        })
    except req.exceptions.HTTPError as e:
        status = e.response.status_code if e.response else 0
        if status == 404:
            return jsonify({"error": "Post not found. Check the URL."}), 404
        return jsonify({"error": f"Instagram returned an error (HTTP {status})"}), 502
    except Exception as e:
        return jsonify({"error": f"Failed to fetch post: {str(e)}"}), 500


@app.route("/get-reel-url", methods=["POST"])
def get_reel_url():
    """Extract the direct video URL for a reel via embed page."""
    url = request.form.get("reel_url", "").strip()
    if not url:
        return jsonify({"error": "Please provide an Instagram reel URL"}), 400

    shortcode = extract_shortcode(url)
    if not shortcode:
        return jsonify({"error": "Invalid Instagram URL"}), 400

    try:
        media = scrape_embed_page(shortcode)
        if media["videos"]:
            return jsonify({"shortcode": shortcode, "url": media["videos"][0]})
        elif media["images"]:
            return jsonify({"shortcode": shortcode, "url": media["images"][0]})
        else:
            return jsonify({"error": "No content found. The reel may be private."}), 404
    except Exception as e:
        return jsonify({"error": f"Failed to fetch reel: {str(e)}"}), 500


@app.route("/proxy")
def proxy_media():
    """Proxy Instagram CDN media to bypass CORS restrictions."""
    media_url = request.args.get("url", "")
    if not media_url:
        return "Missing url param", 400

    allowed = ("instagram", "cdninstagram", "fbcdn", "scontent")
    if not any(domain in media_url for domain in allowed):
        return "URL not allowed", 403

    try:
        resp = req.get(media_url, timeout=30, stream=True, headers=HEADERS)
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


# Debug endpoint — remove after testing
@app.route("/debug")
def debug_embed():
    """Debug: show what Instagram returns for this shortcode on Vercel's IP."""
    shortcode = request.args.get("code", "")
    if not shortcode:
        return jsonify({"error": "Pass ?code=SHORTCODE"}), 400

    embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned/"
    resp = req.get(embed_url, headers=HEADERS, timeout=10)
    html = resp.text

    info = {
        "status_code": resp.status_code,
        "html_length": len(html),
        "has_gql_data": "gql_data" in html,
        "has_display_url": "display_url" in html,
        "has_video_url": "video_url" in html,
        "has_EmbeddedMediaImage": "EmbeddedMediaImage" in html,
        "has_login_required": "login" in html.lower()[:5000],
        "display_url_escaped_count": len(re.findall(r'\\"display_url\\"', html)),
        "display_url_normal_count": len(re.findall(r'"display_url"', html)),
        "scontent_count": html.count("scontent"),
        "first_2000_chars": html[:2000],
    }

    media = scrape_embed_page(shortcode)
    info["extracted_images"] = len(media["images"])
    info["extracted_videos"] = len(media["videos"])
    info["image_urls"] = media["images"][:3]

    return jsonify(info)


if __name__ == "__main__":
    import os
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("VERCEL") is None
    app.run(debug=debug, host="0.0.0.0", port=port)
