import json
import time

from google import genai
from google.genai import types, errors
from httpx import TransportError


KEYS = (
    "name",
    "rationale",
    "rwlock_c",
    "rwlock_h"
)


# ============================================================
# CUSTOM EXCEPTIONS
# ============================================================

class GeminiRequestError(RuntimeError):
    pass


class InvalidResponseError(ValueError):
    pass


# ============================================================
# MODEL CONFIGURATION
# ============================================================

def get_models(cfg):

    models = [
        cfg["primary_model"],
        *cfg.get("fallback_models", [])
    ]

    return list(dict.fromkeys(models))


# ============================================================
# ERROR LOGGING
# ============================================================

def save_errors(directory, errors_seen):

    if directory is None:
        return

    directory.mkdir(
        parents=True,
        exist_ok=True
    )

    (directory / "api_errors.json").write_text(
        json.dumps(
            errors_seen,
            indent=2
        ),
        encoding="utf-8"
    )


# ============================================================
# RETRY DELAY
# ============================================================

def retry_delay(retry, attempt):

    return min(
        retry.get("max_delay_seconds", 60),
        retry.get("initial_delay_seconds", 5)
        * retry.get("backoff_multiplier", 2)
        ** attempt
    )


# ============================================================
# SHARED GEMINI REQUEST ENGINE
# ============================================================

def request(
    key,
    cfg,
    prompt,
    generation_config,
    validator,
    directory=None,
    timeout_seconds=None
):

    if timeout_seconds is None:

        timeout_seconds = cfg.get(
            "connection", {}
        ).get("timeout_seconds", 180)

    client = genai.Client(
        api_key=key,
        http_options=types.HttpOptions(
            timeout=int(timeout_seconds * 1000)
        )
    )

    models = get_models(cfg)

    retry = cfg.get("retry", {})

    max_attempts = int(
        retry.get("max_attempts", 3)
    )

    if max_attempts < 1:
        raise ValueError(
            "retry.max_attempts must be at least 1"
        )

    fallback_codes = set(
        cfg.get(
            "fallback_on",
            [404, 429, 500, 502, 503, 504]
        )
    )

    errors_seen = []
    request_number = 0

    try:

        for model_index, model in enumerate(models):

            print(
                f"\n[INFO] Using model: {model}",
                flush=True
            )

            for attempt in range(max_attempts):

                request_number += 1

                print(
                    f"[INFO] Attempt "
                    f"{attempt + 1}/{max_attempts}",
                    flush=True
                )

                start = time.perf_counter()

                try:

                    response = client.models.generate_content(
                        model=model,
                        contents=prompt,
                        config=generation_config
                    )

                    elapsed = (
                        time.perf_counter() - start
                    )

                    response_text = response.text or ""

                    if directory is not None:

                        directory.mkdir(
                            parents=True,
                            exist_ok=True
                        )

                        response_file = (
                            directory
                            / f"response-{request_number}.txt"
                        )

                        response_file.write_text(
                            response_text,
                            encoding="utf-8"
                        )

                    result = validator(response_text)

                    print(
                        f"[PASS] Response received "
                        f"in {elapsed:.2f} seconds",
                        flush=True
                    )

                    return result, model

                # --------------------------------------------
                # API errors
                # --------------------------------------------

                except errors.APIError as exc:

                    code = getattr(exc, "code", None)

                    errors_seen.append({
                        "model": model,
                        "attempt": attempt + 1,
                        "code": code,
                        "type": "APIError"
                    })

                    save_errors(
                        directory,
                        errors_seen
                    )

                    print(
                        f"[WARN] API error: {code}",
                        flush=True
                    )

                    # Authentication and permission failures
                    # should not trigger unnecessary retries.

                    if code in (401, 403):

                        raise GeminiRequestError(
                            f"Authentication or permission "
                            f"error: {code}"
                        ) from None

                    if code not in fallback_codes:

                        raise GeminiRequestError(
                            f"Non-retryable API error: {code}"
                        ) from None

                    # A missing model is unlikely to become
                    # available during an immediate retry.

                    if code == 404:

                        print(
                            "[WARN] Model unavailable.",
                            flush=True
                        )

                        break

                # --------------------------------------------
                # Network and timeout errors
                # --------------------------------------------

                except (TransportError, TimeoutError) as exc:

                    errors_seen.append({
                        "model": model,
                        "attempt": attempt + 1,
                        "code": "network_error",
                        "type": type(exc).__name__
                    })

                    save_errors(
                        directory,
                        errors_seen
                    )

                    print(
                        f"[WARN] Network or timeout error: "
                        f"{type(exc).__name__}",
                        flush=True
                    )

                # --------------------------------------------
                # Invalid model responses
                # --------------------------------------------

                except InvalidResponseError as exc:

                    errors_seen.append({
                        "model": model,
                        "attempt": attempt + 1,
                        "code": "invalid_response",
                        "message": str(exc).replace(
                            key,
                            "[REDACTED]"
                        )
                    })

                    save_errors(
                        directory,
                        errors_seen
                    )

                    print(
                        f"[WARN] Invalid model response: {exc}",
                        flush=True
                    )

                # --------------------------------------------
                # Exponential backoff
                # --------------------------------------------

                if attempt + 1 < max_attempts:

                    delay = retry_delay(
                        retry,
                        attempt
                    )

                    print(
                        f"[INFO] Retrying in "
                        f"{delay} seconds...",
                        flush=True
                    )

                    time.sleep(delay)

            if model_index + 1 < len(models):

                print(
                    "[INFO] Switching to fallback model...",
                    flush=True
                )

        raise GeminiRequestError(
            "All configured models exhausted."
        )

    finally:

        client.close()


# ============================================================
# POLICY RESPONSE VALIDATION
# ============================================================

def validate_policy(response_text):

    if not response_text.strip():

        raise InvalidResponseError(
            "Empty policy response"
        )

    try:

        candidate = json.loads(response_text)

    except json.JSONDecodeError as exc:

        raise InvalidResponseError(
            f"Invalid JSON: {exc.msg}"
        ) from None

    if not isinstance(candidate, dict):

        raise InvalidResponseError(
            "Policy response must be a JSON object"
        )

    for key in KEYS:

        value = candidate.get(key)

        if not isinstance(value, str) or not value.strip():

            raise InvalidResponseError(
                f"Missing or invalid field: {key}"
            )

    return candidate


# ============================================================
# POLICY GENERATION
# ============================================================

def generate(key, cfg, prompt, d):

    schema = {
        "type": "object",
        "properties": {
            key: {"type": "string"}
            for key in KEYS
        },
        "required": list(KEYS)
    }

    generation = dict(
        cfg.get("generation", {})
    )

    # Assign these fields directly to avoid duplicate
    # keyword arguments from models.yaml.

    generation["response_mime_type"] = (
        "application/json"
    )

    generation["response_schema"] = schema

    generation_config = types.GenerateContentConfig(
        **generation
    )

    return request(
        key=key,
        cfg=cfg,
        prompt=prompt,
        generation_config=generation_config,
        validator=validate_policy,
        directory=d
    )


# ============================================================
# HEALTH CHECK RESPONSE VALIDATION
# ============================================================

def validate_health_response(response_text):

    if not response_text.strip():

        raise InvalidResponseError(
            "API returned an empty response"
        )

    try:

        result = json.loads(response_text)

    except json.JSONDecodeError:

        raise InvalidResponseError(
            "Health check returned invalid JSON"
        ) from None

    if not isinstance(result, dict):

        raise InvalidResponseError(
            "Expected a JSON object"
        )

    answer = result.get("answer")

    if not isinstance(answer, str) or not answer.strip():

        raise InvalidResponseError(
            "Missing health check answer"
        )

    return answer


# ============================================================
# API HEALTH CHECK
# ============================================================

def health_check(key, cfg):

    health = cfg.get("health_check", {})

    schema = {
        "type": "object",
        "properties": {
            "answer": {
                "type": "string"
            }
        },
        "required": ["answer"]
    }

    generation_config = types.GenerateContentConfig(
        temperature=0.2,
        max_output_tokens=health.get(
            "max_output_tokens",
            512
        ),
        response_mime_type="application/json",
        response_schema=schema
    )

    return request(
        key=key,
        cfg=cfg,
        prompt=(
            "Explain writer starvation "
            "in two concise sentences."
        ),
        generation_config=generation_config,
        validator=validate_health_response,
        timeout_seconds=health.get(
            "timeout_seconds",
            60
        )
    )