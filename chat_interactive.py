"""Interactive LEYRA chat with a live OpenRouter model catalog.

Configuration:
  LEYRA_BASE_URL   default: http://127.0.0.1:8000/leyra/v1
  LEYRA_GATEWAY_TOKEN  required; client token, never the provider API key
"""
from __future__ import annotations

import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


BASE_URL = os.getenv("LEYRA_BASE_URL", "http://127.0.0.1:8000/leyra/v1").rstrip("/")
GATEWAY_TOKEN = os.getenv("LEYRA_GATEWAY_TOKEN", "").strip()
TIMEOUT = 30


def catalog_request(path: str, params: dict | None = None) -> dict:
    """Fetch full OpenRouter model metadata through the authenticated LEYRA gateway."""
    if not GATEWAY_TOKEN:
        raise RuntimeError("Falta configurar LEYRA_GATEWAY_TOKEN.")
    url = f"{BASE_URL}/{path.lstrip('/')}"
    if params:
        url += "?" + urlencode(params)
    request = Request(url, headers={
        "Authorization": f"Bearer {GATEWAY_TOKEN}",
        "Accept": "application/json",
    })
    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read(1000).decode("utf-8", errors="replace")
        raise RuntimeError(f"Gateway respondió HTTP {exc.code}: {detail}") from exc
    except (URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"No se pudo consultar el catálogo: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise RuntimeError("Respuesta inesperada del catálogo de modelos.")
    return payload


def _price(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def describe_model(model: dict) -> str:
    arch = model.get("architecture") or {}
    modalities = "/".join(arch.get("input_modalities", [])) + " → " + "/".join(arch.get("output_modalities", []))
    pricing = model.get("pricing") or {}
    in_price, out_price = _price(pricing.get("prompt")), _price(pricing.get("completion"))
    price_text = "precio no publicado"
    if in_price is not None and out_price is not None:
        price_text = f"entrada ${in_price * 1_000_000:.3g}/M · salida ${out_price * 1_000_000:.3g}/M"
    context = model.get("context_length")
    tools = "tools" in (model.get("supported_parameters") or [])
    return f"{modalities} | contexto: {context or 'N/D'} | {price_text} | tools: {'sí' if tools else 'no'}"


def load_models() -> list[dict]:
    payload = catalog_request("models", {"output_modalities": "text", "endpoints": "/api/v1/chat/completions"})
    return [item for item in payload["data"] if isinstance(item, dict) and item.get("id")]


def filter_models(models: list[dict], query: str = "", modality: str = "all",
                  tools_only: bool = False, free_only: bool = False) -> list[dict]:
    result = []
    needle = query.casefold().strip()
    for model in models:
        arch = model.get("architecture") or {}
        mods = set(arch.get("input_modalities", [])) | set(arch.get("output_modalities", []))
        haystack = f"{model.get('id', '')} {model.get('name', '')} {model.get('description', '')}".casefold()
        if needle and needle not in haystack:
            continue
        if modality != "all" and modality not in mods:
            continue
        if tools_only and "tools" not in (model.get("supported_parameters") or []):
            continue
        if free_only:
            pricing = model.get("pricing") or {}
            if _price(pricing.get("prompt")) != 0 or _price(pricing.get("completion")) != 0:
                continue
        result.append(model)
    return result


TASK_KEYWORDS = {
    "coding": ("code", "coding", "programming", "developer", "python", "javascript", "typescript", "debug"),
    "reasoning": ("reason", "reasoning", "thinking", "math", "logic", "analytical"),
    "research": ("research", "search", "web", "browser", "grounding"),
    "vision": ("vision", "multimodal", "image", "visual"),
    "general": (),
}


def classify_task(task: str) -> str:
    """Map a natural-language task to a conservative capability profile."""
    text = task.casefold()
    if any(word in text for word in ("imagen", "foto", "captura", "image", "vision", "visual")):
        return "vision"
    if any(word in text for word in ("program", "código", "codigo", "debug", "script", "software", "code")):
        return "coding"
    if any(word in text for word in ("investiga", "investigación", "investigacion", "fuentes", "buscar", "research", "web")):
        return "research"
    if any(word in text for word in ("razona", "razonamiento", "lógica", "logica", "matemática", "matematica", "analiza", "reason")):
        return "reasoning"
    return "general"


def recommend_model(models: list[dict], task: str) -> tuple[dict | None, str]:
    """Rank only metadata-supported capabilities; this is a heuristic, not a benchmark."""
    profile = task if task in TASK_KEYWORDS else classify_task(task)
    candidates = models
    if profile == "vision":
        candidates = [
            m for m in models
            if "image" in (m.get("architecture") or {}).get("input_modalities", [])
        ]
        if not candidates:
            return None, "No hay modelos de chat con entrada de imágenes en el catálogo actual."
    scored = []
    keywords = TASK_KEYWORDS[profile]
    for model in candidates:
        arch = model.get("architecture") or {}
        description = f"{model.get('name', '')} {model.get('description', '')} {model.get('id', '')}".casefold()
        supported = set(model.get("supported_parameters") or [])
        score = sum(2 for word in keywords if word in description)
        if profile in {"coding", "research"} and "tools" in supported:
            score += 2
        if profile == "reasoning" and ({"reasoning", "include_reasoning"} & supported):
            score += 3
        context = model.get("context_length") or 0
        if isinstance(context, (int, float)):
            score += min(context / 200000, 2)
        pricing = model.get("pricing") or {}
        input_price = _price(pricing.get("prompt"))
        output_price = _price(pricing.get("completion"))
        if input_price is not None and output_price is not None:
            score += 1 if input_price == 0 and output_price == 0 else max(0, 1 - (input_price + output_price) * 100)
        scored.append((score, model))
    if not scored:
        return None, "No hay modelos compatibles para esa tarea."
    scored.sort(key=lambda pair: (pair[0], pair[1].get("context_length") or 0), reverse=True)
    chosen = scored[0][1]
    reasons = []
    supported = set(chosen.get("supported_parameters") or [])
    if profile == "vision":
        reasons.append("acepta imágenes como entrada")
    if profile in {"coding", "research"} and "tools" in supported:
        reasons.append("declara soporte de herramientas")
    if profile == "reasoning" and ({"reasoning", "include_reasoning"} & supported):
        reasons.append("declara parámetros de razonamiento")
    if chosen.get("context_length"):
        reasons.append(f"contexto de {chosen['context_length']} tokens")
    if not reasons:
        reasons.append("mejor puntuación heurística con los metadatos disponibles")
    return chosen, "; ".join(reasons)


def select_model(models: list[dict]) -> str | None:
    """Interactive live-catalog selector with simple filters and metadata."""
    current = list(models)
    while True:
        print("\n" + "=" * 76)
        print(f"LEYRA IA OMEGA · CATÁLOGO DINÁMICO · {len(current)} modelos")
        print("Comandos: /buscar texto | /modalidad text|image|audio|video|all")
        print("          /auto tarea | /tools | /gratis | /todos | /orden precio|contexto|nombre | q")
        print("-" * 76)
        for index, model in enumerate(current[:40], 1):
            print(f"{index:>2}. {model.get('name') or model['id']}")
            print(f"    {model['id']}")
            print(f"    {describe_model(model)}")
        if len(current) > 40:
            print(f"... y {len(current) - 40} modelos más. Usa /buscar para acotar.")
        choice = input("\nModelo número o comando: ").strip()
        low = choice.casefold()
        if low in {"q", "quit", "salir"}:
            return None
        if low.startswith("/auto "):
            task = choice[6:].strip()
            profile = classify_task(task)
            model, reason = recommend_model(current, profile)
            if model is None:
                print(reason)
                continue
            print(f"Recomendación ({profile}): {model.get('name') or model['id']}")
            print(f"ID: {model['id']} · Motivo: {reason}")
            if input("¿Usar este modelo? [S/n]: ").strip().casefold() not in {"n", "no"}:
                return model["id"]
            continue
        if low.startswith("/buscar "):
            current = filter_models(models, query=choice[8:])
        elif low.startswith("/modalidad "):
            modality = low.split(maxsplit=1)[1]
            current = filter_models(models, modality=modality)
        elif low == "/tools":
            current = filter_models(models, tools_only=True)
        elif low == "/gratis":
            current = filter_models(models, free_only=True)
        elif low == "/todos":
            current = list(models)
        elif low.startswith("/orden "):
            mode = low.split(maxsplit=1)[1]
            if mode == "nombre":
                current.sort(key=lambda m: (m.get("name") or m["id"]).casefold())
            elif mode == "contexto":
                current.sort(key=lambda m: m.get("context_length") or 0, reverse=True)
            elif mode == "precio":
                current.sort(key=lambda m: _price((m.get("pricing") or {}).get("prompt"))
                             if _price((m.get("pricing") or {}).get("prompt")) is not None else float("inf"))
            else:
                print("Orden válido: precio, contexto o nombre.")
        else:
            try:
                number = int(choice)
                if 1 <= number <= min(len(current), 40):
                    return current[number - 1]["id"]
            except ValueError:
                pass
            print("Selección no válida.")


def chat_session(client: OpenAI, model_name: str) -> str | None:
    print(f"\nLEYRA · Sesión con {model_name}")
    system_prompt = input("Instrucción del sistema (Enter para omitir): ").strip()
    history = []
    if system_prompt:
        history.append({"role": "system", "content": system_prompt})
    print("Escribe /modelos para cambiar de modelo, /limpiar para reiniciar o salir para terminar.")
    while True:
        try:
            user_input = input("\nTú: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nSesión finalizada.")
            return None
        if not user_input:
            continue
        if user_input.casefold() in {"salir", "exit", "quit"}:
            return None
        if user_input.casefold() == "/modelos":
            return "switch_model"
        if user_input.casefold() == "/limpiar":
            history = history[:1] if history and history[0]["role"] == "system" else []
            print("Conversación reiniciada.")
            continue
        history.append({"role": "user", "content": user_input})
        try:
            stream = client.chat.completions.create(model=model_name, messages=history, stream=True)
            print("LEYRA: ", end="", flush=True)
            answer = ""
            for chunk in stream:
                if chunk.choices and chunk.choices[0].delta.content:
                    part = chunk.choices[0].delta.content
                    print(part, end="", flush=True)
                    answer += part
            print()
            history.append({"role": "assistant", "content": answer})
        except Exception as exc:
            history.pop()
            print(f"Error de API: {exc}")


def main() -> int:
    from openai import OpenAI

    if not GATEWAY_TOKEN:
        print("Configura LEYRA_GATEWAY_TOKEN con el token privado del gateway.")
        return 2
    client = OpenAI(api_key=GATEWAY_TOKEN, base_url=BASE_URL)
    print("Consultando catálogo dinámico de modelos...")
    try:
        models = load_models()
    except Exception as exc:
        print(f"No se pudo cargar el catálogo: {exc}")
        return 1
    if not models:
        print("El catálogo no devolvió modelos.")
        return 1
    print(f"Catálogo actualizado: {len(models)} modelos.")
    while True:
        selected = select_model(models)
        if not selected:
            print("Hasta luego.")
            return 0
        result = chat_session(client, selected)
        if result != "switch_model":
            return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nCancelado.")
        sys.exit(130)
