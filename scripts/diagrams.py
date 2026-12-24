"""Draw the documentation diagrams as plain SVG.

Writes ``docs/architecture/system-design.svg`` (how the services fit together)
and ``docs/images/how-it-works.svg`` (a strategy's path from idea to paper
trading). Layout lives in code so boxes and arrows line up; the icons are
simple stroke drawings on a 24-unit grid, drawn here rather than copied from a
set. Run ``make diagrams`` after any architecture change.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FONT = '-apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif'
INK = "#0f172a"
MUTED = "#64748b"
LINE = "#e2e8f0"


@dataclass(frozen=True)
class Tone:
    accent: str
    tint: str
    border: str


TRADING = Tone("#e11d48", "#fff1f2", "#fecdd3")
LIFECYCLE = Tone("#059669", "#ecfdf5", "#a7f3d0")
AI = Tone("#2563eb", "#eff6ff", "#bfdbfe")
EDGE = Tone("#475569", "#f8fafc", "#cbd5e1")
BUS = Tone("#7c3aed", "#f5f3ff", "#ddd6fe")
SHARED = Tone("#0891b2", "#ecfeff", "#a5f3fc")
HUMAN = Tone("#d97706", "#fffbeb", "#fcd34d")

# Each icon is SVG markup on a 24x24 grid, stroked by the caller.
ICONS: dict[str, str] = {
    "user": '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7"/>',
    "monitor": '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
    "hub": '<circle cx="12" cy="12" r="3"/><path d="M12 3v6M12 15v6M3 12h6M15 12h6"/>',
    "terminal": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 9l3 3-3 3M12 15h5"/>',
    "globe": '<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>',
    "candles": '<path d="M7 3v4M7 15v6M17 3v8M17 17v4"/><rect x="5" y="7" width="4" height="8" rx="1"/>'
    '<rect x="15" y="11" width="4" height="6" rx="1"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "shield": '<path d="M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
    "swap": '<path d="M4 8h14l-3-3M20 16H6l3 3"/>',
    "wallet": '<rect x="3" y="6" width="18" height="14" rx="2"/><path d="M3 10h18M15 15h3"/>',
    "list": '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/>',
    "rewind": '<path d="M3.5 12a8.5 8.5 0 1 0 2.6-6.1"/><path d="M3 4v5h5M12 8v4l3 2"/>',
    "bars": '<path d="M5 20v-8M11 20V5M17 20v-5M3 20h18"/>',
    "stairs": '<path d="M3 20h5v-5h5v-5h5V5h3"/>',
    "check": '<circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/>',
    "chat": '<path d="M4 5h16v11H10l-6 4z"/><path d="M8 9.5h8M8 12.5h5"/>',
    "sparkle": '<path d="M12 3l2.2 6.8L21 12l-6.8 2.2L12 21l-2.2-6.8L3 12l6.8-2.2z"/>',
    "radar": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4.5"/><path d="M12 12l6-6"/>',
    "search": '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.5-4.5"/>',
    "chip": '<rect x="6" y="6" width="12" height="12" rx="2"/>'
    '<path d="M9.5 2v4M14.5 2v4M9.5 18v4M14.5 18v4M2 9.5h4M2 14.5h4M18 9.5h4M18 14.5h4"/>',
    "layers": '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5"/>',
    "db": '<ellipse cx="12" cy="6" rx="8" ry="3"/>'
    '<path d="M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    "bolt": '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
    "scroll": '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 8h6M9 12h6M9 16h3"/>',
    "bell": '<path d="M6 16v-5a6 6 0 0 1 12 0v5l2 2H4z"/><path d="M10 21h4"/>',
    "pulse": '<path d="M3 12h4l3-7 4 14 3-7h4"/>',
    "waves": '<path d="M3 9c3-3 6 3 9 0s6 3 9 0M3 15c3-3 6 3 9 0s6 3 9 0"/>',
    "pencil": '<path d="M4 20l4-1L19 8l-3-3L5 16z"/><path d="M14 7l3 3"/>',
    "play": '<circle cx="12" cy="12" r="9"/><path d="M10 8l6 4-6 4z"/>',
    "lock": '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    "usercheck": '<circle cx="9" cy="8" r="4"/><path d="M2 21c0-4 3-6.5 7-6.5M15 17l2 2 4-4"/>',
}


class Canvas:
    """Collects SVG elements; every helper appends and returns nothing."""

    def __init__(self, width: int, height: int, title: str, desc: str) -> None:
        self.width = width
        self.height = height
        self.parts: list[str] = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" '
            f'height="{height}" role="img" aria-labelledby="t d" font-family=\'{FONT}\'>',
            f'<title id="t">{escape(title)}</title><desc id="d">{escape(desc)}</desc>',
            "<defs>" + "".join(self._marker(name, color) for name, color in _MARKERS) + "</defs>",
            f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="20" fill="#ffffff" stroke="{LINE}"/>',
        ]

    @staticmethod
    def _marker(name: str, color: str) -> str:
        return (
            f'<marker id="m-{name}" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" '
            f'orient="auto-start-reverse"><path d="M1 1.5L9 5L1 8.5z" fill="{color}"/></marker>'
        )

    def add(self, markup: str) -> None:
        self.parts.append(markup)

    def text(
        self,
        x: float,
        y: float,
        value: str,
        *,
        size: float = 13,
        color: str = MUTED,
        weight: int = 400,
        anchor: str = "start",
        halo: bool = False,
    ) -> None:
        outline = ' paint-order="stroke" stroke="#ffffff" stroke-width="4" stroke-linejoin="round"' if halo else ""
        self.add(
            f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" font-weight="{weight}" '
            f'text-anchor="{anchor}"{outline}>{escape(value)}</text>'
        )

    def icon(self, name: str, cx: float, cy: float, size: float, color: str, stroke: float = 2.0) -> None:
        scale = size / 24
        self.add(
            f'<g transform="translate({cx - size / 2} {cy - size / 2}) scale({scale:.4f})" fill="none" '
            f'stroke="{color}" stroke-width="{stroke / scale * scale:.2f}" stroke-linecap="round" '
            f'stroke-linejoin="round">{ICONS[name]}</g>'
        )

    def badge(self, x: float, y: float, size: float, name: str, tone: Tone) -> None:
        self.add(f'<rect x="{x}" y="{y}" width="{size}" height="{size}" rx="{size * 0.28:.1f}" fill="{tone.tint}"/>')
        self.icon(name, x + size / 2, y + size / 2, size * 0.56, tone.accent)

    def arrow(self, points: list[tuple[float, float]], kind: str = "sync") -> None:
        color, dash, width = _EDGE_STYLE[kind]
        d = "M" + " L".join(f"{px} {py}" for px, py in points)
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(
            f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}"{dash_attr} '
            f'stroke-linecap="round" stroke-linejoin="round" marker-end="url(#m-{kind})"/>'
        )

    def render(self) -> str:
        return "\n".join([*self.parts, "</svg>"]) + "\n"


_MARKERS = (("sync", EDGE.accent), ("event", BUS.accent), ("read", AI.accent), ("flow", "#94a3b8"))
_EDGE_STYLE: dict[str, tuple[str, str, float]] = {
    "sync": (EDGE.accent, "", 1.8),
    "event": (BUS.accent, "7 5", 1.8),
    "read": (AI.accent, "1.5 5", 2.4),
    "flow": ("#94a3b8", "", 2.2),
}


@dataclass(frozen=True)
class Node:
    x: float
    y: float
    w: float
    h: float

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def bottom(self) -> float:
        return self.y + self.h


def node(
    c: Canvas,
    box: Node,
    icon: str,
    title: str,
    subs: tuple[str, ...] = (),
    *,
    tone: Tone,
    port: str = "",
    kind: str = "plain",
) -> None:
    """A white card with an icon badge, a title and up to two short lines."""
    fill, stroke, width, dash = "#ffffff", tone.border, 1.4, ""
    if kind == "critical":
        stroke, width = TRADING.accent, 2.4
    elif kind == "human":
        fill, stroke, width, tone = HUMAN.tint, HUMAN.accent, 2.0, HUMAN
    elif kind == "outside":
        stroke, dash = "#94a3b8", ' stroke-dasharray="5 4"'
    c.add(
        f'<rect x="{box.x}" y="{box.y}" width="{box.w}" height="{box.h}" rx="12" fill="{fill}" '
        f'stroke="{stroke}" stroke-width="{width}"{dash}/>'
    )
    badge = 36
    top = box.y + (box.h - badge) / 2 if box.h <= 72 else box.y + 12
    c.badge(box.x + 12, top, badge, icon, tone)
    tx = box.x + 60
    lines = len(subs)
    ty = top + (13 if lines else 23) + (0 if lines < 2 else -6)
    port_markup = f'<tspan font-size="12.5" font-weight="400" fill="{MUTED}">  {escape(port)}</tspan>' if port else ""
    c.add(
        f'<text x="{tx}" y="{ty + 4}" font-size="16" font-weight="650" fill="{INK}">{escape(title)}{port_markup}</text>'
    )
    for i, sub in enumerate(subs):
        c.text(tx, ty + 23 + i * 17, sub, size=13)


def lane(c: Canvas, x: float, y: float, w: float, h: float, number: int, title: str, sub: str, tone: Tone) -> None:
    c.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="18" fill="{tone.tint}" stroke="{tone.border}"/>')
    c.add(f'<circle cx="{x + 30}" cy="{y + 32}" r="14" fill="{tone.accent}"/>')
    c.text(x + 30, y + 37, str(number), size=14, color="#ffffff", weight=700, anchor="middle")
    c.text(x + 54, y + 31, title, size=17.5, color=INK, weight=700)
    c.text(x + 54, y + 50, sub, size=13)


def label(c: Canvas, x: float, y: float, value: str, kind: str) -> None:
    c.text(x, y, value, size=12.5, color=_EDGE_STYLE[kind][0], weight=500, halo=True)


def chip(c: Canvas, x: float, y: float, w: float, value: str, tone: Tone) -> None:
    c.add(f'<rect x="{x}" y="{y}" width="{w}" height="24" rx="12" fill="{tone.tint}" stroke="{tone.border}"/>')
    c.text(x + w / 2, y + 16.5, value, size=12, color=INK, weight=500, anchor="middle")


def pill(c: Canvas, cx: float, cy: float, value: str, w: float) -> None:
    c.add(
        f'<rect x="{cx - w / 2}" y="{cy - 12}" width="{w}" height="24" rx="12" fill="#ffffff" stroke="{EDGE.border}"/>'
    )
    c.text(cx, cy + 4.5, value, size=12.5, color=EDGE.accent, weight=500, anchor="middle")


# ----------------------------------------------------------------- system map

LANE_Y = 236
LANE_H = 548
LANE_W = 392
LANES_X = (32, 444, 856)
STEP = 80
NODE_H = 56


def _lane_nodes(x: float, count: int) -> list[Node]:
    return [Node(x + 16, LANE_Y + 72 + i * STEP, LANE_W - 32, NODE_H) for i in range(count)]


def _chain(c: Canvas, nodes: list[Node], links: list[tuple[str, str]]) -> None:
    for upper, lower, (kind, text) in zip(nodes, nodes[1:], links, strict=False):
        c.arrow([(upper.cx, upper.bottom + 2), (upper.cx, lower.y - 3)], kind)
        if text:
            label(c, upper.cx + 12, upper.bottom + 16, text, kind)


def _top_row(c: Canvas) -> Node:
    you = Node(32, 104, 184, 64)
    dash = Node(256, 104, 296, 64)
    gate = Node(592, 104, 352, 64)
    term = Node(984, 104, 264, 64)
    node(c, you, "user", "You", ("one operator",), tone=HUMAN, kind="human")
    node(c, dash, "monitor", "Dashboard", ("React · English and Turkish",), tone=EDGE, port=":3000")
    node(c, gate, "hub", "API gateway", ("the dashboard's only backend",), tone=EDGE, port=":8016")
    node(c, term, "terminal", "Terminal", ("uv run advisor ask · chat",), tone=EDGE, kind="outside")
    c.arrow([(you.x + you.w + 2, you.y + 32), (dash.x - 3, dash.y + 32)])
    c.arrow([(dash.x + dash.w + 2, dash.y + 32), (gate.x - 3, gate.y + 32)])
    return gate


def _fan_out(c: Canvas, gate: Node) -> None:
    centres = [x + LANE_W / 2 for x in LANES_X]
    bus_y = 204
    c.add(f'<path d="M{gate.cx} {gate.bottom} L{gate.cx} {bus_y}" stroke="{EDGE.accent}" stroke-width="1.8"/>')
    c.add(
        f'<path d="M{centres[0]} {bus_y} L{centres[2]} {bus_y}" stroke="{EDGE.accent}" stroke-width="1.8" fill="none"/>'
    )
    for cx in centres:
        c.arrow([(cx, bus_y), (cx, LANE_Y - 3)])
    pill(c, centres[0] + 96, bus_y, "kill switch · close a position", 214)
    pill(c, centres[1] - 78, bus_y, "create · backtest · approve", 196)
    pill(c, centres[2] - 40, bus_y, "analyses · drafts · Advisor", 196)
    c.arrow([(1216, 170), (1216, LANE_Y - 3)])


def _trading_lane(c: Canvas) -> list[Node]:
    x = LANES_X[0]
    lane(c, x, LANE_Y, LANE_W, LANE_H, 1, "Paper trading", "every order passes the risk gate", TRADING)
    nodes = _lane_nodes(x, 6)
    specs = (
        ("globe", "Exchanges", ("public market data only",), "", "outside"),
        ("candles", "market-data-svc", ("candles · funding · open interest",), ":8001", "plain"),
        ("clock", "strategy-runner-svc", ("runs what you approved, bar by bar",), ":8022", "plain"),
        ("shield", "risk-engine-svc", ("checks every intent · fails closed",), ":8006", "critical"),
        ("swap", "paper-execution-svc", ("simulated fills, fees and slippage",), ":8008", "plain"),
        ("wallet", "portfolio-state-svc", ("positions · balance · stop watchdog",), ":8017", "plain"),
    )
    for box, (icon, title, subs, port, kind) in zip(nodes, specs, strict=True):
        node(c, box, icon, title, subs, tone=TRADING, port=port, kind=kind)
    _chain(
        c,
        nodes,
        [("sync", ""), ("event", "candle closed"), ("sync", "every intent"), ("event", "approved"), ("event", "fills")],
    )
    return nodes


def _lifecycle_lane(c: Canvas, runner: Node) -> None:
    x = LANES_X[1]
    lane(c, x, LANE_Y, LANE_W, LANE_H, 2, "Strategy lifecycle", "a strategy earns its way to paper", LIFECYCLE)
    nodes = _lane_nodes(x, 5)
    specs = (
        ("list", "strategy-registry-svc", ("definitions, fixed once past proposed",), ":8012", "plain"),
        ("rewind", "backtest-engine-svc", ("replays history, no lookahead",), ":8013", "plain"),
        ("bars", "evaluation-svc", ("Sharpe · PSR · DSR · drawdown",), ":8009", "plain"),
        ("stairs", "promotion-svc", ("one stage at a time, gates first",), ":8011", "plain"),
        ("usercheck", "You approve", ("with a note, or skip the gates",), "", "human"),
    )
    for box, (icon, title, subs, port, kind) in zip(nodes, specs, strict=True):
        node(c, box, icon, title, subs, tone=LIFECYCLE, port=port, kind=kind)
    _chain(c, nodes, [("sync", "run"), ("sync", "trades"), ("sync", "metrics"), ("sync", "")])
    approve = nodes[-1]
    mid = approve.y + approve.h / 2
    c.arrow(
        [
            (approve.x - 2, mid),
            (x - 10, mid),
            (x - 10, runner.y + runner.h / 2),
            (runner.x + runner.w + 3, runner.y + 28),
        ],
        "sync",
    )
    note_y = approve.bottom + 26
    c.text(x + 24, note_y, "Approved strategies go to strategy-runner-svc,", size=12.5)
    c.text(x + 24, note_y + 17, "which trades them with the backtest's own code.", size=12.5)


def _ai_lane(c: Canvas) -> None:
    x = LANES_X[2]
    lane(c, x, LANE_Y, LANE_W, LANE_H, 3, "AI layer", "reads and advises · never trades", AI)
    inner = x + 16
    width = LANE_W - 32
    advisor = Node(inner, LANE_Y + 72, width, 148)
    node(c, advisor, "chat", "advisor-agent", ("answers questions with its sources",), tone=AI, port=":8021")
    steps = (("guard", 48), ("route", 48), ("retrieve", 70), ("answer", 58), ("guard", 48))
    cx = advisor.x + 14
    chips_y = advisor.y + 72
    for i, (name, w) in enumerate(steps):
        chip(c, cx, chips_y, w, name, TRADING if name == "guard" else AI)
        if i < len(steps) - 1:
            c.arrow([(cx + w + 1, chips_y + 12), (cx + w + 9, chips_y + 12)], "flow")
        cx += w + 12
    c.text(advisor.x + 14, advisor.y + 128, "viewer token · GET only · a trace and cost per answer", size=12.5)
    research = Node(inner, advisor.bottom + 22, width, NODE_H)
    node(c, research, "sparkle", "llm-research-svc", ("analyses · news · strategy drafts",), tone=AI, port=":8020")
    narrative = Node(inner, research.bottom + 22, width, NODE_H)
    node(c, narrative, "radar", "narrative-svc", ("narratives · flows · opportunities",), tone=AI, port=":8080")
    half = (width - 12) / 2
    rag = Node(inner, narrative.bottom + 22, half, NODE_H)
    llm = Node(inner + half + 12, narrative.bottom + 22, half, NODE_H)
    node(c, rag, "search", "platform-rag", ("retrieval index",), tone=AI)
    node(c, llm, "chip", "platform-llm", ("one LLM client",), tone=AI)
    sources = Node(inner, rag.bottom + 22, width, NODE_H)
    node(c, sources, "layers", "AI sources", ("Ollama · Claude / Codex CLI · your APIs",), tone=AI, kind="outside")
    c.arrow([(llm.cx, llm.bottom + 2), (llm.cx, sources.y - 3)])
    registry_mid = LANE_Y + 72 + NODE_H / 2
    c.arrow([(advisor.x - 2, registry_mid), (LANES_X[1] + LANE_W - 16 + 3, registry_mid)], "read")


def _boundary(c: Canvas) -> None:
    x = (LANES_X[1] + LANE_W + LANES_X[2]) / 2
    c.add(
        f'<path d="M{x} {LANE_Y + 90} L{x} {LANE_Y + LANE_H - 10}" stroke="{TRADING.accent}" stroke-width="2" '
        'stroke-dasharray="8 6"/>'
    )
    c.add(f'<circle cx="{x}" cy="{LANE_Y + 300}" r="17" fill="#ffffff" stroke="{TRADING.accent}" stroke-width="2"/>')
    c.icon("lock", x, LANE_Y + 300, 18, TRADING.accent)


def _bus(c: Canvas) -> None:
    y = LANE_Y + LANE_H + 30
    c.add(f'<rect x="32" y="{y}" width="1216" height="62" rx="16" fill="{BUS.tint}" stroke="{BUS.border}"/>')
    c.badge(46, y + 13, 36, "waves", BUS)
    c.text(94, y + 28, "NATS JetStream", size=16, color=INK, weight=650)
    c.text(94, y + 46, "the event bus · a change and its event are saved together (outbox)", size=13)
    chips = (("candles", 84), ("intents", 78), ("orders · fills", 112), ("positions", 90), ("promotions", 100))
    cx = 1248 - 16 - sum(w for _, w in chips) - 8 * (len(chips) - 1)
    for name, w in chips:
        chip(c, cx, y + 19, w, name, BUS)
        cx += w + 8
    for lane_x in LANES_X:
        centre = lane_x + LANE_W / 2
        c.arrow([(centre, LANE_Y + LANE_H + 2), (centre, y - 3)], "event")
    c.text(
        LANES_X[2] + LANE_W / 2 - 12,
        LANE_Y + LANE_H + 19,
        "research signals, never read by execution",
        size=12.5,
        color=BUS.accent,
        weight=500,
        anchor="end",
        halo=True,
    )


def _shared(c: Canvas) -> None:
    y = LANE_Y + LANE_H + 30 + 62 + 26
    w = (1216 - 4 * 16) / 5
    specs = (
        ("db", "PostgreSQL 16", ("TimescaleDB · pgvector",)),
        ("bolt", "Redis", ("risk fast path · dedupe",)),
        ("scroll", "audit-svc", ("append-only record",)),
        ("bell", "notification-svc", ("kill switch · alerts",)),
        ("pulse", "Observability", ("metrics · logs · traces",)),
    )
    for i, (icon, title, subs) in enumerate(specs):
        node(c, Node(32 + i * (w + 16), y, w, 60), icon, title, subs, tone=SHARED)


def _legend(c: Canvas) -> None:
    y = 1038
    c.arrow([(32, y), (78, y)], "sync")
    c.text(88, y + 4.5, "request")
    c.arrow([(170, y), (216, y)], "event")
    c.text(226, y + 4.5, "event")
    c.arrow([(296, y), (342, y)], "read")
    c.text(352, y + 4.5, "read-only call")
    items = (
        (468, "#ffffff", TRADING.accent, "", "fail-closed gate"),
        (610, HUMAN.tint, HUMAN.accent, "", "a person decides"),
        (762, "#ffffff", "#94a3b8", ' stroke-dasharray="5 4"', "outside the platform"),
    )
    for x, fill, stroke, dash, text in items:
        c.add(
            f'<rect x="{x}" y="{y - 9}" width="30" height="18" rx="5" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="2"{dash}/>'
        )
        c.text(x + 38, y + 4.5, text)
    c.add(f'<circle cx="{940}" cy="{y}" r="11" fill="#ffffff" stroke="{TRADING.accent}" stroke-width="2"/>')
    c.icon("lock", 940, y, 12, TRADING.accent)
    c.text(958, y + 4.5, "advisory boundary")
    c.text(
        32,
        y + 34,
        "The advisory boundary: AI output reaches trading only as rules a person adds. "
        "Ports are base ports (PORT_OFFSET shifts them all). Event subjects: platform_events.subjects.",
        size=12.5,
    )


def system_design() -> str:
    c = Canvas(
        1280,
        1090,
        "agentic-trading-platform: system design",
        "The operator works through the dashboard and the API gateway. Three lanes sit below: paper trading, where "
        "every intent passes the risk gate; the strategy lifecycle, where a strategy earns its way to paper through "
        "backtests, gates and a person's approval; and the advisory AI layer, which reads but never trades. Every "
        "state change becomes an event on NATS JetStream; PostgreSQL, Redis, audit, notifications and observability "
        "are shared.",
    )
    c.text(32, 54, "How the platform fits together", size=27, color=INK, weight=750)
    c.text(32, 80, "Crypto only · paper only · AI reads and advises, it never places an order", size=14.5)
    gate = _top_row(c)
    _fan_out(c, gate)
    trading = _trading_lane(c)
    _lifecycle_lane(c, trading[2])
    _ai_lane(c)
    _boundary(c)
    _bus(c)
    _shared(c)
    _legend(c)
    return c.render()


# -------------------------------------------------------------- how it works

STEPS = (
    ("pencil", "Describe it", ("Write the idea in your own", "words, or pick a family", "and its parameters."), AI),
    ("rewind", "Backtest it", ("Replay it on stored candles", "with fees and slippage,", "with no lookahead."), AI),
    (
        "bars",
        "Pass the gates",
        ("Sharpe, PSR, DSR, drawdown,", "win rate, profit factor,", "checked on the server."),
        LIFECYCLE,
    ),
    ("usercheck", "Approve it", ("You approve with a note,", "or skip the gates", "(still on paper)."), HUMAN),
    (
        "play",
        "Watch it trade",
        ("It trades on paper, one", "decision per closed bar,", "through the risk gate."),
        LIFECYCLE,
    ),
)


def _band(c: Canvas, x: float, icon: str, title: str, lines: tuple[str, ...], tone: Tone) -> None:
    c.add(f'<rect x="{x}" y="330" width="556" height="118" rx="16" fill="{tone.tint}" stroke="{tone.border}"/>')
    c.badge(x + 18, 348, 40, icon, tone)
    c.text(x + 72, 372, title, size=16.5, color=INK, weight=700)
    for i, line in enumerate(lines):
        c.text(x + 72, 396 + i * 19, line, size=13.5)


def how_it_works() -> str:
    c = Canvas(
        1200,
        480,
        "From idea to paper trading",
        "Five steps: describe a strategy, backtest it, pass the promotion gates, approve it, and watch it trade on "
        "paper through the risk gate. AI helps at every step but never places an order; paper-only trading, a "
        "fail-closed risk gate, a kill switch and an audit trail cannot be turned off.",
    )
    c.text(32, 52, "From idea to paper trading", size=25, color=INK, weight=750)
    c.text(32, 78, "Five steps, all from the dashboard. Nothing touches real money.", size=14.5)
    w, gap = 208.0, 24.0
    for i, (icon, title, lines, tone) in enumerate(STEPS):
        x = 32 + i * (w + gap)
        c.add(
            f'<rect x="{x}" y="104" width="{w}" height="198" rx="16" fill="#ffffff" stroke="{LINE}" stroke-width="1.4"/>'
        )
        c.text(x + 18, 130, f"{i + 1}", size=13, color=tone.accent, weight=700)
        c.add(f'<circle cx="{x + w / 2}" cy="160" r="30" fill="{tone.tint}" stroke="{tone.border}"/>')
        c.icon(icon, x + w / 2, 160, 28, tone.accent, 2.2)
        c.text(x + w / 2, 220, title, size=16.5, color=INK, weight=700, anchor="middle")
        for j, line in enumerate(lines):
            c.text(x + w / 2, 244 + j * 18, line, size=13, anchor="middle")
        if i < len(STEPS) - 1:
            c.arrow([(x + w + 5, 203), (x + w + gap - 4, 203)], "flow")
    _band(
        c,
        32,
        "sparkle",
        "AI helps at every step",
        (
            "It drafts rules from your description, analyses charts, news,",
            "squeezes and narratives, and answers questions about the platform.",
            "You pick its source and model per job. It never places an order.",
        ),
        AI,
    )
    _band(
        c,
        612,
        "shield",
        "Guard rails you cannot turn off",
        (
            "Paper only: the code cannot even express a live order.",
            "Every order passes a risk gate that fails closed, a kill switch",
            "stops all trading at once, and every change is audited.",
        ),
        TRADING,
    )
    return c.render()


OUTPUTS = {
    "docs/architecture/system-design.svg": system_design,
    "docs/images/how-it-works.svg": how_it_works,
}


def main() -> int:
    for relative, build in OUTPUTS.items():
        path = ROOT / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(build(), encoding="utf-8")
        sys.stdout.write(f"wrote {relative}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
