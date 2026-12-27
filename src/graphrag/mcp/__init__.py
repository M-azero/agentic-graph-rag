"""Model Context Protocol: other AI apps using this service as a tool.

`server.mount_mcp` adds the endpoint and its OAuth authorization server to the
API; `tools` is what a connected app can call; `oauth` and `store` are the
sign-in flow and where its credentials live.
"""
