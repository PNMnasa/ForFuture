"""Context7 documentation lookup over MCP stdio."""

import asyncio
import logging

logger = logging.getLogger(__name__)


async def _query_context7_async(library_name: str, topic: str) -> str:
    from mcp import ClientSession, StdioServerParameters  # noqa: PLC0415 - intentional lazy/local import so optional bridges stay loadable
    from mcp.client.stdio import stdio_client  # noqa: PLC0415 - intentional lazy/local import so optional bridges stay loadable
    from mcp.types import TextContent  # noqa: PLC0415 - intentional lazy/local import so optional bridges stay loadable

    server_params = StdioServerParameters(
        command="npx",
        args=["-y", "@upstash/context7-mcp@latest"],
    )
    async with (
        stdio_client(server_params) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()

        # Bước 1: Tìm Library ID trên Context7
        resolve_res = await session.call_tool(
            "resolve-library-id",
            arguments={"libraryName": library_name},
        )
        first = resolve_res.content[0] if resolve_res.content else None
        raw_text = first.text if isinstance(first, TextContent) else ""
        # Lấy ID đầu tiên có dạng /org/repo
        lib_id = ""
        for token in raw_text.split():
            if token.startswith("/") and token.count("/") >= 2:  # noqa: PLR2004 - tuned simulation threshold/limit, not a magic constant
                lib_id = token.strip(".,`\"'()")
                break

        if not lib_id:
            return ""

        # Bước 2: Lấy tài liệu code mới nhất theo chủ đề
        docs_res = await session.call_tool(
            "get-library-docs",
            arguments={
                "context7CompatibleLibraryID": lib_id,
                "topic": topic,
                "tokens": 600,  # Giữ ngắn gọn để model 1.5B đọc nhanh
            },
        )
        doc_first = docs_res.content[0] if docs_res.content else None
        return doc_first.text[:1200] if isinstance(doc_first, TextContent) else ""


def fetch_context7_docs(library_name: str, topic: str) -> str:
    """Fetch Context7 docs synchronously from the AI Coding ASMR worker thread."""
    try:
        return asyncio.run(
            asyncio.wait_for(_query_context7_async(library_name, topic), timeout=12.0),
        )
    except Exception as e:  # noqa: BLE001 - bridges must not crash; broad catch keeps the app degraded but alive
        logger.warning("[mcp:context7] fetch failed (%s): %s", type(e).__name__, e)
        return ""
