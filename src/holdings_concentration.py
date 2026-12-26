"""Concentration at displayed precision for verified stock closes and hypothetical values."""
from decimal import Decimal, localcontext


def stock_values(positions):
    with localcontext() as precision:
        precision.prec = 128
        return {r["ticker"]: Decimal(str(r["shares"])) * Decimal(str(r["close"])) for r in positions}


def stock_exposure(values, keys):
    """Total the selected stocks before calculating the fraction of the complete basket."""
    with localcontext() as precision:
        precision.prec = 128
        amount = sum((values[key] for key in keys), Decimal(0))
        return amount, amount * 100 / sum(values.values())


def stock_weights(result):
    """Compute display weights from the same decimal inputs as review limits. Never rescale a subset."""
    if not result["totals"]["value"]:
        return {}
    values = stock_values(result["positions"])
    with localcontext() as precision:
        precision.prec = 128
        total = sum(values.values())
        return {key: value * 100 / total for key, value in values.items()}


def leading_weight(values, count):
    ranked = sorted(values, key=values.get, reverse=True)
    threshold = values[ranked[count - 1]]
    higher = [key for key in ranked if values[key] > threshold]
    tied = [key for key in ranked if values[key] == threshold]
    slots = count - len(higher)
    if len(tied) > slots:
        names = higher + ([f"{slots} of {', '.join(tied)} (tied)"] if threshold else [])
    else:
        names = [key for key in ranked[:count] if values[key]]
    _, weight = stock_exposure(values, ranked[:count])
    return " + ".join(names), Decimal(f"{weight:.2f}")
