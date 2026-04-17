import io
import json
import re

import requests as req
from flask import Flask, render_template, request, jsonify, Response
from PIL import Image

app = Flask(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.instagram.com/",
}


def extract_shortcode(url: str) -> str | None:
    """Extract the shortcode from an Instagram post/reel URL."""
    for pattern in [
        r"instagram\.com/p/([A-Za-z0-9_-]+)",
        r"instagram\.com/reel/([A-Za-z0-9_-]+)",
        r"instagram\.com/reels?/([A-Za-z0-9_-]+)",
    ]:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return None


def _unescape_url(raw: str) -> str:
    """Clean up escaped URL from Instagram's embed page."""
    return (raw
        .replace("\\\\/", "/")
        .replace("\\/", "/")
        .replace("\\\\u0026", "&")
        .replace("\\u0026", "&")
        .replace("&amp;", "&")
        .replace("\\u0025", "%"))


def scrape_embed_page(shortcode: str) -> dict:
    """Scrape media URLs from Instagram's public embed page."""
    embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned/"
    resp = req.get(embed_url, headers=HEADERS, timeout=10)
    resp.raise_for_status()
    html = resp.text

    images, videos = [], []
    seen, seen_v = set(), set()

    # Double-escaped JSON: \"display_url\":\"https:\/\/...\"
    for raw in re.findall(r'\\"display_url\\":\\"(.*?)\\"', html):
        clean = _unescape_url(raw)
        if clean and clean not in seen:
            seen.add(clean)
            images.append(clean)

    for raw in re.findall(r'\\"video_url\\":\\"(.*?)\\"', html):
        clean = _unescape_url(raw)
        if clean and clean not in seen_v:
            seen_v.add(clean)
            videos.append(clean)

    # Single-escaped fallback
    if not images:
        for raw in re.findall(r'"display_url"\s*:\s*"(https?://[^"]+)"', html):
            clean = _unescape_url(raw)
            if clean and clean not in seen:
                seen.add(clean)
                images.append(clean)

    # EmbeddedMediaImage fallback
    if not images:
        for url in re.findall(r'class="EmbeddedMediaImage"[^>]*src="(https?://[^"]+)"', html):
            clean = url.replace("&amp;", "&")
            if clean not in images:
                images.append(clean)

    # scontent src fallback
    if not images:
        for url in re.findall(r'src="(https://scontent[^"]+)"', html):
            clean = url.replace("&amp;", "&")
            if "/v/t51.2885-19/" not in clean and clean not in images:
                images.append(clean)

    return {"images": images, "videos": videos}


def download_image(url: str) -> Image.Image | None:
    """Download an image and return as PIL Image (converted to RGB)."""
    try:
        resp = req.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        img = Image.open(io.BytesIO(resp.content))
        return img.convert("RGB")
    except Exception:
        return None


def build_pdf_bytes(image_urls: list[str]) -> bytes:
    """Download images and build a PDF. Returns PDF bytes."""
    pil_images = []
    for url in image_urls:
        img = download_image(url)
        if img:
            pil_images.append(img)

    if not pil_images:
        return b""

    pdf_buffer = io.BytesIO()
    first = pil_images[0]
    rest = pil_images[1:] if len(pil_images) > 1 else []
    first.save(pdf_buffer, "PDF", save_all=True, append_images=rest, resolution=100)
    return pdf_buffer.getvalue()


def stream_pdf(image_urls: list[str], shortcode: str):
    """Generator that streams PDF bytes as they're built."""
    pdf_bytes = build_pdf_bytes(image_urls)
    if not pdf_bytes:
        return
    # Stream in chunks
    chunk_size = 8192
    for i in range(0, len(pdf_bytes), chunk_size):
        yield pdf_bytes[i:i + chunk_size]


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/create-pdf", methods=["POST"])
def create_pdf():
    """Scrape post, download images, build PDF, stream it back."""
    url = request.form.get("post_url", "").strip()
    if not url:
        return jsonify({"error": "Please provide an Instagram post URL"}), 400

    shortcode = extract_shortcode(url)
    if not shortcode:
        return jsonify({"error": "Invalid Instagram URL"}), 400

    try:
        media = scrape_embed_page(shortcode)

        if not media["images"] and not media["videos"]:
            return jsonify({"error": "No content found. The post may be private."}), 404

        if not media["images"]:
            return jsonify({"error": "This post only contains videos. Use the Reel Downloader."}), 400

        return Response(
            stream_pdf(media["images"], shortcode),
            mimetype="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="instagram_{shortcode}.pdf"',
                "Cache-Control": "no-cache",
                "X-Video-Count": str(len(media["videos"])),
            },
        )
    except req.exceptions.HTTPError as e:
        status = e.response.status_code if e.response else 0
        if status == 404:
            return jsonify({"error": "Post not found. Check the URL."}), 404
        return jsonify({"error": f"Instagram error (HTTP {status})"}), 502
    except Exception as e:
        return jsonify({"error": f"Failed: {str(e)}"}), 500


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
    """Proxy media to bypass CORS."""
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


@app.route("/debug")
def debug_embed():
    shortcode = request.args.get("code", "")
    if not shortcode:
        return jsonify({"error": "Pass ?code=SHORTCODE"}), 400
    embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned/"
    resp = req.get(embed_url, headers=HEADERS, timeout=10)
    html = resp.text
    media = scrape_embed_page(shortcode)
    
    # Search for any scontent URLs anywhere in the page
    import re as r
    scontent_all = r.findall(r'scontent[^"\\,\s]{10,80}', html)
    
    return jsonify({
        "status": resp.status_code,
        "html_len": len(html),
        "has_display_url": "display_url" in html,
        "has_gql_data": "gql_data" in html,
        "has_login": "login" in html.lower()[:3000],
        "has_EmbeddedMedia": "EmbeddedMedia" in html,
        "has_img_src": 'img' in html[:50000],
        "scontent_count": html.count("scontent"),
        "scontent_samples": scontent_all[:5],
        "images": len(media["images"]),
        "videos": len(media["videos"]),
        "first_5000": html[:5000],
    })


if __name__ == "__main__":
    import os
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("VERCEL") is None
    app.run(debug=debug, host="0.0.0.0", port=port)
