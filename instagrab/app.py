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


@app.route("/get-dp")
def get_dp():
    """Get HD profile picture URL for an Instagram username."""
    username = request.args.get("username", "").strip().lstrip("@")
    if not username:
        return jsonify({"error": "Missing username"}), 400

    # Method 1: Use SnapInsta's profile endpoint
    try:
        page_resp = req.get("https://snapinst.app/", timeout=8)
        token_match = re.search(r'name="token" value="(.*?)"', page_resp.text)
        if token_match:
            token = token_match.group(1)
            post_resp = req.post(
                "https://snapinst.app/action2.php",
                data={"url": f"https://www.instagram.com/{username}/", "token": token},
                headers={"Referer": "https://snapinst.app/"},
                timeout=10,
            )
            # Look for profile pic URL in response
            js_code = post_resp.text
            # Try to find HD profile pic URL
            hd_match = re.search(r'(https?://[^"\\]+(?:150x150|320x320|640x640)[^"\\]*)', js_code)
            if hd_match:
                hd_url = hd_match.group(1).replace("\\/", "/").replace("\\u0026", "&")
                # Convert to full size by removing size constraint
                hd_url = re.sub(r'/s\d+x\d+/', '/s1080x1080/', hd_url)
                return jsonify({"hd_url": hd_url, "username": username})
    except Exception:
        pass

    # Method 2: Scrape from the user's page embed or profile page
    try:
        profile_url = f"https://www.instagram.com/{username}/"
        resp = req.get(profile_url, headers=HEADERS, timeout=10)
        html = resp.text

        # Look for profile_pic_url_hd in the page
        hd_patterns = [
            r'"profile_pic_url_hd"\s*:\s*"(https?://[^"]+)"',
            r'\\"profile_pic_url_hd\\":\\"(.*?)\\"',
            r'"profile_pic_url"\s*:\s*"(https?://[^"]+)"',
            r'\\"profile_pic_url\\":\\"(.*?)\\"',
        ]
        for pattern in hd_patterns:
            match = re.search(pattern, html)
            if match:
                url = match.group(1).replace("\\/", "/").replace("\\u0026", "&").replace("\\\\/", "/")
                return jsonify({"hd_url": url, "username": username})

        # Look for og:image (usually has the profile pic)
        og_match = re.search(r'property="og:image"\s+content="(https?://[^"]+)"', html)
        if og_match:
            return jsonify({"hd_url": og_match.group(1), "username": username})

        # Look for any scontent profile pic URL
        pic_match = re.search(r'(https://scontent[^"\\]+/v/t51\.2885-19/[^"\\]+)', html)
        if pic_match:
            url = pic_match.group(1).replace("\\u0026", "&")
            # Try to get HD version
            url = re.sub(r'/s\d+x\d+/', '/s1080x1080/', url)
            return jsonify({"hd_url": url, "username": username})
    except Exception:
        pass

    # Method 3: Try the embed page for the user
    try:
        embed_url = f"https://www.instagram.com/{username}/embed/"
        resp = req.get(embed_url, headers=HEADERS, timeout=10)
        html = resp.text
        pic_match = re.search(r'(https://scontent[^"\\]+/v/t51\.2885-19/[^"\\]+)', html)
        if pic_match:
            url = pic_match.group(1).replace("\\u0026", "&").replace("\\\\/", "/").replace("\\/", "/")
            url = re.sub(r'/s\d+x\d+/', '/s1080x1080/', url)
            return jsonify({"hd_url": url, "username": username})
    except Exception:
        pass

    return jsonify({"error": "Could not find profile picture"}), 404


@app.route("/snapinsta", methods=["POST"])
def snapinsta_proxy():
    """Use SnapInsta's backend to extract Instagram media URLs."""
    data = request.get_json(silent=True)
    if not data or not data.get("url"):
        return jsonify({"error": "Missing url"}), 400

    insta_url = data["url"]

    try:
        # Step 1: Get CSRF token
        page_resp = req.get("https://snapinst.app/", timeout=8)
        token_match = re.search(r'name="token" value="(.*?)"', page_resp.text)
        if not token_match:
            return jsonify({"error": "Could not get token"}), 502
        token = token_match.group(1)

        # Step 2: POST URL + token
        post_resp = req.post(
            "https://snapinst.app/action2.php",
            data={"url": insta_url, "token": token},
            headers={"Referer": "https://snapinst.app/"},
            timeout=10,
        )
        js_code = post_resp.text

        # Step 3: Extract variables and deobfuscate
        var_match = re.search(r'\("(\w+)",\d+,"(\w+)",(\d+),(\d+),\d+\)', js_code)
        if not var_match:
            return jsonify({"error": "Could not parse response"}), 502

        h, n, t, e = var_match.group(1), var_match.group(2), int(var_match.group(3)), int(var_match.group(4))
        html_source = _snapinsta_deobfuscate(h, n, t, e)

        # Step 4: Parse download links
        images, videos = _parse_snapinsta_html(html_source)

        return jsonify({"images": images, "videos": videos})
    except Exception as ex:
        return jsonify({"error": f"SnapInsta failed: {str(ex)}"}), 502


def _snapinsta_convert_base(d, e, f):
    g = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ+/"
    h = g[:e]
    i = g[:f]
    j = 0
    for idx, c in enumerate(reversed(d)):
        pos = h.find(c)
        if pos != -1:
            j += pos * (e ** idx)
    k = ""
    temp = j
    while temp:
        k = i[temp % f] + k
        temp //= f
    return k or "0"


def _snapinsta_deobfuscate(h, n, t, e):
    r = ""
    i = 0
    while i < len(h):
        s = ""
        while i < len(h) and h[i] != n[e]:
            s += h[i]
            i += 1
        s = "".join(str(n.index(c)) for c in s if c in n)
        r += chr(int(_snapinsta_convert_base(s, e, 10)) - t)
        i += 1
    return r


def _parse_snapinsta_html(html_source):
    images, videos = [], []

    # Find all href/src with token params
    token_urls = re.findall(r'(?:href|src)="([^"]*token=[^"]*)"', html_source)
    for url in token_urls:
        try:
            token_part = url.split("token=")[1].split("&")[0]
            parts = token_part.split(".")
            for part in parts:
                try:
                    import base64
                    decoded = base64.b64decode(part).decode("utf-8")
                    data = json.loads(decoded)
                    if data.get("url"):
                        filename = data.get("filename", "")
                        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
                        if ext in ("mp4", "webm"):
                            videos.append(data["url"])
                        else:
                            images.append(data["url"])
                except Exception:
                    break
        except Exception:
            continue

    return images, videos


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
