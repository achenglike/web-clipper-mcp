"""Image download utilities."""

import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse, urljoin

import httpx
from lxml import html as lxml_html


# Common lazy-loading data attributes (used as hints, not exhaustive)
LAZY_ATTRS = [
    "data-src",
    "data-original",
    "data-lazy-src",
    "data-echo",
    "data-url",
    "data-image",
    "data-original-src",
    "data-defer-src",
    "data-hi-res-src",
    "file",
]

# Common placeholder patterns
PLACEHOLDER_PATTERNS = [
    r"blank\.(gif|png|jpg|svg)",
    r"spacer\.(gif|png|jpg|svg)",
    r"loading\.(gif|png|jpg|svg)",
    r"placeholder\.(gif|png|jpg|svg)",
    r"none\.(gif|png|jpg|svg)",
    r"1x1\.(gif|png|jpg|svg)",
    r"pixel\.(gif|png|jpg|svg)",
    r"transparent\.(gif|png|jpg|svg)",
    r"attachimg\.(gif|png|jpg|svg)",
    r"data:image/gif;base64,R0lGOD",
    r"data:image/png;base64,iVBOR",
]

PLACEHOLDER_RE = re.compile("|".join(PLACEHOLDER_PATTERNS), re.IGNORECASE)

# Image-related keywords for scoring
IMAGE_KEYWORDS = re.compile(
    r"(attachment|upload|image|photo|img|picture|file|download|cdn|media)",
    re.IGNORECASE,
)

# Valid image extensions
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".bmp", ".ico"}


def generate_image_filename(url: str, index: int, alt: str = "") -> str:
    """Generate a safe filename for an image."""
    date_str = datetime.now().strftime("%Y-%m-%d")

    if alt:
        ext = Path(alt).suffix.lower()
        if ext:
            safe_name = re.sub(r'[<>:"/\\|?*]', "_", Path(alt).stem)
            return f"{date_str}-{safe_name}{ext}"

    parsed = urlparse(url)
    path = parsed.path
    ext = Path(path).suffix.lower() if path else ""

    if ext not in IMAGE_EXTENSIONS:
        if "jpeg" in url or "jpg" in url:
            ext = ".jpg"
        elif "png" in url:
            ext = ".png"
        elif "gif" in url:
            ext = ".gif"
        elif "webp" in url:
            ext = ".webp"
        else:
            ext = ".jpg"

    return f"{date_str}-img-{index:03d}{ext}"


def download_image(
    url: str, save_dir: Path, index: int, client: httpx.Client, alt: str = ""
) -> str | None:
    """Download an image and return the local filename, or None on failure."""
    import subprocess
    import shutil
    import tempfile

    try:
        # Use curl for better SSL compatibility
        if shutil.which("curl"):
            with tempfile.NamedTemporaryFile(delete=False) as tmp:
                tmp_path = tmp.name
            
            result = subprocess.run(
                [
                    "curl", "-sL", "--insecure",
                    "--tlsv1.2",
                    "--retry", "2",
                    "--retry-delay", "3",
                    "--retry-all-errors",
                    "--retry-max-time", "600",
                    "-C", "-",
                    "--connect-timeout", "15",
                    "--speed-limit", "5120",
                    "--speed-time", "60",
                    "--max-time", "300",
                    "-H", "User-Agent: Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    "-o", tmp_path,
                    url,
                ],
                capture_output=True,
                text=True,
                timeout=620,
            )
            
            if result.returncode != 0:
                return None
            
            # Check if file is HTML (error page)
            with open(tmp_path, "rb") as f:
                content = f.read()
                if content[:100].lower().find(b"<html") >= 0:
                    return None
            
            filename = generate_image_filename(url, index, alt)
            filepath = save_dir / filename
            filepath.write_bytes(content)
            
            # Cleanup temp file
            import os
            os.unlink(tmp_path)
            
            return filename
        else:
            # Fallback to requests if curl is not available
            import requests
            import urllib3
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            
            response = requests.get(
                url,
                timeout=30,
                verify=False,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
                },
            )
            response.raise_for_status()

            content_type = response.headers.get("content-type", "")
            if "text/html" in content_type:
                return None

            filename = generate_image_filename(url, index, alt)
            filepath = save_dir / filename
            filepath.write_bytes(response.content)
            return filename
    except Exception as e:
        import sys
        print(f"[download_image] Failed: {url[:80]} - {e}", file=sys.stderr)
        return None


def extract_images_from_html(html: str, base_url: str) -> list[dict]:
    """Extract image URLs from HTML using heuristic scoring.

    For each <img> tag:
    1. Collect all candidate URLs from all attributes
    2. Score each candidate using heuristic rules
    3. Select the best (highest scoring) URL
    """
    tree = lxml_html.fromstring(html)
    images = []
    seen_urls = set()

    # Process <img> tags
    for img in tree.xpath("//img"):
        best_url = _select_best_image_url(img, base_url)
        if best_url and best_url not in seen_urls:
            seen_urls.add(best_url)
            images.append({
                "src": best_url,
                "alt": img.get("alt", ""),
                "is_data": best_url.startswith("data:"),
            })

    # Process <source> tags (picture/video elements)
    for source in tree.xpath("//source[@srcset]"):
        srcset = source.get("srcset", "")
        for url in _parse_srcset(srcset, base_url):
            if url and url not in seen_urls and not _is_placeholder(url):
                seen_urls.add(url)
                images.append({"src": url, "alt": "", "is_data": False})

    # Process style attributes (background-image)
    for elem in tree.xpath('//*[@style]'):
        style = elem.get("style", "")
        for url in _extract_bg_images(style, base_url):
            if url and url not in seen_urls and not _is_placeholder(url):
                seen_urls.add(url)
                images.append({"src": url, "alt": "", "is_data": False})

    return images


def extract_images_with_pattern(html: str, base_url: str) -> dict:
    """Extract images and detect batch pattern for <img> attributes.

    Returns:
        {
            "images": list[dict],      # extracted images
            "pattern": {
                "detected_attr": str | None,  # best attribute if pattern found
                "confidence": "high" | "medium" | "low",
                "counts": dict[str, int],     # attribute -> count of best scores
                "total": int,                 # total <img> tags analyzed
                "applied": bool,              # whether pattern was auto-applied
            }
        }
    """
    tree = lxml_html.fromstring(html)

    # Analyze <img> tags to find pattern
    img_tags = tree.xpath("//img")
    attr_counts = {}

    for img in img_tags:
        best_attr = _detect_best_attr(img, base_url)
        if best_attr:
            attr_counts[best_attr] = attr_counts.get(best_attr, 0) + 1

    total = len(img_tags)
    valid_count = sum(attr_counts.values())  # Count of images with valid best attribute

    # Determine pattern
    detected_attr = None
    confidence = "low"
    applied = False

    if valid_count > 0 and attr_counts:
        detected_attr = max(attr_counts, key=attr_counts.get)
        ratio = attr_counts[detected_attr] / valid_count  # Use valid_count as denominator

        if ratio >= 0.7:
            confidence = "high"
            applied = True
        elif ratio >= 0.5:
            confidence = "medium"
            applied = True

    # Extract images
    if applied and detected_attr:
        images = extract_images_forced(html, base_url, detected_attr)
    else:
        images = extract_images_from_html(html, base_url)

    return {
        "images": images,
        "pattern": {
            "detected_attr": detected_attr,
            "confidence": confidence,
            "counts": attr_counts,
            "total": total,
            "applied": applied,
        },
    }


def extract_images_forced(html: str, base_url: str, force_attr: str) -> list[dict]:
    """Force extract images using a specific attribute from <img> tags.

    Args:
        html: HTML content
        base_url: Base URL for resolving relative URLs
        force_attr: Attribute name to use (e.g., "data-src", "src", "file")

    Returns:
        list of image dicts with src, alt, is_data
    """
    tree = lxml_html.fromstring(html)
    images = []
    seen_urls = set()

    # Process <img> tags with forced attribute
    for img in tree.xpath("//img"):
        value = img.get(force_attr, "")
        if not value:
            continue

        resolved = _resolve_url(value, base_url)
        if resolved and resolved not in seen_urls and not _is_placeholder(resolved):
            seen_urls.add(resolved)
            images.append({
                "src": resolved,
                "alt": img.get("alt", ""),
                "is_data": resolved.startswith("data:"),
            })

    # Process <source> tags (picture/video elements)
    for source in tree.xpath("//source[@srcset]"):
        srcset = source.get("srcset", "")
        for url in _parse_srcset(srcset, base_url):
            if url and url not in seen_urls and not _is_placeholder(url):
                seen_urls.add(url)
                images.append({"src": url, "alt": "", "is_data": False})

    # Process style attributes (background-image)
    for elem in tree.xpath('//*[@style]'):
        style = elem.get("style", "")
        for url in _extract_bg_images(style, base_url):
            if url and url not in seen_urls and not _is_placeholder(url):
                seen_urls.add(url)
                images.append({"src": url, "alt": "", "is_data": False})

    return images


def _detect_best_attr(img, base_url: str) -> str | None:
    """Detect which attribute has the best candidate URL for an <img> tag."""
    candidates_with_attr = _collect_candidate_urls_with_attr(img, base_url)
    if not candidates_with_attr:
        return None

    # Find the attribute with highest scoring URL
    best_attr = None
    best_score = -1000

    for item in candidates_with_attr:
        if item["score"] > best_score:
            best_score = item["score"]
            best_attr = item["attr"]

    # Skip placeholder images (score <= 0 or URL is placeholder)
    if best_score <= 0:
        return None
    
    # Skip if best URL is a placeholder
    if best_attr:
        for item in candidates_with_attr:
            if item["attr"] == best_attr and _is_placeholder(item["url"]):
                return None

    return best_attr


def _collect_candidate_urls_with_attr(img, base_url: str) -> list[dict]:
    """Collect all candidate image URLs with their attribute names and scores."""
    candidates = []

    # Check src attribute
    src = img.get("src", "")
    if src:
        resolved = _resolve_url(src, base_url)
        if resolved:
            candidates.append({
                "attr": "src",
                "url": resolved,
                "score": _score_image_url(resolved),
            })

    # Check lazy-loading data attributes
    for attr in LAZY_ATTRS:
        value = img.get(attr, "")
        if value:
            resolved = _resolve_url(value, base_url)
            if resolved:
                candidates.append({
                    "attr": attr,
                    "url": resolved,
                    "score": _score_image_url(resolved),
                })

    # Check srcset
    srcset = img.get("srcset", "")
    if srcset:
        for url in _parse_srcset(srcset, base_url):
            candidates.append({
                "attr": "srcset",
                "url": url,
                "score": _score_image_url(url),
            })

    # Check style attribute for background-image
    style = img.get("style", "")
    if style:
        for url in _extract_bg_images(style, base_url):
            candidates.append({
                "attr": "style",
                "url": url,
                "score": _score_image_url(url),
            })

    return candidates


def _select_best_image_url(img, base_url: str) -> str | None:
    """Select the best image URL from an <img> tag using heuristic scoring."""
    candidates = _collect_candidate_urls(img, base_url)
    if not candidates:
        return None

    # Score each candidate
    scored = []
    for url in candidates:
        score = _score_image_url(url)
        scored.append((score, url))

    # Sort by score (highest first)
    scored.sort(reverse=True)

    # Return best if score is positive
    best_score, best_url = scored[0]
    if best_score > 0:
        return best_url

    return None


def _collect_candidate_urls(img, base_url: str) -> list[str]:
    """Collect all candidate image URLs from an <img> element."""
    candidates = []

    # Check src attribute
    src = img.get("src", "")
    if src:
        resolved = _resolve_url(src, base_url)
        if resolved:
            candidates.append(resolved)

    # Check lazy-loading data attributes
    for attr in LAZY_ATTRS:
        value = img.get(attr, "")
        if value:
            resolved = _resolve_url(value, base_url)
            if resolved:
                candidates.append(resolved)

    # Check srcset
    srcset = img.get("srcset", "")
    if srcset:
        for url in _parse_srcset(srcset, base_url):
            candidates.append(url)

    # Check style attribute for background-image
    style = img.get("style", "")
    if style:
        for url in _extract_bg_images(style, base_url):
            candidates.append(url)

    return candidates


def _score_image_url(url: str) -> int:
    """Score a URL based on heuristic rules. Higher = more likely to be real image."""
    if not url:
        return -1000

    score = 0

    # Placeholder detection (very negative)
    if _is_placeholder(url):
        return -100

    parsed = urlparse(url)
    path = parsed.path.lower()

    # Image extension (strong positive)
    ext = Path(path).suffix
    if ext in IMAGE_EXTENSIONS:
        score += 10

    # Path contains image-related keywords
    if IMAGE_KEYWORDS.search(path):
        score += 5

    # Absolute URL (mild positive)
    if url.startswith("http"):
        score += 3

    # Path length (longer = more likely real file)
    if len(path) > 30:
        score += 3
    elif len(path) > 20:
        score += 2
    elif len(path) > 10:
        score += 1
    elif len(path) < 5:
        score -= 3

    # Query string often indicates dynamic/CMS images
    if parsed.query:
        # attachment.php with aid parameter (forum attachment)
        if "aid=" in parsed.query or "attachment" in path:
            score += 8
        # Other query params
        score += 1

    # Penalize common non-image patterns
    if re.search(r"\.(js|css|html|htm)(\?|$)", path):
        score -= 50

    # Bonus for CDN domains
    if re.search(r"(cdn|img|image|static|media)\.", parsed.hostname or ""):
        score += 2

    return score


def _parse_srcset(srcset: str, base_url: str) -> list[str]:
    """Parse srcset attribute and return URLs."""
    urls = []
    for part in srcset.split(","):
        part = part.strip()
        if part:
            url = part.split()[0] if part.split() else ""
            if url:
                resolved = _resolve_url(url, base_url)
                if resolved:
                    urls.append(resolved)
    return urls


def _extract_bg_images(style: str, base_url: str) -> list[str]:
    """Extract background-image URLs from style attribute."""
    urls = []
    pattern = r'background(?:-image)?\s*:\s*url\(["\']?([^"\')\s]+)["\']?\)'
    for match in re.finditer(pattern, style, re.IGNORECASE):
        url = match.group(1)
        resolved = _resolve_url(url, base_url)
        if resolved:
            urls.append(resolved)
    return urls


def _is_placeholder(url: str) -> bool:
    """Check if a URL is likely a placeholder image."""
    if not url:
        return True

    if url.startswith("data:"):
        if len(url) < 200:
            return True
        if PLACEHOLDER_RE.search(url[:100]):
            return True
        return False

    parsed = urlparse(url)
    path = parsed.path.lower()

    if len(path) < 5:
        return True

    if PLACEHOLDER_RE.search(path):
        return True

    if parsed.query and (
        "placeholder" in parsed.query.lower() or "loading" in parsed.query.lower()
    ):
        return True

    return False


def _resolve_url(url: str, base_url: str) -> str:
    """Resolve a relative URL to absolute."""
    if not url:
        return ""

    if url.startswith("data:"):
        return url

    if url.startswith("//"):
        return "https:" + url
    elif url.startswith("/"):
        return urljoin(base_url, url)
    elif not url.startswith(("http://", "https://")):
        return urljoin(base_url, url)

    return url
