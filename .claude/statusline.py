#!/usr/bin/env python3
"""Claude Code status line: workspace, model/effort, context, quota, cost, model mix and a usage heatmap."""
import json, os, sys, time, glob
from datetime import date, timedelta, datetime

HOME = os.path.expanduser("~/.claude")
CACHE = os.path.join(HOME, "statusline-usage.json")
CACHE_TTL = 300
DAYS = 42  # six weeks

# $ per 1M tokens: (input, output, cache write 5m, cache read). Matched by longest id prefix.
# Cache write/read are estimated (1.25x / 0.1x input) except where the price list states them.
PRICES = {
    "claude-fable-5": (10.0, 50.0, 12.5, 0.25),
    "claude-opus-5-5": (4.0, 20.0, 5.0, 0.20),
    "claude-opus-5": (5.0, 25.0, 6.25, 0.50),
    "claude-opus-4": (5.0, 25.0, 6.25, 0.50),
    "claude-sonnet-5": (2.0, 10.0, 2.5, 0.20),
    "claude-sonnet-4": (3.0, 15.0, 3.75, 0.30),
    "claude-haiku-5": (0.10, 0.50, 0.125, 0.01),
    "claude-haiku-4": (1.0, 5.0, 1.25, 0.10),
}
FALLBACK_PRICE = PRICES["claude-opus-5"]
SHORT = {"fable": "Fable", "opus": "Opus", "sonnet": "Sonnet", "haiku": "Haiku"}

R = "\033[0m"
DIM = "\033[2m"


def rgb(r, g, b):
    return f"\033[38;2;{r};{g};{b}m"


LEVELS = [rgb(60, 60, 60), rgb(14, 68, 41), rgb(0, 109, 50), rgb(38, 166, 65), rgb(57, 211, 83)]
MODEL_COLORS = {"Fable": rgb(220, 120, 220), "Opus": rgb(240, 150, 60), "Sonnet": rgb(80, 170, 240),
                "Haiku": rgb(90, 220, 170)}


def price_for(model):
    best = None
    for prefix in PRICES:
        if model.startswith(prefix) and (best is None or len(prefix) > len(best)):
            best = prefix
    return PRICES[best] if best else FALLBACK_PRICE


def short_model(model):
    for key, name in SHORT.items():
        if key in model:
            return name
    return model


def cost_of(model, tokens):
    p = price_for(model)
    return sum(t * pr for t, pr in zip(tokens, p)) / 1e6


def usage_by_day():
    """{day: {model: [input, output, cache_write, cache_read]}} for the last DAYS days."""
    try:
        if time.time() - os.path.getmtime(CACHE) < CACHE_TTL:
            return json.load(open(CACHE))
    except (OSError, ValueError):
        pass
    since = time.time() - (DAYS + 1) * 86400
    seen, totals = set(), {}
    for path in glob.glob(os.path.join(HOME, "projects", "**", "*.jsonl"), recursive=True):
        try:
            if os.path.getmtime(path) < since:
                continue
            with open(path, errors="ignore") as f:
                for line in f:
                    if '"usage"' not in line:
                        continue
                    try:
                        e = json.loads(line)
                        m = e.get("message") or {}
                        u = m.get("usage")
                        ts = e.get("timestamp")
                        model = m.get("model") or ""
                        if not u or not ts or not model.startswith("claude-"):
                            continue
                        key = (m.get("id"), e.get("requestId"))
                        if key != (None, None):
                            if key in seen:
                                continue
                            seen.add(key)
                        day = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().date().isoformat()
                        acc = totals.setdefault(day, {}).setdefault(model, [0, 0, 0, 0])
                        acc[0] += u.get("input_tokens") or 0
                        acc[1] += u.get("output_tokens") or 0
                        acc[2] += u.get("cache_creation_input_tokens") or 0
                        acc[3] += u.get("cache_read_input_tokens") or 0
                    except (ValueError, AttributeError):
                        continue
        except OSError:
            continue
    try:
        json.dump(totals, open(CACHE, "w"))
    except OSError:
        pass
    return totals


def day_cost(models):
    return sum(cost_of(m, t) for m, t in models.items())


def heatmap(usage):
    today = date.today()
    days = [(today - timedelta(days=i)).isoformat() for i in range(DAYS - 1, -1, -1)]
    # Cache reads are excluded so the colour reflects real work, not re-read context.
    vals = [sum(sum(t[:3]) for t in usage.get(d, {}).values()) for d in days]
    top = max(vals) or 1
    cells = []
    for v in vals:
        lvl = 0 if v == 0 else min(4, 1 + int(3.999 * v / top))
        cells.append(f"{LEVELS[lvl]}■{R}")
    return "".join(cells), vals[-1], top


def fmt(n):
    for unit, div in (("M", 1e6), ("k", 1e3)):
        if n >= div:
            return f"{n / div:.1f}{unit}"
    return str(int(n))


def bar(pct, width=10):
    pct = max(0, min(100, pct))
    filled = round(pct / 100 * width)
    color = rgb(57, 211, 83) if pct < 60 else rgb(240, 180, 40) if pct < 85 else rgb(240, 70, 70)
    return f"{color}{'█' * filled}{DIM}{'░' * (width - filled)}{R}"


def reset_in(ts):
    secs = int(ts - time.time())
    if secs <= 0:
        return "now"
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    return f"{d}d{h}h" if d else f"{h}h{m:02d}m" if h else f"{m}m"


def model_mix(usage, days=7):
    """Cost share per model family over the last `days` days, e.g. 'Opus 72% · Sonnet 28%'."""
    today = date.today()
    per_family = {}
    for i in range(days):
        for model, tokens in usage.get((today - timedelta(days=i)).isoformat(), {}).items():
            fam = short_model(model)
            per_family[fam] = per_family.get(fam, 0) + cost_of(model, tokens)
    total = sum(per_family.values())
    if total <= 0:
        return None
    parts = []
    for fam, c in sorted(per_family.items(), key=lambda kv: -kv[1]):
        pct = round(100 * c / total)
        if pct:
            parts.append(f"{MODEL_COLORS.get(fam, '')}{fam} {pct}%{R}")
    return " · ".join(parts)


def main():
    try:
        d = json.load(sys.stdin)
    except ValueError:
        d = {}
    ws = d.get("workspace") or {}
    cwd = ws.get("current_dir") or d.get("cwd") or ""
    project = ws.get("project_dir") or cwd
    model = (d.get("model") or {}).get("display_name", "?")
    effort = (d.get("effort") or {}).get("level")
    ctx = (d.get("context_window") or {}).get("used_percentage")
    cost = (d.get("cost") or {}).get("total_cost_usd")

    parts = []
    if cwd:
        label = os.path.basename(project.rstrip("/")) or project
        if cwd != project:
            label += "/" + os.path.relpath(cwd, project)
        parts.append(f"\033[1;33m{label}{R}")
    parts.append(f"\033[1;36m{model}{R}")
    if effort:
        parts.append(f"effort: \033[35m{effort}{R}")
    if (d.get("thinking") or {}).get("enabled"):
        parts.append("thinking")
    if ctx is not None:
        parts.append(f"ctx {bar(ctx, 8)} {ctx:.0f}%")
    if cost is not None:
        parts.append(f"session ${cost:.2f}")
    print(f" {DIM}|{R} ".join(parts))

    rl = d.get("rate_limits") or {}
    quota = []
    for key, label in (("five_hour", "5h"), ("seven_day", "7d")):
        w = rl.get(key)
        if w and w.get("used_percentage") is not None:
            p = w["used_percentage"]
            quota.append(f"{label} {bar(p)} {p:.0f}% {DIM}(reset {reset_in(w['resets_at'])}){R}")
    if quota:
        print(f" {DIM}|{R} ".join(quota))

    usage = usage_by_day()
    today = date.today()
    daily = day_cost(usage.get(today.isoformat(), {}))
    weekly = sum(day_cost(usage.get((today - timedelta(days=i)).isoformat(), {})) for i in range(7))
    line = [f"today ~${daily:.2f}", f"7d ~${weekly:.2f}"]
    mix = model_mix(usage)
    if mix:
        line.append(mix)
    print(f" {DIM}|{R} ".join(line))

    cells, today_tokens, top = heatmap(usage)
    print(f"{DIM}{DAYS}d{R} {cells} {DIM}today {fmt(today_tokens)} · peak {fmt(top)} tokens{R}")


main()
