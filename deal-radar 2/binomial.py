"""Cox-Ross-Rubinstein binomial price for a call or a put.

The tree is the standard CRR tree:

    dt = years / steps
    up = exp(volatility * sqrt(dt))
    down = 1 / up
    risk-neutral probability = (exp((rate - dividend) * dt) - down) / (up - down)

Each earlier node is the discounted expected value of the two later nodes.
A European contract uses that continuation value. An American contract uses
the larger of the continuation value and the exercise value at that node.

Black-Scholes is the continuous-time European limit of this tree. It has no
early-exercise decision. This module does not change that formula, and it
does not estimate whether an acquisition closes. Invalid inputs return None.
"""
import math

import black_scholes

MAX_STEPS = 2000
ASSUMPTIONS = (
    "Cox-Ross-Rubinstein tree with a constant risk-free rate and a constant dividend yield.",
    "The dividend yield defaults to 0. The up move is exp(volatility * sqrt(dt)) and the down move is its reciprocal.",
    "The risk-neutral probability is not an acquisition probability.",
    "European exercise keeps the discounted expected value. American exercise also allows the intrinsic value at each node.",
    "Black-Scholes remains the European continuous-time price. A short tree is a discrete approximation, not a second opinion about the deal.",
)


def price(spot, strike, years, rate, volatility, kind="call", steps=100, exercise="european", dividend=0.0):
    """One CRR price. steps is the number of time steps, capped at MAX_STEPS."""
    spot = black_scholes._number(spot)
    strike = black_scholes._number(strike)
    years = black_scholes._number(years)
    rate = black_scholes._number(rate)
    volatility = black_scholes._number(volatility)
    dividend = 0.0 if black_scholes._number(dividend) is None else black_scholes._number(dividend)
    if kind not in ("call", "put") or exercise not in ("european", "american"):
        return None
    if isinstance(steps, bool):
        return None
    if isinstance(steps, float):
        if not steps.is_integer():
            return None
        steps = int(steps)
    else:
        try:
            steps = int(steps)
        except (TypeError, ValueError):
            return None
    if None in (spot, strike, years, rate, volatility):
        return None
    if spot <= 0 or strike <= 0 or years < 0 or volatility < 0 or steps < 1 or steps > MAX_STEPS:
        return None
    if years == 0 or volatility == 0:
        call = max(spot - strike * math.exp(-rate * years), 0.0)
        put = max(strike * math.exp(-rate * years) - spot, 0.0)
        value = call if kind == "call" else put
        return _pack(value, steps, exercise, kind, None, None, None, True)
    dt = years / float(steps)
    up = math.exp(volatility * math.sqrt(dt))
    down = 1.0 / up
    growth = math.exp((rate - dividend) * dt)
    span = up - down
    if span == 0:
        return None
    prob = (growth - down) / span
    if not 0.0 <= prob <= 1.0:
        return None
    discount = math.exp(-rate * dt)
    values = []
    for ups in range(steps + 1):
        level = spot * (up ** ups) * (down ** (steps - ups))
        values.append(_intrinsic(kind, level, strike))
    for step in range(steps - 1, -1, -1):
        rolled = []
        for ups in range(step + 1):
            held = discount * (prob * values[ups + 1] + (1.0 - prob) * values[ups])
            if exercise == "american":
                level = spot * (up ** ups) * (down ** (step - ups))
                held = max(held, _intrinsic(kind, level, strike))
            rolled.append(held)
        values = rolled
    return _pack(values[0], steps, exercise, kind, up, down, prob, False)


def _intrinsic(kind, level, strike):
    if kind == "call":
        return max(level - strike, 0.0)
    return max(strike - level, 0.0)


def _pack(value, steps, exercise, kind, up, down, prob, immediate):
    return {
        "value": value,
        "steps": steps,
        "exercise": exercise,
        "kind": kind,
        "up": up,
        "down": down,
        "risk_neutral_probability": prob,
        "immediate": immediate,
        "max_steps": MAX_STEPS,
        "assumptions": ASSUMPTIONS,
    }
