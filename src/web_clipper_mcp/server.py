"""Web Clipper MCP Server - Main entry point."""

import asyncio
import sys
from typing import Any

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import (
    TextContent,
    Tool,
    Prompt,
    PromptArgument,
    PromptMessage,
    GetPromptResult,
)

from .tools.get_page_structure import get_page_structure
from .tools.clip_url import clip_url
from .tools.clip_html import clip_html


def create_server() -> Server:
    """Create the MCP server."""
    server = Server("web-clipper-mcp")

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        """List available tools."""
        return [
            Tool(
                name="get_page_structure",
                description="Analyze a web page's structure and return a summary with CSS selector suggestions. Use this when the user wants to see what's on a page before clipping, or when auto-extraction didn't give the expected results.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "The URL to analyze",
                        }
                    },
                    "required": ["url"],
                },
            ),
            Tool(
                name="clip_url",
                description="Extract content from a URL and convert to Markdown. Supports optional CSS selector for specific content, and can download images locally. Returns a preview of the content.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "The URL to clip",
                        },
                        "selector": {
                            "type": "string",
                            "description": "Optional CSS selector to extract specific content (e.g., 'article.main', 'div.content')",
                        },
                        "save_to": {
                            "type": "string",
                            "description": "Optional file path to save the Markdown (e.g., '~/notes/article.md')",
                        },
                        "download_images": {
                            "type": "boolean",
                            "description": "Whether to download images locally (default: true)",
                            "default": True,
                        },
                        "force_image_attr": {
                            "type": "string",
                            "description": "Force using specific attribute for images (e.g., 'data-src', 'src', 'file'). When not specified, the tool auto-detects the best attribute.",
                        },
                    },
                    "required": ["url"],
                },
            ),
            Tool(
                name="clip_html",
                description="Convert raw HTML to Markdown. Use this when the user has copied HTML from a browser and wants to convert it. Supports image download.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "html": {
                            "type": "string",
                            "description": "Raw HTML content to convert",
                        },
                        "base_url": {
                            "type": "string",
                            "description": "Base URL for resolving relative image URLs",
                        },
                        "save_to": {
                            "type": "string",
                            "description": "Optional file path to save the Markdown",
                        },
                        "download_images": {
                            "type": "boolean",
                            "description": "Whether to download images locally (default: true)",
                            "default": True,
                        },
                    },
                    "required": ["html"],
                },
            ),
        ]

    @server.list_prompts()
    async def list_prompts() -> list[Prompt]:
        """List available prompts."""
        return [
            Prompt(
                name="clip-webpage",
                description="Clip a web page to Markdown with images. Use this workflow for best results.",
                arguments=[
                    PromptArgument(
                        name="url",
                        description="The URL to clip",
                        required=True,
                    ),
                    PromptArgument(
                        name="content_selector",
                        description="CSS selector for content area (e.g., 'article', 'div.post')",
                        required=False,
                    ),
                ],
            ),
        ]

    @server.get_prompt()
    async def get_prompt(name: str, arguments: dict[str, Any]) -> GetPromptResult:
        """Get a prompt template."""
        if name == "clip-webpage":
            url = arguments.get("url", "")
            selector = arguments.get("content_selector", "")

            workflow = f"""Web Clipper workflow for: {url}

Recommended steps:
1. Call get_page_structure(url) to analyze the page structure
2. Identify the main content area (look for article, post, or content divs)
3. Call clip_url() with appropriate parameters:
   - url: the target URL
   - selector: CSS selector for content (if identified)
   - save_to: optional custom path (default: ~/Downloads/web-clipper/{{timestamp}}/{{title}}.md)
   - download_images: true (default) to download images locally
   - force_image_attr: only if you detect lazy-loading issues

4. If the result shows "检测到懒加载模式" with medium/high confidence, the images were extracted correctly
5. If you see "请指定 force_image_attr", check the page structure and specify the correct attribute

Tips:
- The tool auto-detects lazy-loaded images (data-src, file, etc.) and downloads them
- If auto-extraction misses content, use get_page_structure first, then pass selector
- Images are auto-downloaded to ~/Downloads/web-clipper/{{timestamp}}/images/
- Use edit tool to clean up the saved Markdown if needed

URL: {url}
{f"Selector: {selector}" if selector else ""}"""

            return GetPromptResult(
                messages=[
                    PromptMessage(
                        role="user",
                        content=TextContent(type="text", text=workflow),
                    )
                ]
            )
        else:
            return GetPromptResult(
                messages=[
                    PromptMessage(
                        role="user",
                        content=TextContent(type="text", text=f"Unknown prompt: {name}"),
                    )
                ]
            )

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
        """Handle tool calls."""
        try:
            if name == "get_page_structure":
                result = get_page_structure(url=arguments["url"])
            elif name == "clip_url":
                result = clip_url(
                    url=arguments["url"],
                    selector=arguments.get("selector"),
                    save_to=arguments.get("save_to"),
                    download_images=arguments.get("download_images", True),
                    force_image_attr=arguments.get("force_image_attr"),
                )
            elif name == "clip_html":
                result = clip_html(
                    html=arguments["html"],
                    base_url=arguments.get("base_url", ""),
                    save_to=arguments.get("save_to"),
                    download_images=arguments.get("download_images", True),
                )
            else:
                result = f"错误: 未知工具 '{name}'"

            return [TextContent(type="text", text=result)]

        except Exception as e:
            return [TextContent(type="text", text=f"错误: {str(e)}")]

    return server


async def main():
    """Run the MCP server."""
    server = create_server()

    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


def run():
    """Entry point for the server."""
    asyncio.run(main())


if __name__ == "__main__":
    run()
