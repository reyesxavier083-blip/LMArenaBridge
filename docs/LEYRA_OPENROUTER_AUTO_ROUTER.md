# LEYRA IA — OpenRouter Auto Router

LEYRA exposes OpenRouter's Responses API through its authenticated backend gateway. The provider credential remains on the server; browser and mobile clients send only the separate `LEYRA_GATEWAY_TOKEN`.

## Server configuration

Set these variables in the server environment (do not commit real keys):

```bash
export LEYRA_UPSTREAM_BASE_URL="https://openrouter.ai/api/v1"
export LEYRA_UPSTREAM_API_KEY="YOUR_OPENROUTER_API_KEY"
export LEYRA_GATEWAY_TOKEN="YOUR_SEPARATE_LONG_RANDOM_LEYRA_TOKEN"
export LEYRA_UPSTREAM_TIMEOUT_SECONDS="90"

# Hard policy applied by the server to automatic routing requests:
export LEYRA_OPENROUTER_ALLOWED_MODELS="anthropic/*,openai/gpt-5.1"
export LEYRA_OPENROUTER_EXCLUDED_MODELS=""
export LEYRA_OPENROUTER_COST_TIER="medium"
export LEYRA_OPENROUTER_ROUTER_METADATA="true"
```

The default allowlist intentionally follows the requested example. Change it on the server if the account should route to a different set of models. Valid cost tiers are `low`, `medium`, and `high`. The Auto Router does not have a separate flat fee; the selected model's normal API rate applies.

## Free Models Router

LEYRA also supports OpenRouter's `openrouter/free` model directly. It does not require an Auto Router plugin or an allowlist: OpenRouter randomly selects an available free model that supports the request's capabilities. The gateway forwards this model identifier unchanged and returns the provider response, including its `model` field so the caller can see which model actually answered.

Example:

```bash
curl -fsS http://127.0.0.1:8000/leyra/v1/responses \\
  -H "Authorization: Bearer $LEYRA_GATEWAY_TOKEN" \\
  -H "Content-Type: application/json" \\
  -d '{
    "model": "openrouter/free",
    "input": "Hello! What can you help me with today?"
  }' | jq -r '
    ([.output[] | select(.type == "message")] | last | .content[] |
      select(.type == "output_text") | .text),
    "Model used: \\(.model)"
  '
```

The router itself and routed free-model inference are priced at $0. However, free models have tighter rate limits, may be temporarily unavailable, and can be slower or less capable than paid models. The selected model can change between requests. For a specific free model, use its exact model ID with the `:free` suffix when available. Check OpenRouter's live free-model catalog and account-specific rate limits before relying on it for production workloads.

## Responses API

Authenticated endpoint:

`POST /leyra/v1/responses`

Example from Termux:

```bash
curl -fsS http://127.0.0.1:8000/leyra/v1/responses \
  -H "Authorization: Bearer $LEYRA_GATEWAY_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "openrouter/auto",
    "input": "Explain quantum entanglement"
  }' | jq -r '
    ([.output[] | select(.type == "message")] | last | .content[] |
      select(.type == "output_text") | .text),
    "Model used: \\(.model)"
  '
```

The server injects the configured `auto-router` plugin and ignores client attempts to replace its allowlist or cost tier. The response JSON is passed through, including the actual selected `model` field. Streaming Responses API requests are forwarded as Server-Sent Events.

## Chat Completions compatibility

Existing clients can also use `POST /leyra/v1/chat/completions` with `model: "openrouter/auto"`. The gateway applies the same server-side plugin policy before forwarding the request.

## Auto Beta

For `model: "openrouter/auto-beta"`, the gateway automatically uses plugin ID `auto-beta-router`. Do not send `auto-router` for this model: OpenRouter documents that settings under the mismatched plugin ID are silently ignored.

## Security and boundaries

- `LEYRA_UPSTREAM_API_KEY` is sent only from the backend to OpenRouter.
- `LEYRA_GATEWAY_TOKEN` authenticates the client to LEYRA and is not forwarded upstream.
- Automatic routing is rejected unless the configured upstream hostname is exactly `openrouter.ai`.
- The server controls allowed/excluded model patterns and cost tier; client-supplied router settings cannot loosen that policy.
- Provider error bodies are not relayed to clients.
- A successful mock test does not prove live account access. A real connection requires a valid server-side key and a live request.

See the [official Auto Router guide](https://openrouter.ai/docs/guides/routing/routers/auto-router) for supported settings and model-pattern syntax.


## Dynamic Models Catalog

LEYRA proxies OpenRouter's Models API through the gateway, keeping the provider API key on the server. The catalog supports these documented filters:

- `output_modalities`: `text`, `image`, `video`, `audio`, `speech`, `transcription`, `embeddings`, `rerank`, `decisions`, or `all`.
- `endpoints`: one or more supported API request paths, such as `/api/v1/chat/completions` or `/api/v1/responses`.
- `supported_parameters`: for example `tools` to find models with function calling.
- `sort`: `pricing-low-to-high`, `pricing-high-to-low`, `context-high-to-low`, `throughput-high-to-low`, `latency-low-to-high`, `most-popular`, `top-weekly`, or `newest`.
- `offset` and `limit`: pagination controls supported by OpenRouter.

The gateway only forwards these documented query keys and rejects unknown keys.

### List and filter models

```bash
# Default text-output models
curl -fsS "http://127.0.0.1:8000/leyra/v1/models" \
  -H "Authorization: Bearer $LEYRA_GATEWAY_TOKEN" | jq

# Image-generation models
curl -fsS "http://127.0.0.1:8000/leyra/v1/models?output_modalities=image" \
  -H "Authorization: Bearer $LEYRA_GATEWAY_TOKEN" | jq

# Models with tool calling, cheapest first
curl -fsS "http://127.0.0.1:8000/leyra/v1/models?supported_parameters=tools&sort=pricing-low-to-high" \
  -H "Authorization: Bearer $LEYRA_GATEWAY_TOKEN" | jq

# Models that serve the Responses API
curl -fsS "http://127.0.0.1:8000/leyra/v1/models?endpoints=/api/v1/responses" \
  -H "Authorization: Bearer $LEYRA_GATEWAY_TOKEN" | jq
```

### Count matching models

```bash
curl -fsS "http://127.0.0.1:8000/leyra/v1/models/count?output_modalities=image" \
  -H "Authorization: Bearer $LEYRA_GATEWAY_TOKEN" | jq
```

### Look up one model

```bash
curl -fsS "http://127.0.0.1:8000/leyra/v1/model/anthropic/claude-sonnet-4-5" \
  -H "Authorization: Bearer $LEYRA_GATEWAY_TOKEN" | jq
```

The gateway returns OpenRouter's model metadata, including model ID, canonical slug, context length, input/output modalities, pricing, supported parameters, provider limits, and endpoint support when those fields are supplied by OpenRouter. Pricing is metadata, not a quote or a guarantee that conditional pricing will never change. Use the live response as the source of truth.


## Interactive model selector

The repository's `chat_interactive.py` now reads the live catalog through the authenticated LEYRA gateway. It restricts choices to text-output models that serve Chat Completions, then displays model ID, modalities, context size, input/output pricing, and tool-calling support.

Configure the client token and run it:

```bash
export LEYRA_BASE_URL="http://127.0.0.1:8000/leyra/v1"
export LEYRA_GATEWAY_TOKEN="YOUR_LEYRA_CLIENT_TOKEN"
python chat_interactive.py
```

Selector commands:

- `/buscar texto` searches model names, IDs, and descriptions.
- `/modalidad image` filters by an input or output modality.
- `/tools` shows models supporting tool calling.
- `/gratis` filters models whose published input and output token prices are both zero.
- `/orden precio|contexto|nombre` sorts the visible catalog.
- `/todos` restores the full chat-capable catalog.

The script uses the LEYRA gateway token as the client credential. The OpenRouter provider key remains exclusively on the gateway server. Do not paste provider keys into this script or commit them to Git.


## Task-aware model recommendations

The interactive selector can recommend a model from the live catalog using `/auto`:

- `/auto coding` or `/auto programa un script`: ranks models using model metadata and declared tool support.
- `/auto reasoning` or `/auto resuelve un problema lógico`: considers declared reasoning parameters and context length.
- `/auto research` or `/auto investiga este tema`: gives preference to models declaring tool calling.
- `/auto vision` or `/auto analiza esta imagen`: strictly filters to chat models whose input modalities include `image`.
- `/auto general`: ranks the available chat models for a general task.

The recommendation is a transparent heuristic over the current catalog (description, supported parameters, context length, and published prices), not a benchmark or guarantee of quality. Research mode does not provide web access by itself: the application must separately supply a search tool or connected retrieval service. The selected model is shown with its reason and requires confirmation; manual selection remains available.
