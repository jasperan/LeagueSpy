"""Discord slash commands for LeagueSpy (/spy group)."""

import asyncio
import logging
import discord
from discord import app_commands
from discord.ext import commands
from src.analytics import compute_tilt_score
from src.models import SummonerConfig

logger = logging.getLogger("leaguespy.commands")

MAX_TRACKED_SUMMONERS = 50
NOT_AUTHORIZED = "No tienes permiso para cambiar los jugadores rastreados."


def _matching_choices(values: list[str], current: str) -> list[app_commands.Choice[str]]:
    needle = current.lower().strip()
    choices = []
    seen = set()
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        if needle and needle not in value.lower():
            continue
        choices.append(app_commands.Choice(name=value[:100], value=value[:100]))
        if len(choices) >= 25:
            break
    return choices


async def player_name_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """Suggest tracked player display names for slash commands."""
    summoners = getattr(getattr(interaction, "client", None), "summoners", [])
    names = sorted({summoner.player_name for summoner in summoners})
    return _matching_choices(names, current)


async def summoner_slug_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """Suggest tracked summoner slugs for removal."""
    summoners = getattr(getattr(interaction, "client", None), "summoners", [])
    slugs = sorted({summoner.slug for summoner in summoners})
    return _matching_choices(slugs, current)


class AddSummonerModal(discord.ui.Modal, title="Add LeagueSpy Summoner"):
    """Modal form used by /spy setup to add one tracked summoner."""

    player_name = discord.ui.TextInput(
        label="Player name",
        placeholder="jasper",
        max_length=80,
    )
    slug = discord.ui.TextInput(
        label="LeagueOfGraphs slug",
        placeholder="jasper-1971",
        max_length=120,
    )
    region = discord.ui.TextInput(
        label="Region",
        placeholder="euw",
        default="euw",
        max_length=12,
    )

    def __init__(self, cog: "SpyCog"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction):
        if not self.cog._is_operator(interaction):
            await interaction.response.send_message(NOT_AUTHORIZED, ephemeral=True)
            return
        added, message = self.cog._add_summoner_to_tracking(
            slug=str(self.slug.value),
            player_name=str(self.player_name.value),
            region=str(self.region.value),
        )
        await interaction.response.send_message(message, ephemeral=True)
        if added:
            logger.info("Added summoner %s (%s) via setup modal", self.player_name.value, self.slug.value)


class SpyCog(commands.Cog):
    """Slash commands under the /spy group."""

    def __init__(self, bot):
        self.bot = bot

    def _is_operator(self, interaction: discord.Interaction) -> bool:
        """True for configured admin users or Manage Server members of the bot's home guild."""
        user = interaction.user
        admin_ids = self.bot.config.get("discord", {}).get("admin_user_ids") or []
        if getattr(user, "id", None) in admin_ids:
            return True
        guild = interaction.guild
        channel = self.bot.get_channel(self.bot.channel_id)
        home = getattr(channel, "guild", None)
        if guild is None or home is None or guild.id != home.id:
            return False
        perms = getattr(user, "guild_permissions", None)
        return bool(perms and perms.manage_guild)

    def _default_region(self) -> str:
        return self.bot.config.get("scraping", {}).get("region", "euw")

    def _add_summoner_to_tracking(self, slug: str, player_name: str, region: str | None) -> tuple[bool, str]:
        slug = slug.strip()
        player_name = player_name.strip()
        region = (region or self._default_region()).strip().lower()

        if not slug or not player_name:
            return False, "Player name y slug son obligatorios."
        if not region:
            region = self._default_region()

        existing = self.bot.db.get_summoner_id_by_slug(slug)
        if existing:
            return False, f"**{slug}** ya esta siendo rastreado."
        if len(self.bot.summoners) >= MAX_TRACKED_SUMMONERS:
            return False, f"Limite de {MAX_TRACKED_SUMMONERS} jugadores rastreados alcanzado."

        db_id = self.bot.db.get_or_create_summoner(player_name, slug, region)
        summoner = SummonerConfig(player_name=player_name, slug=slug, region=region)
        self.bot.summoners.append(summoner)
        self.bot.summoner_db_ids[slug] = db_id
        return True, f"Rastreando a **{player_name}** ({slug}) en {region.upper()}."

    def _runtime_health_snapshot(self) -> list[tuple[str, str]]:
        tracked_players = len({s.player_name for s in self.bot.summoners})
        enabled_features = sorted(
            key for key, value in (getattr(self.bot, "features", self.bot.config.get("features", {})) or {}).items()
            if value
        )

        checks: list[tuple[str, str]] = [
            ("Tracked", f"{tracked_players} player(s) / {len(self.bot.summoners)} summoner(s)"),
            ("Features", ", ".join(enabled_features) or "none"),
        ]

        db = getattr(self.bot, "db", None)
        if db is not None and hasattr(db, "ping"):
            try:
                checks.append(("Database", "OK" if db.ping() else "No response"))
            except Exception as exc:
                checks.append(("Database", "Error (ver logs)"))
        else:
            checks.append(("Database", "Unavailable"))

        scraper = getattr(self.bot, "scraper", None)
        browser_ready = bool(getattr(scraper, "_browser", None))
        checks.append(("Browser", "Ready" if browser_ready else "Not started yet"))

        llm_cfg = getattr(self.bot, "llm_config", {}) or {}
        if llm_cfg:
            checks.append(("LLM", f"Configured ({llm_cfg.get('model', 'unknown model')})"))
        else:
            checks.append(("LLM", "Disabled / unconfigured"))

        return checks

    spy = app_commands.Group(name="spy", description="LeagueSpy commands")

    @spy.command(name="add", description="Add a summoner to tracking")
    @app_commands.describe(slug="Summoner URL slug", player_name="Display name", region="Region (default: config)")
    async def _add_summoner(self, interaction: discord.Interaction, slug: str, player_name: str, region: str | None = None):
        if not self._is_operator(interaction):
            await interaction.response.send_message(NOT_AUTHORIZED, ephemeral=True)
            return
        added, message = self._add_summoner_to_tracking(slug, player_name, region)
        await interaction.response.send_message(message, ephemeral=True)
        if added:
            logger.info("Added summoner %s (%s) via slash command", player_name, slug)

    @spy.command(name="setup", description="Open a guided form to add a tracked summoner")
    async def _setup(self, interaction: discord.Interaction):
        if not self._is_operator(interaction):
            await interaction.response.send_message(NOT_AUTHORIZED, ephemeral=True)
            return
        await interaction.response.send_modal(AddSummonerModal(self))

    @spy.command(name="remove", description="Stop tracking a summoner")
    @app_commands.describe(slug="Summoner URL slug to remove")
    @app_commands.autocomplete(slug=summoner_slug_autocomplete)
    async def _remove_summoner(self, interaction: discord.Interaction, slug: str):
        if not self._is_operator(interaction):
            await interaction.response.send_message(NOT_AUTHORIZED, ephemeral=True)
            return
        db_id = self.bot.db.get_summoner_id_by_slug(slug)
        if not db_id:
            await interaction.response.send_message(f"**{slug}** no esta siendo rastreado.", ephemeral=True)
            return
        self.bot.db.deactivate_summoner(db_id)
        self.bot.summoners = [s for s in self.bot.summoners if s.slug != slug]
        self.bot.summoner_db_ids.pop(slug, None)
        await interaction.response.send_message(f"Dejando de rastrear **{slug}**.", ephemeral=True)
        logger.info("Removed summoner %s via slash command", slug)

    @spy.command(name="stats", description="Show player stats")
    @app_commands.describe(player="Player name")
    @app_commands.autocomplete(player=player_name_autocomplete)
    async def _stats(self, interaction: discord.Interaction, player: str | None = None):
        await interaction.response.defer()
        if player:
            ids = self.bot.db.get_all_summoner_ids_for_player(player)
        else:
            ids = list(self.bot.summoner_db_ids.values())
        if not ids:
            await interaction.followup.send("No se encontro el jugador.", ephemeral=True)
            return
        embeds = []
        for sid in ids:
            stats = self.bot.db.get_player_stats(sid)
            if stats["total_games"] == 0:
                continue
            streak, lw, ll = self.bot.db.get_streak(sid)
            p_name = player or "Unknown"
            for s in self.bot.summoners:
                if self.bot.summoner_db_ids.get(s.slug) == sid:
                    p_name = s.player_name
                    break
            win_rate = round(stats["wins"] / stats["total_games"] * 100, 1)
            streak_str = f"+{streak}" if streak > 0 else str(streak)
            recent = self.bot.db.get_recent_matches(sid, limit=5)
            tilt = compute_tilt_score(streak=streak, recent_matches=recent)
            embed = discord.Embed(title=f"Stats: {p_name}", colour=discord.Colour.gold())
            embed.add_field(name="Partidas", value=str(stats["total_games"]), inline=True)
            embed.add_field(name="Win Rate", value=f"{win_rate}%", inline=True)
            embed.add_field(name="Racha", value=streak_str, inline=True)
            embed.add_field(
                name="KDA Medio",
                value=f"{stats['avg_kills']}/{stats['avg_deaths']}/{stats['avg_assists']}",
                inline=True,
            )
            embed.add_field(name="Mejor Racha W", value=str(lw), inline=True)
            embed.add_field(name="Peor Racha L", value=str(ll), inline=True)
            embed.add_field(name="Tilt", value=f"{tilt}/100", inline=True)
            embeds.append(embed)
        if embeds:
            await interaction.followup.send(embeds=embeds[:10])
        else:
            await interaction.followup.send("Sin datos todavia.", ephemeral=True)

    @spy.command(name="leaderboard", description="Group rankings by win rate")
    async def _leaderboard(self, interaction: discord.Interaction):
        await interaction.response.defer()
        rows = self.bot.db.get_leaderboard(min_games=10)
        if not rows:
            await interaction.followup.send(
                "No hay suficientes datos (min 10 partidas).", ephemeral=True,
            )
            return
        embed = discord.Embed(title="Clasificacion LeagueSpy", colour=discord.Colour.gold())
        for i, row in enumerate(rows):
            wr = round(row["wins"] / row["total_games"] * 100, 1)
            streak = row["current_streak"]
            streak_str = f"+{streak}" if streak > 0 else str(streak)
            medal = ["\U0001f947", "\U0001f948", "\U0001f949"][i] if i < 3 else f"#{i+1}"
            embed.add_field(
                name=f"{medal} {row['player_name']}",
                value=f"{wr}% WR | {row['total_games']}G | Racha: {streak_str}",
                inline=False,
            )
        await interaction.followup.send(embed=embed)

    @spy.command(name="roster", description="Show tracked players and summoners")
    async def _roster(self, interaction: discord.Interaction):
        tracked = getattr(self.bot, "summoners", [])
        if not tracked:
            await interaction.response.send_message("No hay jugadores rastreados todavia.", ephemeral=True)
            return

        grouped: dict[str, list[SummonerConfig]] = {}
        for summoner in tracked:
            grouped.setdefault(summoner.player_name, []).append(summoner)

        embed = discord.Embed(
            title="LeagueSpy Roster",
            description=f"{len(grouped)} player(s), {len(tracked)} summoner(s) tracked.",
            colour=discord.Colour.blue(),
        )
        for player_name in sorted(grouped):
            lines = [
                f"[{summoner.slug}]({summoner.profile_url}) - {summoner.region.upper()}"
                for summoner in sorted(grouped[player_name], key=lambda item: item.slug)
            ]
            value = "\n".join(lines)
            if len(value) > 1024:
                value = value[:1020] + "..."
            embed.add_field(name=player_name, value=value, inline=False)

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @spy.command(name="roast", description="Roast a player on demand")
    @app_commands.describe(player="Player name to roast")
    @app_commands.autocomplete(player=player_name_autocomplete)
    async def _roast_cmd(self, interaction: discord.Interaction, player: str):
        await interaction.response.defer()
        ids = self.bot.db.get_all_summoner_ids_for_player(player)
        if not ids:
            await interaction.followup.send(f"No conozco a **{player}**.", ephemeral=True)
            return
        recent = []
        for sid in ids:
            recent.extend(self.bot.db.get_recent_matches(sid, limit=5))
        if not recent:
            await interaction.followup.send(
                f"**{player}** no tiene partidas registradas.", ephemeral=True,
            )
            return
        roast_cog = self.bot.get_cog("RoastCog")
        if not roast_cog:
            await interaction.followup.send("El motor de roasts no esta activo.", ephemeral=True)
            return
        wins = sum(1 for m in recent if m["win"])
        losses = len(recent) - wins
        avg_deaths = round(sum(m["deaths"] for m in recent) / len(recent), 1)
        champs = ", ".join(set(m["champion"] for m in recent))
        from src.cogs.roast import SYSTEM_PROMPT
        user_prompt = (
            f"Hazle un roast a {player}. Ultimas {len(recent)} partidas: "
            f"{wins}W/{losses}L, media de {avg_deaths} muertes, juega: {champs}."
        )
        roast = await roast_cog.llm.generate(SYSTEM_PROMPT, user_prompt)
        if roast:
            await interaction.followup.send(roast)
        else:
            await interaction.followup.send(
                "El cerebro de roasts esta desconectado.", ephemeral=True,
            )

    @spy.command(name="champions", description="Champion mastery breakdown")
    @app_commands.describe(player="Player name")
    @app_commands.autocomplete(player=player_name_autocomplete)
    async def _champions(self, interaction: discord.Interaction, player: str):
        await interaction.response.defer()
        ids = self.bot.db.get_all_summoner_ids_for_player(player)
        if not ids:
            await interaction.followup.send(f"No conozco a **{player}**.", ephemeral=True)
            return
        all_champs = []
        for sid in ids:
            all_champs.extend(self.bot.db.get_champion_stats(sid))
        if not all_champs:
            await interaction.followup.send("Sin datos.", ephemeral=True)
            return
        embed = discord.Embed(title=f"Campeones de {player}", colour=discord.Colour.blue())
        for c in all_champs[:10]:
            wr = round(c["wins"] / c["games"] * 100, 1) if c["games"] > 0 else 0
            embed.add_field(
                name=c["champion"],
                value=f"{c['games']}G | {wr}% WR | {c['avg_kills']}/{c['avg_deaths']}/{c['avg_assists']}",
                inline=False,
            )
        await interaction.followup.send(embed=embed)

    @spy.command(name="trends", description="Performance trend chart")
    @app_commands.describe(player="Player name")
    @app_commands.autocomplete(player=player_name_autocomplete)
    async def _trends(self, interaction: discord.Interaction, player: str):
        await interaction.response.defer()
        ids = self.bot.db.get_all_summoner_ids_for_player(player)
        if not ids:
            await interaction.followup.send(f"No conozco a **{player}**.", ephemeral=True)
            return
        all_matches = []
        for sid in ids:
            all_matches.extend(self.bot.db.get_recent_matches_extended(sid, limit=50))
        if not all_matches:
            await interaction.followup.send(
                f"**{player}** no tiene partidas registradas.", ephemeral=True,
            )
            return
        from src.trends import render_trends_chart
        chart = await asyncio.to_thread(render_trends_chart, all_matches, player)
        if chart is None:
            await interaction.followup.send("No se pudo generar el grafico.", ephemeral=True)
            return
        await interaction.followup.send(
            file=discord.File(chart, filename=f"trends_{player}.png"),
        )

    @spy.command(name="ask", description="Ask anything about tracked players' data")
    @app_commands.describe(question="Your question about player stats, matches, etc.")
    async def _ask(self, interaction: discord.Interaction, question: str):
        await interaction.response.defer()
        ask_cog = self.bot.get_cog("AskCog")
        if not ask_cog:
            await interaction.followup.send(
                "El sistema de preguntas no esta activo.", ephemeral=True,
            )
            return
        answer = await ask_cog.answer(question)
        embed = discord.Embed(
            title="LeagueSpy",
            description=answer[:4096],
            colour=discord.Colour.blue(),
        )
        embed.set_footer(text=f"Pregunta: {question[:100]}")
        await interaction.followup.send(embed=embed)

    @spy.command(name="help", description="List all LeagueSpy commands")
    async def _help(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="LeagueSpy Commands",
            colour=discord.Colour.gold(),
            description="All available `/spy` commands:",
        )
        embed.add_field(
            name="/spy add <slug> <player_name> [region]",
            value="Add a summoner to tracking. Region defaults to EUW.",
            inline=False,
        )
        embed.add_field(
            name="/spy setup",
            value="Open a guided Discord form to add a summoner.",
            inline=False,
        )
        embed.add_field(
            name="/spy remove <slug>",
            value="Stop tracking a summoner.",
            inline=False,
        )
        embed.add_field(
            name="/spy stats [player]",
            value="Show player stats (games, WR, streak, KDA). All players if no name given.",
            inline=False,
        )
        embed.add_field(
            name="/spy leaderboard",
            value="Group rankings by win rate (min 10 games).",
            inline=False,
        )
        embed.add_field(
            name="/spy roster",
            value="Show tracked players, summoner slugs, regions, and profile links.",
            inline=False,
        )
        embed.add_field(
            name="/spy champions <player>",
            value="Top 10 champions by games played with win rates.",
            inline=False,
        )
        embed.add_field(
            name="/spy h2h <player1> <player2>",
            value="Head-to-head record between two tracked players.",
            inline=False,
        )
        embed.add_field(
            name="/spy roast <player>",
            value="Generate an LLM roast from recent match history.",
            inline=False,
        )
        embed.add_field(
            name="/spy trends <player>",
            value="Performance trend chart with win rate and KDA over recent games.",
            inline=False,
        )
        embed.add_field(
            name="/spy ask <question>",
            value="Ask anything about tracked players' data in natural language. You can also reply to any bot message to ask a follow-up.",
            inline=False,
        )
        embed.add_field(
            name="/spy health",
            value="Show runtime status for the database, browser session, LLM config, and tracked players.",
            inline=False,
        )
        embed.add_field(
            name="/spy help",
            value="Show this message.",
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @spy.command(name="health", description="Show runtime health for LeagueSpy")
    async def _health(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        embed = discord.Embed(
            title="LeagueSpy Health",
            colour=discord.Colour.green(),
            description="Current runtime snapshot for the bot and local integrations.",
        )
        for name, value in self._runtime_health_snapshot():
            embed.add_field(name=name, value=value, inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)

    @spy.command(name="h2h", description="Head-to-head record")
    @app_commands.describe(player1="First player", player2="Second player")
    @app_commands.autocomplete(player1=player_name_autocomplete, player2=player_name_autocomplete)
    async def _h2h(self, interaction: discord.Interaction, player1: str, player2: str):
        await interaction.response.defer()
        ids_a = self.bot.db.get_all_summoner_ids_for_player(player1)
        ids_b = self.bot.db.get_all_summoner_ids_for_player(player2)
        if not ids_a or not ids_b:
            await interaction.followup.send("No se encontraron ambos jugadores.", ephemeral=True)
            return
        all_matches = []
        for a in ids_a:
            for b in ids_b:
                all_matches.extend(self.bot.db.get_h2h_record(a, b))
        if not all_matches:
            await interaction.followup.send(
                f"No hay partidas compartidas entre **{player1}** y **{player2}**.\n"
                "Solo cuenta desde que ambos son rastreados.",
                ephemeral=True,
            )
            return
        a_wins = sum(1 for m in all_matches if m["a_win"])
        b_wins = sum(1 for m in all_matches if m["b_win"])
        embed = discord.Embed(title=f"{player1} vs {player2}", colour=discord.Colour.purple())
        embed.add_field(name=player1, value=f"{a_wins} victorias", inline=True)
        embed.add_field(name="VS", value=f"{len(all_matches)} partidas", inline=True)
        embed.add_field(name=player2, value=f"{b_wins} victorias", inline=True)
        recent_text = ""
        for m in all_matches[:5]:
            winner = player1 if m["a_win"] else player2
            recent_text += f"{m['a_champ']} vs {m['b_champ']} -> **{winner}**\n"
        if recent_text:
            embed.add_field(name="Ultimos enfrentamientos", value=recent_text, inline=False)
        embed.set_footer(text="Desde que ambos son rastreados.")
        await interaction.followup.send(embed=embed)
