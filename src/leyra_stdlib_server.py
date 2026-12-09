"""Standalone LEYRA gateway using only Python's standard library.

This server mirrors the LEYRA routes without requiring FastAPI or Uvicorn.
It forwards only to an explicitly configured OpenAI-compatible provider.
"""
from __future__ import annotations

import hmac
import json
import os
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit
from urllib.request import Request, urlopen

from .leyra_skills import activate_skill, discover_skills, read_skill_resource, skill_catalog


MAX_BODY = 2 * 1024 * 1024
MAX_MESSAGES = 100


class GatewayError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message


def settings() -> tuple[str, str, str, float]:
    base = os.getenv("LEYRA_UPSTREAM_BASE_URL", "").strip().rstrip("/")
    token = os.getenv("LEYRA_GATEWAY_TOKEN", "").strip()
    api_key = os.getenv("LEYRA_UPSTREAM_API_KEY", "").strip()
    if not base:
        raise GatewayError(503, "LEYRA provider is not configured.")
    if not token:
        raise GatewayError(503, "LEYRA gateway authentication is not configured.")
    parsed = urlsplit(base)
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
        raise GatewayError(503, "Provider URL must use HTTPS (HTTP only for localhost).")
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise GatewayError(503, "Provider URL is invalid.")
    try:
        parsed.port
        timeout = float(os.getenv("LEYRA_UPSTREAM_TIMEOUT_SECONDS", "90"))
    except (ValueError, TypeError):
        raise GatewayError(503, "Provider URL port or timeout is invalid.")
    if not 5 <= timeout <= 300:
        raise GatewayError(503, "Provider timeout must be between 5 and 300 seconds.")
    return base, token, api_key, timeout


def auth(handler: BaseHTTPRequestHandler, expected: str) -> None:
    scheme, sep, supplied = handler.headers.get("Authorization", "").partition(" ")
    if not sep or scheme.lower() != "bearer" or not hmac.compare_digest(supplied, expected):
        raise GatewayError(401, "Invalid or missing LEYRA gateway token.")


def provider_request(base: str, api_key: str, path: str, method: str = "GET",
                     body: bytes | None = None, timeout: float = 90,
                     extra_headers: dict[str, str] | None = None):
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if body is not None:
        headers["Content-Type"] = "application/json"
    if extra_headers:
        headers.update(extra_headers)
    req = Request(f"{base}/{path.lstrip('/')}", data=body, headers=headers, method=method)
    return urlopen(req, timeout=timeout)


def apply_openrouter_router(payload: dict, base_url: str) -> dict:
    """Apply the same server-owned Auto Router policy as the FastAPI gateway."""
    plugin_ids = {"openrouter/auto": "auto-router", "openrouter/auto-beta": "auto-beta-router"}
    plugin_id = plugin_ids.get(str(payload.get("model", "")))
    if plugin_id is None:
        return payload
    if urlsplit(base_url).hostname != "openrouter.ai":
        raise GatewayError(400, "openrouter/auto requires the OpenRouter API endpoint.")
    allowed_raw = os.getenv("LEYRA_OPENROUTER_ALLOWED_MODELS", "anthropic/*,openai/gpt-5.1").strip()
    allowed = [item.strip() for item in allowed_raw.split(",") if item.strip()]
    if not allowed:
        raise GatewayError(503, "OpenRouter Auto Router requires at least one allowed model pattern.")
    cost_tier = os.getenv("LEYRA_OPENROUTER_COST_TIER", "medium").strip().lower()
    if cost_tier not in {"low", "medium", "high"}:
        raise GatewayError(503, "LEYRA_OPENROUTER_COST_TIER must be low, medium, or high.")
    plugin = {"id": plugin_id, "allowed_models": allowed, "cost_tier": cost_tier}
    excluded_raw = os.getenv("LEYRA_OPENROUTER_EXCLUDED_MODELS", "").strip()
    excluded = [item.strip() for item in excluded_raw.split(",") if item.strip()]
    if excluded:
        plugin["excluded_models"] = excluded
    outgoing = dict(payload)
    plugins = outgoing.get("plugins", [])
    if not isinstance(plugins, list):
        raise GatewayError(400, "The plugins field must be a JSON array.")
    outgoing["plugins"] = [
        item for item in plugins
        if not (isinstance(item, dict) and item.get("id") in {"auto-router", "auto-beta-router"})
    ] + [plugin]
    return outgoing


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LEYRA-stdlib-gateway"
    sys_version = ""

    def log_message(self, fmt: str, *args) -> None:
        # Avoid logging headers, tokens, request bodies, or provider responses.
        sys.stderr.write("[LEYRA] " + (fmt % args) + "\n")

    def end_headers(self) -> None:
        # Allow browser clients on other origins to call the token-protected API.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Max-Age", "600")
        super().end_headers()

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def send_json(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def send_error_json(self, status: int, message: str) -> None:
        self.send_json(status, {"error": {"message": message}})

    def require_settings(self):
        return settings()

    def do_GET(self) -> None:
        try:
            if self.path in {"/health", "/leyra/health"}:
                configured = bool(os.getenv("LEYRA_UPSTREAM_BASE_URL", "").strip()
                                  and os.getenv("LEYRA_GATEWAY_TOKEN", "").strip())
                self.send_json(200, {
                    "service": "leyra-gateway",
                    "status": "ready" if configured else "needs_configuration"
                })
                return

            base, token, api_key, timeout = self.require_settings()
            auth(self, token)

            if self.path in {"/openai/status", "/leyra/connection/test"}:
                endpoint = "models"
                try:
                    with provider_request(base, api_key, endpoint, timeout=timeout) as upstream:
                        status = upstream.status
                except HTTPError as exc:
                    raise GatewayError(502, f"Provider connection failed with HTTP {exc.code}.")
                except (URLError, TimeoutError, OSError):
                    raise GatewayError(502, "Could not reach the configured model provider.")
                self.send_json(200, {
                    "service": "leyra-gateway",
                    "connection": "connected",
                    "provider_host": urlsplit(base).hostname,
                    "models_endpoint_status": status,
                    "api_key_configured": bool(api_key)
                })
                return

            parsed_request = urlsplit(self.path)
            request_path = parsed_request.path
            if request_path in {"/leyra/v1/models", "/leyra/v1/models/count"} or request_path.startswith("/leyra/v1/model/"):
                allowed_query = {"output_modalities", "endpoints", "supported_parameters", "sort", "offset", "limit"}
                query_pairs = parse_qsl(parsed_request.query, keep_blank_values=False)
                if any(key not in allowed_query or len(value) > 256 or any(ord(ch) < 32 for ch in value)
                       for key, value in query_pairs):
                    raise GatewayError(400, "Invalid or unsupported model catalog query parameter.")
                model_endpoint = "models/count" if request_path == "/leyra/v1/models/count" else "models"
                upstream_path = model_endpoint + (("?" + urlencode(query_pairs)) if query_pairs else "")
                if request_path not in {"/leyra/v1/models", "/leyra/v1/models/count"}:
                    parts = request_path[len("/leyra/v1/model/"):].split("/", 1)
                    if len(parts) != 2:
                        raise GatewayError(400, "Model lookup must use /model/{author}/{slug}.")
                    author, slug = unquote(parts[0]), unquote(parts[1])
                    if (not author or not slug or any(p in {"", ".", ".."} for p in slug.split("/"))
                            or not all(ch.isalnum() or ch in "-_." for ch in author)):
                        raise GatewayError(400, "Invalid model identifier.")
                    upstream_path = "model/" + quote(author, safe="") + "/" + quote(slug, safe="/:-_.")
                try:
                    with provider_request(base, api_key, upstream_path, timeout=timeout) as upstream:
                        data = upstream.read(MAX_BODY + 1)
                        if len(data) > MAX_BODY:
                            raise GatewayError(502, "Provider response is too large.")
                        self.send_response(upstream.status)
                        self.send_header("Content-Type", upstream.headers.get("Content-Type", "application/json"))
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                except HTTPError as exc:
                    raise GatewayError(502, f"The configured provider rejected the model request (HTTP {exc.code}).")
                except (URLError, TimeoutError, OSError):
                    raise GatewayError(502, "Could not reach the configured model provider.")
                return

            if request_path == "/leyra/v1/skills":
                catalog = skill_catalog(discover_skills())
                self.send_json(200, {"object": "list", "data": catalog, "count": len(catalog)})
                return

            parts = request_path.strip("/").split("/")
            if len(parts) == 5 and parts[:3] == ["leyra", "v1", "skills"] and parts[4] == "activate":
                name = unquote(parts[3])
                try:
                    result = activate_skill(name)
                except KeyError:
                    raise GatewayError(404, "Skill not found or not available.")
                except ValueError as exc:
                    raise GatewayError(400, str(exc))
                self.send_json(200, result)
                return

            if len(parts) >= 6 and parts[:3] == ["leyra", "v1", "skills"] and parts[4] == "resources":
                name = unquote(parts[3])
                resource_path = unquote("/".join(parts[5:]))
                try:
                    content = read_skill_resource(name, resource_path)
                except (KeyError, FileNotFoundError):
                    raise GatewayError(404, "Skill resource not found.")
                except ValueError as exc:
                    raise GatewayError(400, str(exc))
                raw = content.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
                return

            raise GatewayError(404, "Not found.")
        except GatewayError as exc:
            self.send_error_json(exc.status, exc.message)

    def do_POST(self) -> None:
        try:
            base, token, api_key, timeout = self.require_settings()
            auth(self, token)
            request_path = urlsplit(self.path).path
            if request_path not in {"/leyra/v1/chat/completions", "/leyra/v1/responses"}:
                raise GatewayError(404, "Not found.")

            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise GatewayError(400, "Invalid Content-Length.")
            if size <= 0 or size > MAX_BODY:
                raise GatewayError(413, "Request body must be between 1 byte and 2 MiB.")
            raw = self.rfile.read(size)
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise GatewayError(400, "Request body must be valid JSON.")
            if not isinstance(payload, dict):
                raise GatewayError(400, "Request body must be a JSON object.")
            if not isinstance(payload.get("model"), str) or not payload["model"].strip():
                raise GatewayError(400, "A model name is required.")
            is_responses = request_path == "/leyra/v1/responses"
            if is_responses:
                if "input" not in payload or not isinstance(payload["input"], (str, list)):
                    raise GatewayError(400, "The input field must be a string or message array.")
            else:
                messages = payload.get("messages")
                if not isinstance(messages, list) or not messages:
                    raise GatewayError(400, "At least one message is required.")
                if len(messages) > MAX_MESSAGES:
                    raise GatewayError(413, "A maximum of 100 messages is allowed.")

            payload = apply_openrouter_router(payload, base)
            extra_headers = {}
            if payload.get("model") in {"openrouter/auto", "openrouter/auto-beta"} and os.getenv("LEYRA_OPENROUTER_ROUTER_METADATA", "true").strip().lower() in {"1", "true", "yes", "on"}:
                extra_headers["X-OpenRouter-Metadata"] = "enabled"
            if urlsplit(base).hostname == "openrouter.ai":
                extra_headers["X-Title"] = "LEYRA IA OMEGA"
            endpoint = "responses" if is_responses else "chat/completions"
            try:
                upstream = provider_request(
                    base, api_key, endpoint, method="POST",
                    body=json.dumps(payload).encode("utf-8"), timeout=timeout,
                    extra_headers=extra_headers,
                )
            except HTTPError as exc:
                exc.close()
                raise GatewayError(502, "The configured provider rejected the chat request.")
            except (URLError, TimeoutError, OSError):
                raise GatewayError(502, "Could not reach the configured model provider.")

            with upstream:
                content_type = upstream.headers.get("Content-Type", "application/json")
                if payload.get("stream") is True:
                    self.send_response(upstream.status)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True
                    try:
                        while True:
                            chunk = upstream.read(8192)
                            if not chunk:
                                break
                            self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii"))
                            self.wfile.write(chunk)
                            self.wfile.write(b"\r\n")
                            self.wfile.flush()
                        self.wfile.write(b"0\r\n\r\n")
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                else:
                    data = upstream.read(MAX_BODY * 4)
                    self.send_response(upstream.status)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
        except GatewayError as exc:
            self.send_error_json(exc.status, exc.message)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_HEAD(self) -> None:
        self.send_error_json(405, "Method not allowed.")


def main() -> None:
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    print(f"LEYRA Gateway (stdlib) listening on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping LEYRA Gateway...", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
