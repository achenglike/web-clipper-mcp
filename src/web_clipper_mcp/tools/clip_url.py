"""Clip URL tool - extract content from URL and convert to Markdown."""

import re
from pathlib import Path

import httpx
from lxml import html as lxml_html

from ..extractors.readability import extract_with_readability
from ..converters.html_to_md import convert_html_to_markdown


def clip_url(
    url: str,
    selector: str | None = None,
    save_to: str | None = None,
    download_images: bool = True,
    max_images: int | None = None,
    force_image_attr: str | None = None,
) -> str:
    """Extract content from a URL and convert to Markdown.

    Args:
        url: The URL to clip
        selector: Optional CSS selector to extract specific content
        save_to: Optional file path to save the Markdown
        download_images: Whether to download images locally
        max_images: Maximum number of images to download (None = all)
        force_image_attr: Force using specific attribute for images (e.g., "data-src")

    Returns:
        Markdown content with preview and metadata
    """
    try:
        # Determine save directory FIRST (before any network operations)
        # This ensures the directory exists even if fetching fails
        from datetime import datetime
        date_str = datetime.now().strftime("%Y-%m-%d")
        timestamp = int(datetime.now().timestamp())
        # Title not yet known, use placeholder; will rename later if needed
        folder_name = f"{date_str}-{timestamp}"
        if not save_to:
            save_to = str(Path.home() / "Downloads" / "web-clipper" / folder_name / "content.md")
        save_dir = Path(save_to).parent
        save_dir.mkdir(parents=True, exist_ok=True)

        # Fetch HTML using curl for better SSL compatibility
        import subprocess
        import shutil
        
        if shutil.which("curl"):
            result = subprocess.run(
                [
                    "curl", "-sL", "--insecure",
                    "--tlsv1.2",
                    "--retry", "3",
                    "--retry-delay", "2",
                    "--retry-all-errors",
                    "-H", "User-Agent: Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    "--connect-timeout", "10",
                    "--max-time", "30",
                    url,
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if result.returncode != 0:
                return f"错误: 无法获取页面 - {result.stderr}"
            html = result.stdout
        else:
            # Fallback to httpx if curl is not available
            with httpx.Client(
                headers={
                    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                },
                follow_redirects=True,
                timeout=30,
                verify=False,
            ) as client:
                response = client.get(url)
                response.raise_for_status()
                html = response.text

        # Parse HTML
        tree = lxml_html.fromstring(html)

        # Get title
        title = _extract_title(tree, html, url)

        # Extract content
        if selector:
            content_html = _extract_by_selector(tree, selector)
            if not content_html:
                return f"错误: 未找到匹配选择器 '{selector}' 的内容"
            extraction = {
                "title": title,
                "content": content_html,
                "text_content": lxml_html.fromstring(content_html).text_content(),
                "length": len(lxml_html.fromstring(content_html).text_content()),
            }
        else:
            # Use readability for content extraction (preserves images)
            extraction = extract_with_readability(html, url)

        # Update save path with real title (if default path was used)
        if save_to.endswith("content.md"):
            safe_title = re.sub(r'[<>:"/\\|?*]', "_", title)[:50]
            new_save_to = str(save_dir / f"{safe_title}.md")
            # Remove placeholder file if it exists
            placeholder = Path(save_to)
            if placeholder.exists():
                placeholder.unlink()
            save_to = new_save_to

        save_dir = Path(save_to).parent
        save_dir.mkdir(parents=True, exist_ok=True)

        # Convert to Markdown
        result = convert_html_to_markdown(
            html=extraction["content"],
            base_url=url,
            save_dir=save_dir,
            download_images=download_images,
            title=extraction["title"],
            max_images=max_images,
            force_image_attr=force_image_attr,
        )

        markdown_content = result["markdown"]
        pattern = result["pattern"]

        # Save — ensure directory exists (defensive, in case it was removed during download)
        save_dir.mkdir(parents=True, exist_ok=True)
        save_path = Path(save_to)
        save_path.write_text(markdown_content, encoding="utf-8")

        # Build result
        result_parts = []
        result_parts.append(f"标题: {extraction['title']}")
        result_parts.append(f"字数: {extraction['length']}")
        result_parts.append("")

        # Preview (first 500 chars)
        preview = markdown_content[:500]
        if len(markdown_content) > 500:
            preview += "..."
        result_parts.append("---")
        result_parts.append(preview)
        result_parts.append("---")

        result_parts.append("")
        result_parts.append(f"已保存到: {save_to}")

        # Image info
        image_count = len(result["images"])
        if image_count > 0:
            if pattern:
                detected = pattern["detected_attr"]
                confidence = pattern["confidence"]
                counts_str = ", ".join(f"{k}={v}" for k, v in pattern["counts"].items())

                if pattern["applied"]:
                    result_parts.append(f"图片已使用 {detected} 提取（检测到懒加载模式，{confidence}置信度）")
                else:
                    result_parts.append(f"图片分析: 检测到多种模式（{counts_str}）")
                    result_parts.append("请指定 force_image_attr")
            else:
                result_parts.append(f"包含 {image_count} 张图片")

        return "\n".join(result_parts)

    except httpx.HTTPError as e:
        return f"错误: 无法获取页面 - {str(e)}"
    except Exception as e:
        return f"错误: 处理页面时出错 - {str(e)}"


def _extract_title(tree, html: str, url: str) -> str:
    """Extract page title from HTML."""
    # Try <title> tag
    title_elem = tree.xpath("//title")
    if title_elem:
        title = title_elem[0].text_content().strip()
        if title:
            return title

    # Try <h1> tag
    h1_elem = tree.xpath("//h1")
    if h1_elem:
        title = h1_elem[0].text_content().strip()
        if title:
            return title

    # Try og:title meta
    og_title = tree.xpath('//meta[@property="og:title"]/@content')
    if og_title:
        return og_title[0].strip()

    # Fallback to URL
    return url


def _extract_by_selector(tree, selector: str) -> str | None:
    """Extract HTML content by CSS selector."""
    try:
        # Use cssselect for CSS selector support
        elements = tree.cssselect(selector)
        if not elements:
            return None

        # Combine all matched elements
        html_parts = []
        for elem in elements:
            html_parts.append(lxml_html.tostring(elem, encoding="unicode", method="html"))

        return "\n".join(html_parts)
    except Exception:
        return None
