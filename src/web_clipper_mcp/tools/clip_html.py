"""Clip HTML tool - convert raw HTML to Markdown."""

from pathlib import Path

from ..converters.html_to_md import convert_html_to_markdown


def clip_html(
    html: str,
    base_url: str = "",
    save_to: str | None = None,
    download_images: bool = True,
) -> str:
    """Convert raw HTML to Markdown with optional image download.

    Args:
        html: Raw HTML content to convert
        base_url: Base URL for resolving relative image URLs
        save_to: Optional file path to save the Markdown
        download_images: Whether to download images locally

    Returns:
        Markdown content with preview and metadata
    """
    try:
        if not html.strip():
            return "错误: HTML 内容为空"

        # Determine save directory
        save_dir = None
        if save_to:
            save_dir = Path(save_to).parent
            save_dir.mkdir(parents=True, exist_ok=True)

        # Convert to Markdown
        markdown_content = convert_html_to_markdown(
            html=html,
            base_url=base_url,
            save_dir=save_dir,
            download_images=download_images,
        )

        # Save if requested
        if save_to:
            save_path = Path(save_to)
            save_path.write_text(markdown_content, encoding="utf-8")

        # Build result
        result_parts = []
        result_parts.append(f"字数: {len(markdown_content)}")
        result_parts.append("")

        # Preview (first 500 chars)
        preview = markdown_content[:500]
        if len(markdown_content) > 500:
            preview += "..."
        result_parts.append("---")
        result_parts.append(preview)
        result_parts.append("---")

        if save_to:
            result_parts.append("")
            result_parts.append(f"已保存到: {save_to}")

        # Count images
        import re
        image_count = len(re.findall(r"!\[.*?\]\(.*?\)", markdown_content))
        if image_count > 0:
            result_parts.append(f"包含 {image_count} 张图片")

        return "\n".join(result_parts)

    except Exception as e:
        return f"错误: 处理 HTML 时出错 - {str(e)}"
