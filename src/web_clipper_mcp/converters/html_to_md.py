"""HTML to Markdown conversion with image handling."""

import base64
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse

import httpx
import html2text
from lxml import html as lxml_html

from ..utils.image import (
    download_image,
    extract_images_from_html,
    extract_images_forced,
    extract_images_with_pattern,
)


def convert_html_to_markdown(
    html: str,
    base_url: str,
    save_dir: Path | None = None,
    download_images: bool = True,
    title: str = "",
    max_images: int | None = None,
    force_image_attr: str | None = None,
) -> dict:
    """Convert HTML to Markdown, downloading images if specified.

    Args:
        html: HTML content to convert
        base_url: Base URL for resolving relative image URLs
        save_dir: Directory to save downloaded images (creates images/ subdirectory)
        download_images: Whether to download images locally
        title: Page title for metadata
        max_images: Maximum number of images to download (None = all)
        force_image_attr: Force using specific attribute for images (e.g., "data-src")

    Returns:
        dict with keys: markdown, images, pattern
    """
    # Create images directory EARLY (before any processing that might fail)
    # This ensures the directory exists even if extraction or conversion fails
    images_dir = None
    if save_dir and download_images:
        images_dir = save_dir / "images"
        images_dir.mkdir(parents=True, exist_ok=True)

    if not html:
        return {"markdown": "", "images": [], "pattern": None}

    # Extract images before conversion
    if force_image_attr:
        images = extract_images_forced(html, base_url, force_image_attr)
        pattern_info = {
            "detected_attr": force_image_attr,
            "confidence": "high",
            "counts": {force_image_attr: len(images)},
            "total": len(images),
            "applied": True,
        }
    else:
        result = extract_images_with_pattern(html, base_url)
        images = result["images"]
        pattern_info = result["pattern"]

    # Create images directory if needed (already created above, but keep for safety)
    if save_dir and download_images and not images_dir:
        images_dir = save_dir / "images"
        images_dir.mkdir(parents=True, exist_ok=True)

    # Download images and build replacement map
    image_map = {}
    if download_images and images_dir:
        images_to_download = images[:max_images] if max_images else images

        # Separate data URIs (processed inline) from remote URLs (concurrent)
        remote_items = []
        for i, img in enumerate(images_to_download, 1):
            src = img["src"]
            if src.startswith("data:"):
                local_name = _save_data_uri(src, images_dir, i)
                if local_name:
                    image_map[src] = f"images/{local_name}"
            else:
                remote_items.append((i, img))

        # Concurrent download of remote images
        if remote_items:
            print(f"[clip] Downloading {len(remote_items)} images concurrently...", file=__import__('sys').stderr)
            with ThreadPoolExecutor(max_workers=3) as executor:
                futures = {}
                for idx, img in remote_items:
                    src = img["src"]
                    alt = img.get("alt", "")
                    future = executor.submit(download_image, src, images_dir, idx, None, alt)
                    futures[future] = src

                for future in as_completed(futures):
                    src = futures[future]
                    try:
                        local_name = future.result()
                        if local_name:
                            image_map[src] = f"images/{local_name}"
                        else:
                            print(f"[clip] Download failed: {src[:80]}", file=__import__('sys').stderr)
                    except Exception as e:
                        print(f"[clip] Download failed: {src[:80]} - {e}", file=__import__('sys').stderr)

    # Escape bare * in text nodes (decorative asterisks in forum posts)
    # This prevents html2text/Markdown from misinterpreting them as emphasis
    html = _escape_text_asterisks(html)

    # Build fallback URLs: all extracted image URLs that weren't downloaded
    # These will replace the placeholder src (e.g., images/common/none.gif)
    # so the Markdown at least shows the real image URL
    downloaded_urls = set(image_map.keys())
    fallback_urls = set()
    for img in images:
        url = img["src"]
        if url and not url.startswith("data:") and url not in downloaded_urls:
            fallback_urls.add(url)

    # Replace image sources in HTML
    # - Downloaded images: replace src with local path
    # - Not downloaded (max_images limit or failed): replace src with original URL
    url_to_local = dict(image_map)

    def replace_img_tag(match):
        """Replace src in img tag: local path if downloaded, original URL otherwise."""
        tag = match.group(0)

        # Check if any downloaded URL matches
        for original_src, local_path in url_to_local.items():
            if original_src in tag:
                tag = re.sub(r'src="[^"]*"', f'src="{local_path}"', tag)
                tag = re.sub(r"src='[^']*'", f"src='{local_path}'", tag)
                return tag

        # Check if any fallback URL is present in file/data-* attribute
        for fallback_url in fallback_urls:
            if fallback_url in tag:
                tag = re.sub(r'src="[^"]*"', f'src="{fallback_url}"', tag)
                tag = re.sub(r"src='[^']*'", f"src='{fallback_url}'", tag)
                return tag

        return tag

    modified_html = re.sub(r'<img[^>]+>', replace_img_tag, html)

    # Convert to Markdown using html2text
    h = html2text.HTML2Text()
    h.body_width = 0  # Don't wrap lines
    h.ignore_images = False
    h.images_to_alt = False
    h.ignore_links = False
    h.ignore_emphasis = False
    markdown_content = h.handle(modified_html)

    # Clean up excessive blank lines
    markdown_content = re.sub(r"\n{3,}", "\n\n", markdown_content)

    # Add title as H1 if provided and not already present
    if title and not markdown_content.strip().startswith("#"):
        markdown_content = f"# {title}\n\n{markdown_content}"

    return {
        "markdown": markdown_content.strip(),
        "images": images,
        "pattern": pattern_info,
    }


def _save_data_uri(data_uri: str, save_dir: Path, index: int) -> str | None:
    """Save a data: URI to a file."""
    try:
        # Parse data URI
        match = re.match(r"data:([^;]+);base64,(.*)", data_uri, re.DOTALL)
        if not match:
            return None

        mime_type = match.group(1)
        data = match.group(2)

        # Determine extension
        ext_map = {
            "image/jpeg": ".jpg",
            "image/png": ".png",
            "image/gif": ".gif",
            "image/webp": ".webp",
            "image/svg+xml": ".svg",
        }
        ext = ext_map.get(mime_type, ".jpg")

        from datetime import datetime

        date_str = datetime.now().strftime("%Y-%m-%d")
        filename = f"{date_str}-img-{index:03d}{ext}"

        # Save file
        filepath = save_dir / filename
        filepath.write_bytes(base64.b64decode(data))

        return filename
    except Exception:
        return None


def _escape_text_asterisks(html: str) -> str:
    """Replace bare * sequences in HTML text nodes with a look-alike Unicode char.

    Forum posts often use * as decorative markers (e.g., ******标题******).
    Markdown renderers would misinterpret these as emphasis, corrupting the output.
    We replace runs of 2+ asterisks in text nodes with U+2217 (∗) or similar,
    which renders identically but is not a Markdown special character.

    Only affects text nodes (between > and <), not tag attributes.
    """
    ASTERISK_LOOKALIKE = '\u2217'  # ∗ ASTERISK OPERATOR (looks like *)

    def replace_text_node(match):
        text = match.group(1)
        # Replace runs of 2+ asterisks with look-alike characters
        text = re.sub(r'\*{2,}', lambda m: ASTERISK_LOOKALIKE * len(m.group()), text)
        return '>' + text + '<'

    return re.sub(r'>([^<]*)<', replace_text_node, html)


def _escape_bare_asterisks(html: str) -> str:
    """Deprecated: use _escape_text_asterisks instead."""
    return _escape_text_asterisks(html)
