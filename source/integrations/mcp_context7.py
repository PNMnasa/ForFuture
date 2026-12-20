import asyncio

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def _query_context7_async(library_name: str, topic: str) -> str:
    server_params = StdioServerParameters(
        command="npx",
        args=["-y", "@upstash/context7-mcp@latest"],
    )
    async with stdio_client(server_params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()

        # Bước 1: Tìm Library ID trên Context7
        resolve_res = await session.call_tool(
            "resolve-library-id",
            arguments={"libraryName": library_name}
        )
        raw_text = resolve_res.content[0].text if resolve_res.content else ""
        # Lấy ID đầu tiên có dạng /org/repo
        lib_id = ""
        for token in raw_text.split():
            if token.startswith("/") and token.count("/") >= 2:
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
                "tokens": 600  # Giữ ngắn gọn để model 1.5B đọc nhanh
            }
        )
        return docs_res.content[0].text[:1200] if docs_res.content else ""

def fetch_context7_docs(library_name: str, topic: str) -> str:
    """Wrapper đồng bộ để gọi từ luồng worker của AI Coding ASMR."""
    try:
        return asyncio.run(asyncio.wait_for(_query_context7_async(library_name, topic), timeout=12.0))
    except Exception as e:  # noqa: BLE001 - MCP/subprocess failures all degrade to "no docs" (empty string)
        print(f"[mcp:context7] fetch failed ({type(e).__name__}): {e}")
        return ""
