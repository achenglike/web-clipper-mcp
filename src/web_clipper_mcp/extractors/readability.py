"""Content extraction using Mozilla Readability."""

from readability import Document
from lxml import html as lxml_html


def extract_with_readability(html: str, url: str) -> dict:
    """Extract main content using Readability.

    Returns:
        dict with keys: title, content (HTML), text_content, length
    """
    doc = Document(html, url=url)

    title = doc.title()
    content_html = doc.summary()

    # Extract text content
    tree = lxml_html.fromstring(content_html)
    text_content = tree.text_content()
    text_content = " ".join(text_content.split())

    return {
        "title": title,
        "content": content_html,
        "text_content": text_content,
        "length": len(text_content),
    }
