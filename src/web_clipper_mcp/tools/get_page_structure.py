"""Get page structure tool - analyze HTML structure and suggest CSS selectors."""

import httpx
from lxml import html as lxml_html

from ..extractors.readability import extract_with_readability


def get_page_structure(url: str) -> str:
    """Analyze a web page's structure and return a summary with CSS selector suggestions.

    Args:
        url: The URL to analyze

    Returns:
        Structured summary of the page with CSS selector suggestions
    """
    try:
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
            with httpx.Client(
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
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
        title = ""
        title_elem = tree.xpath("//title")
        if title_elem:
            title = title_elem[0].text_content().strip()

        # Get meta description
        meta_desc = ""
        meta_elem = tree.xpath('//meta[@name="description"]/@content')
        if meta_elem:
            meta_desc = meta_elem[0]

        # Analyze structure
        structure = _analyze_structure(tree)

        # Try readability extraction to suggest main content
        extraction = extract_with_readability(html, url)
        suggested_selector = _find_suggested_selector(tree, extraction["content"])

        # Build result
        result_parts = []
        result_parts.append(f"页面标题: {title}")
        result_parts.append(f"URL: {url}")

        if meta_desc:
            result_parts.append(f"描述: {meta_desc[:100]}...")

        result_parts.append("")
        result_parts.append("结构:")
        for i, item in enumerate(structure, 1):
            result_parts.append(
                f"{i}. [{item['tag']}] — {item['description']} ({item['info']})"
            )

        if suggested_selector:
            result_parts.append("")
            result_parts.append(f"建议选择器: {suggested_selector}")

        return "\n".join(result_parts)

    except httpx.HTTPError as e:
        return f"错误: 无法获取页面 - {str(e)}"
    except Exception as e:
        return f"错误: 分析页面时出错 - {str(e)}"


def _analyze_structure(tree) -> list[dict]:
    """Analyze HTML structure and return key sections."""
    sections = []

    # Look for common semantic elements
    semantic_tags = [
        ("article", "文章主体"),
        ("main", "主要内容"),
        ("header", "页头"),
        ("footer", "页脚"),
        ("nav", "导航"),
        ("aside", "侧边栏"),
        ("section", "章节"),
    ]

    for tag, desc in semantic_tags:
        elements = tree.xpath(f"//{tag}")
        for elem in elements:
            # Get class or id for selector
            selector = _get_selector(elem)
            text_len = len(elem.text_content().strip())
            img_count = len(elem.xpath(".//img"))

            info_parts = []
            if text_len > 0:
                info_parts.append(f"{text_len}字")
            if img_count > 0:
                info_parts.append(f"{img_count}张图")

            sections.append(
                {
                    "tag": selector,
                    "description": desc,
                    "info": ", ".join(info_parts) if info_parts else "空",
                }
            )

    # Look for common content containers if no article/main found
    if not any(s["description"] == "文章主体" for s in sections):
        content_patterns = [
            ('//div[contains(@class, "content")]', "内容容器"),
            ('//div[contains(@class, "article")]', "文章容器"),
            ('//div[contains(@class, "post")]', "帖子容器"),
            ('//div[contains(@class, "entry")]', "条目容器"),
            ('//div[contains(@id, "content")]', "内容容器"),
            ('//div[contains(@id, "article")]', "文章容器"),
        ]

        for xpath, desc in content_patterns:
            elements = tree.xpath(xpath)
            for elem in elements[:3]:  # Limit to first 3
                selector = _get_selector(elem)
                text_len = len(elem.text_content().strip())
                img_count = len(elem.xpath(".//img"))

                info_parts = []
                if text_len > 0:
                    info_parts.append(f"{text_len}字")
                if img_count > 0:
                    info_parts.append(f"{img_count}张图")

                sections.append(
                    {
                        "tag": selector,
                        "description": desc,
                        "info": ", ".join(info_parts) if info_parts else "空",
                    }
                )

    return sections[:10]  # Limit to 10 sections


def _get_selector(elem) -> str:
    """Get a CSS selector for an element."""
    tag = elem.tag

    # Try id first
    elem_id = elem.get("id")
    if elem_id:
        return f"{tag}#{elem_id}"

    # Try class
    classes = elem.get("class")
    if classes:
        # Take first meaningful class
        class_list = classes.split()
        if class_list:
            return f"{tag}.{class_list[0]}"

    # Use tag with positional index
    parent = elem.getparent()
    if parent is not None:
        siblings = parent.findall(f".//{tag}")
        if len(siblings) > 1:
            index = siblings.index(elem) + 1
            return f"{tag}:nth-of-type({index})"

    return tag


def _find_suggested_selector(tree, extracted_content: str) -> str | None:
    """Try to find a CSS selector that matches the extracted content."""
    if not extracted_content:
        return None

    # Look for article tag first
    article = tree.xpath("//article")
    if article:
        return _get_selector(article[0])

    # Look for main tag
    main = tree.xpath("//main")
    if main:
        return _get_selector(main[0])

    # Look for largest content div
    content_divs = tree.xpath(
        '//div[contains(@class, "content") or contains(@class, "article") or '
        'contains(@class, "post") or contains(@id, "content")]'
    )
    if content_divs:
        # Return the one with most text
        best = max(content_divs, key=lambda e: len(e.text_content()))
        return _get_selector(best)

    return None
