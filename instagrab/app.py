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
}


def extract_shortcode(url: str) -> str | None:
    for pattern in [
        r"instagram\.com/p/([A-Za-z0-9_-]+)",
        r"instagram\.com/reel/([A-Za-z0-9_-]+)",
        r"instagram\.com/reels?/([A-Za-z0-9_-]+)",
    ]:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return None


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/build-pdf", methods=["POST"])
def build_pdf():
    """Receive image URLs (extracted by browser), download them, build PDF, stream back."""
    data = request.get_json(silent=True)
    if not data or not data.get("images"):
        return jsonify({"error": "No images provided"}), 400

    image_urls = data["images"]
    shortcode = data.get("shortcode", "post")

    try:
        pil_images = []
        for url in image_urls:
            try:
                resp = req.get(url, headers=HEADERS, timeout=15)
                resp.raise_for_status()
                img = Image.open(io.BytesIO(resp.content)).convert("RGB")
                pil_images.append(img)
            except Exception:
                continue

        if not pil_images:
            return jsonify({"error": "Could not download any images"}), 500

        pdf_buffer = io.BytesIO()
        first = pil_images[0]
        rest = pil_images[1:] if len(pil_images) > 1 else []
        first.save(pdf_buffer, "PDF", save_all=True, append_images=rest, resolution=100)
        pdf_bytes = pdf_buffer.getvalue()

        def generate():
            chunk_size = 8192
            for i in range(0, len(pdf_bytes), chunk_size):
                yield pdf_bytes[i:i + chunk_size]

        return Response(
            generate(),
            mimetype="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="instagram_{shortcode}.pdf"',
                "Content-Length": str(len(pdf_bytes)),
            },
        )
    except Exception as e:
        return jsonify({"error": f"PDF generation failed: {str(e)}"}), 500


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


@app.route("/fetch-embed")
def fetch_embed():
    """Proxy the Instagram embed page so the browser can parse it."""
    shortcode = request.args.get("code", "")
    if not shortcode:
        return "Missing code param", 400

    # Try both /p/ and /reel/ paths
    for path in ["p", "reel"]:
        try:
            embed_url = f"https://www.instagram.com/{path}/{shortcode}/embed/captioned/"
            resp = req.get(embed_url, headers=HEADERS, timeout=10)
            html = resp.text
            if "display_url" in html or "video_url" in html or "scontent" in html:
                return Response(
                    resp.content,
                    content_type="text/html; charset=utf-8",
                    headers={"Access-Control-Allow-Origin": "*"},
                )
        except Exception:
            continue

    return "Failed to fetch embed", 502


if __name__ == "__main__":
    import os
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("VERCEL") is None
    app.run(debug=debug, host="0.0.0.0", port=port)
