"""Serve the dashboard API and static assets behind the MCP HTTP port.

When `dashboard_behind_mcp` is enabled in config.json (default off), the dashboard API listens
only on 127.0.0.1:`dashboard_port` and this module forwards `/`, static dashboard assets,
`/grimstone/*` (Observatory, embedded fonts, and brand SVG), and `/api/*` through the FastMCP
Starlette server on `server_port`.

Security boundaries stay untouched: Authorization and Origin headers are forwarded verbatim so
the dashboard API enforces its own bearer token and CORS allowlist.
"""

from __future__ import annotations

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

#: Static root paths served by dashboard_api outside /api and /grimstone.
ESTATICOS = ("/", "/index.html", "/styles.css", "/main.js", "/grimstone", "/grimstone/")
METODOS = ["GET", "POST", "OPTIONS"]

#: Hop-by-hop headers (RFC 9110 section 7.6.1) plus headers recalculated by the HTTP client.
#: `content-encoding` is dropped because httpx delivers the decoded body.
_NAO_REPASSA = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
    "transfer-encoding", "upgrade", "host", "content-length", "content-encoding",
})


#: Cap forwarded request bodies above dashboard_api's largest accepted payload (32 MiB).
_MAX_CORPO_BYTES = 33 * 1024 * 1024


def _cabecalhos(itens) -> dict[str, str]:
    return {k: v for k, v in itens if k.lower() not in _NAO_REPASSA}


def registrar(mcp, porta: int, host: str = "127.0.0.1", prazo: float = 120.0) -> None:
    """Register dashboard static, Observatory, and API forwarding routes on the FastMCP app."""
    base = f"http://{host}:{porta}"

    async def repassar(request: Request) -> Response:
        cl = request.headers.get("content-length")
        if cl is not None:
            try:
                if int(cl) > _MAX_CORPO_BYTES:
                    return JSONResponse({"error": "request body too large", "error_type": "invalid_input"},
                                        status_code=413)
            except ValueError:
                return JSONResponse({"error": "invalid Content-Length", "error_type": "invalid_input"},
                                    status_code=400)
        corpo = await request.body()
        if len(corpo) > _MAX_CORPO_BYTES:
            return JSONResponse({"error": "request body too large", "error_type": "invalid_input"}, status_code=413)
        url = base + request.url.path + (f"?{request.url.query}" if request.url.query else "")
        try:
            async with httpx.AsyncClient(timeout=prazo, trust_env=False) as cliente:
                r = await cliente.request(request.method, url, content=corpo,
                                          headers=_cabecalhos(request.headers.items()))
        except httpx.HTTPError as e:
            return JSONResponse({"error": f"dashboard API not reachable behind the MCP port ({type(e).__name__})",
                                 "error_type": "unavailable", "retryable": True}, status_code=502)
        return Response(r.content, status_code=r.status_code, headers=_cabecalhos(r.headers.items()))

    for caminho in ESTATICOS:
        mcp.custom_route(caminho, methods=["GET"], include_in_schema=False)(repassar)
    mcp.custom_route("/grimstone/{resto:path}", methods=["GET"], include_in_schema=False)(repassar)
    mcp.custom_route("/api/{resto:path}", methods=METODOS, include_in_schema=False)(repassar)
