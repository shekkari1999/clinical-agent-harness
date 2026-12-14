"""The models we can run, with prices in $ per 1M tokens (OpenAI's standard prices, checked 2026-12-13)."""

MODELS = {
    "gpt-4.1": {"input": 2.00, "cached": 0.50, "written": 0, "output": 8.00},
    "gpt-6.2-sol": {"input": 2.00, "cached": 0.10, "written": 2.50, "output": 10.00},
    "gpt-6.1-terra": {"input": 1.00, "cached": 0.05, "written": 1.25, "output": 5.00},
    "gpt-6-luna": {"input": 0.10, "cached": 0.01, "written": 0.125, "output": 0.50},
}


def settings(model, thinking=False):
    """Every model runs at temperature 0 without thinking, so that only the model differs. The newer models
    reject a temperature while thinking, and gpt-6.2-sol cannot turn thinking off."""
    if thinking:
        return {}  # the model's default level
    return {"temperature": 0} if model == "gpt-4.1" else {"temperature": 0, "reasoning": {"effort": "none"}}


def cost(tokens, model):
    """`written` is what was saved to the prompt cache. Runs from before we recorded it used none."""
    price, written = MODELS[model], tokens.get("written", 0)
    new = tokens["input"] - tokens["cached"] - written
    parts = {"input": new, "cached": tokens["cached"], "written": written, "output": tokens["output"]}
    return sum(count * price[kind] for kind, count in parts.items()) / 1e6
