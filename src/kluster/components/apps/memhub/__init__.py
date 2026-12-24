"""The memory service's program: a remote MCP server over one directory of markdown notes.

`store` keeps the directory: which paths are notes, how one is replaced, what
its front matter must hold, and the search. `server` is the MCP server over
it: the tools, the token check and the health answer. Neither imports
anything of `kluster`, so the two files run by themselves, as a package,
beside FastMCP and PyYAML.
"""
