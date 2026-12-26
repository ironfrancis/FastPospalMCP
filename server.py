"""保留源码启动方式和 app.py 使用的 MCP 实例。"""

from fastpospal.mcp import mcp
from fastpospal.mcp.__main__ import main

__all__ = ["mcp", "main"]


if __name__ == "__main__":
    main()
