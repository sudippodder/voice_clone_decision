"""Token usage calculation and cost estimation utility."""
from typing import Any

# Pricing per 1,000,000 tokens (USD): (prompt_cost, completion_cost)
MODEL_PRICING: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4-turbo": (10.00, 30.00),
    "gpt-4": (30.00, 60.00),
    "gpt-3.5-turbo": (0.50, 1.50),
    "o1": (15.00, 60.00),
    "o1-mini": (1.10, 4.40),
    "o3-mini": (1.10, 4.40),
    "grok-2-mini": (0.20, 1.00),
    "grok-3-mini": (0.20, 1.00),
    "grok-beta": (2.00, 10.00),
    "grok-2": (2.00, 10.00),
    "grok-3": (2.00, 10.00),
    "grok": (2.00, 10.00),
    "default": (0.50, 1.50),
}


def calculate_cost(prompt_tokens: int, completion_tokens: int, model: str) -> float:
    """Calculate estimated USD cost based on token counts and model name."""
    if not prompt_tokens and not completion_tokens:
        return 0.0

    m_lower = (model or "").lower()
    matched_rate = MODEL_PRICING["default"]
    for key, rate in MODEL_PRICING.items():
        if key != "default" and key in m_lower:
            matched_rate = rate
            break

    prompt_rate, completion_rate = matched_rate
    cost = (prompt_tokens * prompt_rate / 1_000_000.0) + (completion_tokens * completion_rate / 1_000_000.0)
    return round(cost, 6)
