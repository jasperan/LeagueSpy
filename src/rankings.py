"""Weekly power rankings renderer."""

from __future__ import annotations

import logging

from PIL import Image, ImageDraw

from src._render_helpers import fit_text, load_bold_font, load_regular_font
from src import _render_theme as theme
from src.champion_icons import download_icon

logger = logging.getLogger("leaguespy.rankings")

_BG_COLOR = theme.BACKGROUND
_TEXT_WHITE = theme.TEXT
_TEXT_GRAY = theme.MUTED
_GREEN = theme.POSITIVE
_RED = theme.NEGATIVE
_GOLD = theme.ACCENT
_FRAME_WIDTH = 600
_MARGIN = 30
_ICON_SIZE = 36


def compute_power_score(win_rate: float, avg_kda_ratio: float, games: int, max_games: int) -> float:
    if games == 0:
        return 0
    games_norm = games / max_games if max_games > 0 else 0
    return round((win_rate * 50) + (min(avg_kda_ratio, 10) * 3) + (games_norm * 20), 1)


def render_power_rankings(players: list[dict]) -> Image.Image | None:
    if not players:
        return None

    max_games = max(p["games"] for p in players)
    scored = []
    for p in players:
        wr = p["wins"] / p["games"] if p["games"] > 0 else 0
        deaths = p["avg_deaths"] or 1
        kda_r = (p["avg_kills"] + p["avg_assists"]) / deaths
        score = compute_power_score(wr, kda_r, p["games"], max_games)
        scored.append({**p, "score": score, "win_rate": wr})

    scored.sort(key=lambda x: x["score"], reverse=True)

    row_height = 84
    header_height = 144
    frame_height = header_height + len(scored) * row_height + _MARGIN

    img = Image.new("RGB", (_FRAME_WIDTH, frame_height), _BG_COLOR)
    draw = ImageDraw.Draw(img)

    title_font = load_bold_font(30)
    name_font = load_bold_font(18)
    stats_font = load_regular_font(12)
    score_font = load_bold_font(22)

    draw.text((_MARGIN, 24), "LEAGUESPY / WEEKLY FORM", fill=_GOLD, font=stats_font)
    draw.text((_MARGIN, 49), "Power rankings", fill=_TEXT_WHITE, font=title_font)
    draw.text((_MARGIN, 92), "Clasificación semanal", fill=_TEXT_GRAY, font=stats_font)
    draw.text((470, 92), "SCORE / 100", fill=_TEXT_GRAY, font=stats_font)
    draw.line((_MARGIN, 126, _FRAME_WIDTH - _MARGIN, 126), fill=theme.BORDER)

    y = header_height

    for i, p in enumerate(scored):
        if i == 0:
            draw.rounded_rectangle((_MARGIN - 12, y - 4, _FRAME_WIDTH - _MARGIN + 12, y + row_height - 12), radius=6, fill=theme.SURFACE)
        draw.text((_MARGIN, y + 17), f"{i + 1:02d}", fill=_GOLD if i == 0 else _TEXT_GRAY, font=name_font)

        icon = download_icon(p["top_champion"], size=_ICON_SIZE) if p.get("top_champion") else None
        if icon:
            img.paste(icon, (76, y + 13), icon if icon.mode == "RGBA" else None)
        else:
            draw.rounded_rectangle((76, y + 13, 112, y + 49), radius=5, fill=theme.BORDER)
            initial = p['player_name'][:1].upper()
            draw.text((87, y + 20), initial, font=stats_font, fill=_TEXT_WHITE)

        x_name = 128
        label = fit_text(draw, p['player_name'], name_font, 300)
        draw.text((x_name, y + 9), label, fill=_TEXT_WHITE, font=name_font)

        wr_pct = round(p["win_rate"] * 100, 1)
        wr_color = _GREEN if wr_pct >= 50 else _RED
        info = f"{p['games']} games  /  {wr_pct}% win rate"
        draw.text((x_name, y + 37), info, fill=_TEXT_GRAY, font=stats_font)
        draw.text((470, y + 8), f"{p['score']:.1f}", fill=_GOLD if i == 0 else _TEXT_WHITE, font=score_font)

        bar_x = _FRAME_WIDTH - _MARGIN - 100
        bar_w = 80
        bar_h = 4
        bar_y = y + 42
        draw.rectangle([bar_x, bar_y, bar_x + bar_w, bar_y + bar_h], fill=theme.BORDER)
        fill_w = int(bar_w * min(100, max(0, p["score"])) / 100)
        if fill_w > 0:
            draw.rectangle([bar_x, bar_y, bar_x + fill_w, bar_y + bar_h], fill=wr_color)

        y += row_height

    draw.text((_MARGIN, frame_height - 24), "FORM = WIN RATE + KDA + ACTIVITY", font=load_regular_font(10), fill=_TEXT_GRAY)
    return img
