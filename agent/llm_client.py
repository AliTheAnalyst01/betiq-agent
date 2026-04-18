"""
LLM Client — OpenAI-compatible wrapper around Ollama.
Swap model by changing MODEL_NAME env var. No other code changes needed.
"""
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from config_loader import CFG as _cfg
from openai import OpenAI  # openai lib works with any OpenAI-compat endpoint
from loguru import logger

_llm_cfg = _cfg["llm"]

# Single shared client (thread-safe in openai>=1.x)
client = OpenAI(
    base_url=f"{os.getenv('OLLAMA_BASE_URL', _llm_cfg['ollama_base_url'])}/v1",
    api_key="ollama",  # Required by spec, ignored by Ollama
)

MODEL = os.getenv("MODEL_NAME", _llm_cfg["model"])
TEMPERATURE = _llm_cfg["temperature"]
MAX_TOKENS = _llm_cfg["max_tokens"]

SYSTEM_PROMPT = """You are a sports betting analyst AI. Your job is to:
1. Analyze game statistics, team form, head-to-head records, and market odds objectively.
2. Identify value bets where the true probability exceeds the implied odds probability.
3. Output structured JSON decisions — never deviate from the requested format.
4. Be conservative: when uncertain, recommend SKIP not BET.
5. Always include a confidence score (0-100) and your chain-of-thought reasoning.

You must NEVER recommend a bet if:
- Confidence is below the threshold
- The pattern has been blacklisted in punishment memory
- The stake would exceed the safety limit
"""


def reason(prompt: str, context: dict | None = None) -> str:
    """
    Send a prompt to Qwen via Ollama. Returns raw text response.
    context dict is serialized into the user message.
    """
    user_content = prompt
    if context:
        import json
        user_content = f"CONTEXT:\n{json.dumps(context, indent=2)}\n\nTASK:\n{prompt}"

    try:
        response = client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            temperature=TEMPERATURE,
            max_tokens=MAX_TOKENS,
        )
        result = response.choices[0].message.content
        logger.debug(f"LLM response ({len(result)} chars)")
        return result
    except Exception as e:
        logger.error(f"LLM call failed: {e}")
        raise


def chat(prompt: str) -> str:
    """Simple chat — send plain prompt, get plain text back (no JSON enforced)."""
    return reason(prompt)


def reason_json(prompt: str, context: dict | None = None) -> dict:
    """
    Like reason() but forces JSON output and parses it.
    Always append 'Respond ONLY with valid JSON.' to prompt.
    """
    import json, re

    json_prompt = prompt + "\n\nRespond ONLY with valid JSON. No markdown, no explanation."
    raw = reason(json_prompt, context)

    # Strip markdown code fences if model adds them anyway
    raw = re.sub(r"```(?:json)?", "", raw).strip().strip("`").strip()

    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        logger.warning(f"JSON parse failed, attempting extraction. Error: {e}")
        # Try to extract first {...} block
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            return json.loads(match.group())
        raise ValueError(f"Could not parse LLM JSON output: {raw[:200]}")
