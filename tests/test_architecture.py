"""Architecture rules for LeagueSpy, enforced by tests instead of prose.

Every test names the offending file and line so a failure says exactly what to move.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.bot import LeagueSpyBot

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
COGS = SRC / "cogs"

_SQL = re.compile(
    r"\b(SELECT\b.*?\bFROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|MERGE\s+INTO"
    r"|CREATE\s+TABLE|ALTER\s+TABLE|DROP\s+TABLE)\b",
    re.DOTALL,
)

# Calls that block the event loop when made directly inside an ``async def``.
_BLOCKING = {
    "time.sleep",
    "os.system",
    "os.popen",
    "subprocess.run",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    "subprocess.Popen",
    "httpx.get",
    "httpx.post",
    "httpx.put",
    "httpx.patch",
    "httpx.delete",
    "httpx.head",
    "httpx.options",
    "httpx.request",
    "httpx.stream",
    "httpx.Client",
}


def _modules() -> list[Path]:
    return sorted(SRC.rglob("*.py"))


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def test_only_database_module_talks_to_oracle():
    offenders = []
    for path in _modules():
        if path == SRC / "database.py":
            continue
        for node in ast.walk(_parse(path)):
            where = f"{_rel(path)}:{getattr(node, 'lineno', 0)}"
            if isinstance(node, ast.Import) and any(a.name.split(".")[0] == "oracledb" for a in node.names):
                offenders.append(f"{where} imports oracledb")
            elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "oracledb":
                offenders.append(f"{where} imports from oracledb")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and _SQL.search(node.value):
                offenders.append(f"{where} contains SQL")
            elif isinstance(node, ast.Attribute) and node.attr == "cursor":
                offenders.append(f"{where} opens a DB cursor")
    assert not offenders, (
        "All DB access goes through src/database.py; add a Database method instead:\n" + "\n".join(offenders)
    )


def _cog_classes() -> dict[str, str]:
    found = {}
    for path in sorted(COGS.glob("*.py")):
        for node in _parse(path).body:
            if isinstance(node, ast.ClassDef) and any(_is_cog_base(base) for base in node.bases):
                found[node.name] = _rel(path)
    return found


def _is_cog_base(base: ast.expr) -> bool:
    return (isinstance(base, ast.Attribute) and base.attr == "Cog") or (
        isinstance(base, ast.Name) and base.id == "Cog"
    )


def _cogs_added_by_bot() -> set[str]:
    added = set()
    for node in ast.walk(_parse(SRC / "bot.py")):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_cog":
            arg = node.args[0] if node.args else None
            if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name):
                added.add(arg.func.id)
    return added


def test_every_cog_is_added_by_the_bot():
    cogs = _cog_classes()
    assert cogs, "no Cog classes found under src/cogs"
    added = _cogs_added_by_bot()
    missing = sorted(f"{name} ({cogs[name]})" for name in set(cogs) - added)
    unknown = sorted(added - set(cogs))
    assert not missing, "Cogs never added by LeagueSpyBot._load_cogs: " + ", ".join(missing)
    assert not unknown, "LeagueSpyBot._load_cogs adds classes that are not src/cogs Cogs: " + ", ".join(unknown)


def _bot(features: dict, llm: dict | None = None) -> LeagueSpyBot:
    config = {
        "discord": {"token": "token", "channel_id": 123},
        "oracle": {"user": "user", "password": "pw", "dsn": "dsn"},
        "scraping": {"interval_minutes": 5, "region": "euw"},
        "features": features,
        "players": [{"name": "jasper", "summoners": [{"slug": "jasper-1971", "region": "euw"}]}],
    }
    if llm:
        config["llm"] = llm
    bot = LeagueSpyBot(config, database_factory=MagicMock(), scraper_factory=MagicMock())
    bot.tree.sync = AsyncMock(return_value=[])
    return bot


@pytest.mark.asyncio
async def test_llm_cogs_load_only_when_an_llm_is_configured():
    llm_features = {"slash_commands": True, "roast": True, "analyst": True, "ask": True}
    bot = _bot(llm_features)
    await bot._load_cogs()
    assert sorted(bot.cogs) == ["SpyCog"], "the bot must run fully without vLLM"

    bot = _bot({"slash_commands": True, "ask": True}, llm={"base_url": "http://llm.invalid/v1", "model": "m"})
    await bot._load_cogs()
    assert sorted(bot.cogs) == ["AskCog", "SpyCog"]


def _blocking_calls_in_async_defs(tree: ast.Module):
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.AsyncFunctionDef):
            continue
        pending = list(fn.body)
        while pending:
            node = pending.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue  # nested sync helpers may be handed to a thread
            if isinstance(node, ast.Call):
                name = ast.unparse(node.func)
                if name in _BLOCKING or name.startswith("requests."):
                    yield fn.name, node.lineno, name
            pending.extend(ast.iter_child_nodes(node))


def test_async_functions_do_not_call_blocking_primitives_directly():
    offenders = [
        f"{_rel(path)}:{line} async {fn}() calls {name}"
        for path in _modules()
        for fn, line, name in _blocking_calls_in_async_defs(_parse(path))
    ]
    assert not offenders, (
        "Do not block the event loop; use the async API or asyncio.to_thread:\n" + "\n".join(offenders)
    )


def _derives_name_from_slug(node: ast.AST) -> bool:
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        return False
    if "slug" not in ast.unparse(node.func.value).lower():
        return False
    args = [arg.value for arg in node.args if isinstance(arg, ast.Constant)]
    if node.func.attr in {"split", "rsplit", "partition", "rpartition"}:
        return bool(args) and args[0] == "-"
    return node.func.attr == "replace" and args[:2] == ["-", "#"]


def test_slug_to_riot_name_conversion_lives_in_models_only():
    offenders = [
        f"{_rel(path)}:{node.lineno} re-derives the slug to name#tag conversion"
        for path in _modules()
        if path != SRC / "models.py"
        for node in ast.walk(_parse(path))
        if _derives_name_from_slug(node)
    ]
    assert not offenders, (
        "Use src.models.slug_to_riot_name / slug_matches_name / SummonerConfig.matches_name:\n"
        + "\n".join(offenders)
    )
