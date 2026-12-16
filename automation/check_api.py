"""
Verify Gemini API credentials, model configuration,
structured JSON generation, retry and fallback.
"""

import sys
import time

from core.config_loader import load
from core.gemini_client import health_check


def main():

    print("=" * 60)
    print("GEMINI API HEALTH CHECK")
    print("=" * 60)

    api_key = ""

    try:

        config, settings, api_key = load()

        print("[PASS] API key configured")
        print("[PASS] Model configuration loaded")

        print(
            f"\nPrimary model: "
            f"{config['primary_model']}"
        )

        print("\nFallback models:")

        for model in config.get(
            "fallback_models", []
        ):

            print(f"  - {model}")

        print(
            f"\nMaximum attempts per model: "
            f"{config['retry']['max_attempts']}"
        )

        print(
            "\n[INFO] Testing structured "
            "JSON generation..."
        )

        start = time.perf_counter()

        answer, successful_model = health_check(
            api_key,
            config
        )

        elapsed = time.perf_counter() - start

        print("\n" + "=" * 60)
        print("HEALTH CHECK RESULTS")
        print("=" * 60)

        print("[PASS] API authentication")
        print("[PASS] Content generation")
        print("[PASS] Structured JSON validation")

        print(
            f"\nSuccessful model: "
            f"{successful_model}"
        )

        print(
            f"Total elapsed time: "
            f"{elapsed:.2f} seconds"
        )

        print("\nGemini response:")

        print(
            answer.replace(
                api_key,
                "[REDACTED]"
            )
        )

        print("\nSTATUS: WORKING")
        print("=" * 60)

        return 0

    except KeyboardInterrupt:

        print("\n[INFO] Health check cancelled.")

        return 130

    except Exception as exc:

        message = str(exc)

        if api_key:

            message = message.replace(
                api_key,
                "[REDACTED]"
            )

        print(
            f"\n[FAIL] "
            f"{type(exc).__name__}: {message}"
        )

        print("\nSTATUS: CHECK FAILED")
        print("=" * 60)

        return 1


if __name__ == "__main__":

    sys.exit(main())