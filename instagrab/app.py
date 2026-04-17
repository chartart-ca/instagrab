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

    The embed page at instagram.com/p/{shortcode}/embed/ is publicly
    accessible (no login) and contains media URLs in its HTML/JS.
    Returns dict with 'images' and 'videos' lists.
    """
    embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned/"
    resp = req.get(embed_url, headers=HEADERS, timeout=10)
    resp.raise_for_status()
    html = resp.text

    images = []
    videos = []

    # Method 1: Extract from window.__additionalDataLoaded or embedded JSON
    # Look for the media data in script tags
    json_patterns = [
        r'"display_url"\s*:\s*"(https?://[^"]+)"',
        r'"display_resources"\s*:\s*\[(.*?)\]',
        r'"video_url"\s*:\s*"(https?://[^"]+)"',
    ]

    # Extract display_url (images)
    display_urls = re.findall(r'"display_url"\s*:\s*"(https?://[^"]+)"', html)
    for url in display_urls:
        clean = url.replace("\\u0026", "&").replace("\\/", "/")
        if clean not in images:
            images.append(clean)

    # Extract video_url
    video_urls = re.findall(r'"video_url"\s*:\s*"(https?://[^"]+)"', html)
    for url in video_urls:
        clean = url.replace("\\u0026", "&").replace("\\/", "/")
        if clean not in videos:
            videos.append(clean)

    # Method 2: Extract from img tags with class EmbeddedMediaImage
    img_tags = re.findall(
        r'class="EmbeddedMediaImage"[^>]*src="(https?://[^"]+)"', html
    )
    for url in img_tags:
        clean = url.replace("&amp;", "&")
        if clean not in images:
            images.append(clean)

    # Method 3: Extract from og:image meta or other img sources
    og_images = re.findall(r'property="og:image"\s+content="(https?://[^"]+)"', html)
    for url in og_images:
        clean = url.replace("&amp;", "&")
        if clean not in images:
            images.append(clean)

    # Method 4: Look for high-res images in srcset or data attributes
    srcset_urls = re.findall(r'srcset="(https?://[^"\s]+)', html)
    for url in srcset_urls:
        clean = url.replace("&amp;", "&")
        if clean not in images:
            images.append(clean)

    # Method 5: Extract from embedded JSON blob (carousel data)
    json_match = re.search(r'window\.__additionalDataLoaded\s*\(\s*[\'"][^\'"]*[\'"]\s*,\s*({.+?})\s*\)\s*;', html)
    if json_match:
        try:
            data = json.loads(json_match.group(1))
            media = (
                data.get("shortcode_media")
                or data.get("graphql", {}).get("shortcode_media")
                or {}
            )
            _extract_from_media_obj(media, images, videos)
        except (json.JSONDecodeError, KeyError):
            pass

    # Method 6: Try the gql_data embedded in the page
    gql_match = re.search(r'"gql_data"\s*:\s*({.+?})\s*,\s*"[a-z]', html)
    if gql_match:
        try:
            data = json.loads(gql_match.group(1))
            media = data.get("shortcode_media", {})
            _extract_from_media_obj(media, images, videos)
        except (json.JSONDecodeError, KeyError):
            pass

    return {"images": images, "videos": videos}


def _extract_from_media_obj(media: dict, images: list, videos: list):
    """Extract URLs from a shortcode_media JSON object."""
    if not media:
        return

    # Single post
    if media.get("is_video") and media.get("video_url"):
        url = media["video_url"]
        if url not in videos:
            videos.append(url)
    elif media.get("display_url"):
        url = media["display_url"]
        if url not in images:
            images.append(url)

    # Carousel / sidecar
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
            # Reel might only expose thumbnail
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


if __name__ == "__main__":
    import os
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("VERCEL") is None
    app.run(debug=debug, host="0.0.0.0", port=port)
