from datetime import timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone
from rest_framework import serializers

# Las fechas sin offset se interpretan siempre en hora de Colombia (UTC-5, sin horario de verano).
BOGOTA_TZ = ZoneInfo("America/Bogota")


def bogota_datetime_field(**kwargs):
    return serializers.DateTimeField(default_timezone=BOGOTA_TZ, **kwargs)

from core.permissions import (
    user_can_edit_team,
    user_can_manage_match,
    user_is_module_super_admin,
)
from .models import (
    Tournament,
    TournamentPhase,
    CompetitionGroup,
    GroupMembership,
    Bracket,
    BracketNode,
    Team,
    Player,
    Match,
    MatchEvent,
    MatchLineup,
    AdvertisementBanner,
    PlayerSuspension,
)


class PlayerSuspensionSerializer(serializers.ModelSerializer):
    player_name = serializers.CharField(source="player.full_name", read_only=True)
    tournament_name = serializers.CharField(source="tournament.name", read_only=True)
    created_by_name = serializers.CharField(source="created_by.full_name", read_only=True)
    matches_remaining = serializers.SerializerMethodField()

    class Meta:
        model = PlayerSuspension
        fields = [
            "id",
            "player",
            "player_name",
            "tournament",
            "tournament_name",
            "match",
            "suspended_until_match",
            "reason",
            "matches_count",
            "matches_served",
            "matches_remaining",
            "is_active",
            "notes",
            "created_by",
            "created_by_name",
            "revoked_at",
            "revoked_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_by", "revoked_at", "revoked_by", "matches_served"]

    def get_matches_remaining(self, obj):
        return max(0, obj.matches_count - obj.matches_served)

    def validate(self, attrs):
        player = attrs.get("player") or getattr(self.instance, "player", None)
        tournament = attrs.get("tournament") or getattr(self.instance, "tournament", None)
        if player and tournament and player.tournament_id != tournament.id:
            raise serializers.ValidationError(
                {"player": "El jugador no pertenece a este torneo."}
            )
        matches_count = attrs.get("matches_count")
        if matches_count is not None and matches_count < 1:
            raise serializers.ValidationError(
                {"matches_count": "Debe ser al menos 1 partido."}
            )
        return attrs


class TournamentCreateSerializer(serializers.ModelSerializer):
    format_template = serializers.CharField(required=False, allow_blank=True, default="")
    format_group_count = serializers.IntegerField(required=False, default=1, write_only=True)
    format_teams_per_group = serializers.IntegerField(
        required=False, allow_null=True, write_only=True, min_value=2, max_value=32
    )

    class Meta:
        model = Tournament
        fields = [
            "id",
            "name",
            "slug",
            "description",
            "sport_type",
            "category",
            "start_date",
            "end_date",
            "registration_deadline",
            "max_teams",
            "min_players_per_team",
            "max_players_per_team",
            "logo",
            "banner",
            "structure_mode",
            "format_template",
            "format_group_count",
            "format_teams_per_group",
            "scoring_config",
            "rules_url",
            "lineup_size",
            "regulation_innings",
            "mercy_rule_enabled",
            "has_second_group_phase",
            "first_phase_qualified_per_group",
            "second_phase_groups_count",
            "second_phase_qualified_per_group",
            "second_phase_assignment_method",
            "status",
            "is_active",
        ]
        read_only_fields = ["id", "status", "is_active"]

    def validate(self, data):
        lineup_size = data.get("lineup_size", 9)
        if lineup_size not in (9, 10):
            raise serializers.ValidationError(
                {"lineup_size": "Solo se permiten 9 o 10 titulares."}
            )
        if data.get("sport_type") != "softball" and lineup_size == 10:
            raise serializers.ValidationError(
                {"lineup_size": "10 titulares solo aplica a softbol (con bateador designado)."}
            )
        if data.get("has_second_group_phase"):
            if data.get("format_template") != "multi_quadrangular_knockout":
                raise serializers.ValidationError(
                    {
                        "has_second_group_phase": (
                            "La segunda fase de grupos solo aplica al formato "
                            "Fase de grupos + playoffs."
                        )
                    }
                )
            groups = data.get("second_phase_groups_count")
            if groups not in (1, 2):
                raise serializers.ValidationError(
                    {"second_phase_groups_count": "Elige 1 o 2 grupos para la segunda fase."}
                )
            first_n = data.get("first_phase_qualified_per_group") or 2
            if first_n < 1 or first_n > 4:
                raise serializers.ValidationError(
                    {
                        "first_phase_qualified_per_group": (
                            "Indica entre 1 y 4 clasificados por grupo de la primera fase."
                        )
                    }
                )
            second_n = data.get("second_phase_qualified_per_group")
            if not second_n or second_n < 1:
                raise serializers.ValidationError(
                    {
                        "second_phase_qualified_per_group": (
                            "Indica cuántos equipos pasan de cada grupo de la segunda fase."
                        )
                    }
                )
            if groups * second_n < 2:
                raise serializers.ValidationError(
                    {
                        "second_phase_qualified_per_group": (
                            "Los playoffs necesitan al menos 2 clasificados en total."
                        )
                    }
                )
            method = data.get("second_phase_assignment_method") or "RANDOM"
            if method not in ("RANDOM", "MANUAL"):
                raise serializers.ValidationError(
                    {"second_phase_assignment_method": "Elige asignación aleatoria o manual."}
                )
        return data


class TournamentListSerializer(serializers.ModelSerializer):
    """Serializer para listado de torneos"""

    organization_name = serializers.CharField(
        source="organization.name", read_only=True
    )
    teams_count = serializers.IntegerField(read_only=True)
    matches_count = serializers.IntegerField(read_only=True)
    sport_type_display = serializers.CharField(
        source="get_sport_type_display", read_only=True
    )
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Tournament
        fields = [
            "id",
            "name",
            "slug",
            "sport_type",
            "sport_type_display",
            "category",
            "organization",
            "organization_name",
            "start_date",
            "end_date",
            "status",
            "status_display",
            "description",
            "logo",
            "banner",
            "max_teams",
            "min_players_per_team",
            "max_players_per_team",
            "teams_count",
            "matches_count",
            "posted_by",
            "structure_mode",
            "format_template",
            "lineup_size",
        ]


class TournamentDetailSerializer(serializers.ModelSerializer):
    """Serializer detallado de torneo"""

    organization_name = serializers.CharField(
        source="organization.name", read_only=True
    )
    sport_type_display = serializers.CharField(
        source="get_sport_type_display", read_only=True
    )
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    teams_count = serializers.IntegerField(read_only=True)
    matches_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Tournament
        fields = "__all__"


def user_can_view_coach_phone(user, team) -> bool:
    """Teléfono del cuerpo técnico: creador del equipo, organizador o super admin."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user_is_module_super_admin(user):
        return True
    if getattr(team, "posted_by_id", None) == user.id:
        return True
    tournament = getattr(team, "tournament", None)
    return bool(tournament and tournament.posted_by_id == user.id)


def _hide_coach_phone(serializer, instance, data):
    request = serializer.context.get("request")
    user = getattr(request, "user", None) if request else None
    if not user_can_view_coach_phone(user, instance):
        data.pop("coach_phone", None)
    return data


def _request_user_can_edit_team(serializer, team) -> bool:
    request = serializer.context.get("request")
    return user_can_edit_team(getattr(request, "user", None), team)


class TeamListSerializer(serializers.ModelSerializer):
    """Serializer para listado de equipos"""

    tournament_name = serializers.CharField(source="tournament.name", read_only=True)
    players_count = serializers.SerializerMethodField()
    position = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()

    class Meta:
        model = Team
        fields = [
            "id",
            "name",
            "slug",
            "abbreviation",
            "logo",
            "primary_color",
            "secondary_color",
            "can_edit",
            "tournament",
            "tournament_name",
            "played",
            "won",
            "drawn",
            "lost",
            "goals_for",
            "goals_against",
            "goal_difference",
            "played",
            "points",
            "position",
            "players_count",
            # Softbol stats
            "runs",
            "runs_against",
            "average",
            "posted_by",
            "coach_name",
            "coach_email",
            "coach_phone",
        ]

    def get_can_edit(self, obj):
        return _request_user_can_edit_team(self, obj)

    def get_players_count(self, obj):
        annotated = getattr(obj, "players_count", None)
        if isinstance(annotated, int):
            return annotated
        return obj.players.filter(is_active=True).count()

    def get_position(self, obj):
        """Posición en la tabla, calculada una vez por torneo y reutilizada."""
        cache = self.context.setdefault("_team_positions", {})
        ranking = cache.get(obj.tournament_id)
        if ranking is None:
            if obj.tournament.sport_type == "softball":
                order = ("-points", "-won", "-average", "-runs", "name")
            else:
                order = ("-points", "-goals_for", "name")
            ids = Team.objects.filter(tournament_id=obj.tournament_id).order_by(*order).values_list(
                "id", flat=True
            )
            ranking = {team_id: index for index, team_id in enumerate(ids, 1)}
            cache[obj.tournament_id] = ranking
        return ranking.get(obj.id)

    def to_representation(self, instance):
        return _hide_coach_phone(self, instance, super().to_representation(instance))


class TeamDetailSerializer(serializers.ModelSerializer):
    """Serializer detallado de equipo"""

    tournament_name = serializers.CharField(source="tournament.name", read_only=True)
    players = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()

    class Meta:
        model = Team
        fields = "__all__"

    def get_can_edit(self, obj):
        return _request_user_can_edit_team(self, obj)

    def get_players(self, obj):
        """Lista de jugadores activos"""
        players = obj.players.filter(is_active=True)
        return PlayerListSerializer(players, many=True).data

    def to_representation(self, instance):
        return _hide_coach_phone(self, instance, super().to_representation(instance))


class TeamCreateUpdateSerializer(serializers.ModelSerializer):
    """Serializer para crear/actualizar equipos - posted_by es read_only"""

    posted_by = serializers.PrimaryKeyRelatedField(read_only=True)
    organization = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = Team
        fields = [
            "id",
            "name",
            "slug",
            "abbreviation",
            "description",
            "logo",
            "primary_color",
            "secondary_color",
            "tournament",
            "coach_name",
            "coach_email",
            "coach_phone",
            "posted_by",
            "organization",
        ]
        read_only_fields = ["posted_by", "organization"]

    def to_representation(self, instance):
        return _hide_coach_phone(self, instance, super().to_representation(instance))


class PlayerListSerializer(serializers.ModelSerializer):
    """Serializer para listado de jugadores"""

    team_name = serializers.CharField(source="team.name", read_only=True)
    team_logo = serializers.CharField(source="team.logo", read_only=True, allow_blank=True)
    team_abbreviation = serializers.CharField(source="team.abbreviation", read_only=True)
    position_display = serializers.CharField(
        source="get_position_display", read_only=True
    )
    tournament_slug = serializers.CharField(source="tournament.slug", read_only=True)
    tournament_name = serializers.CharField(source="tournament.name", read_only=True)
    tournament_category = serializers.CharField(
        source="tournament.get_category_display", read_only=True
    )

    class Meta:
        model = Player
        fields = [
            "id",
            "full_name",
            "first_name",
            "last_name",
            "nickname",
            "id_number",
            "email",
            "jersey_number",
            "position",
            "position_display",
            "team",
            "team_name",
            "team_logo",
            "team_abbreviation",
            "photo",
            "is_captain",
            "matches_played",
            "goals",
            "assists",
            "average",
            "yellow_cards",
            "red_cards",
            "is_active",
            "posted_by",
            "birth_date",
            "tournament",
            "tournament_slug",
            "tournament_name",
            "tournament_category",
            # Bateo softbol
            "at_bats",
            "hits",
            "runs_scored",
            "rbis",
            "batting_average",
            "home_runs",
            "walks",
            "strikes_out",
        ]


class PlayerDetailSerializer(serializers.ModelSerializer):
    """Serializer detallado de jugador"""

    team_name = serializers.CharField(source="team.name", read_only=True)
    team_slug = serializers.CharField(source="team.slug", read_only=True)
    tournament_name = serializers.CharField(source="tournament.name", read_only=True)
    position_display = serializers.CharField(
        source="get_position_display", read_only=True
    )
    tournament_slug = serializers.CharField(source="tournament.slug", read_only=True)

    class Meta:
        model = Player
        exclude = ["phone"]


class PlayerCreateUpdateSerializer(serializers.ModelSerializer):
    """Serializer para crear/actualizar jugadores"""

    posted_by = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = Player
        fields = [
            "id",
            "first_name",
            "last_name",
            "nickname",
            "id_number",
            "email",
            "phone",
            "user",
            "jersey_number",
            "position",
            "tournament",
            "team",
            "photo",
            "birth_date",
            "is_captain",
            "is_active",
            "posted_by",
        ]
        read_only_fields = ["user"]

    def validate(self, attrs):
        email = (attrs.get("email") or getattr(self.instance, "email", "") or "").strip()
        id_number = (attrs.get("id_number") or getattr(self.instance, "id_number", "") or "").strip()
        if email and not id_number:
            raise serializers.ValidationError(
                {"id_number": "La cédula es obligatoria para crear la cuenta de usuario del jugador."}
            )
        return attrs


class MatchEventSerializer(serializers.ModelSerializer):
    """Serializer para eventos de partido"""

    player_name = serializers.CharField(source="player.full_name", read_only=True)
    team_name = serializers.CharField(source="team.name", read_only=True)
    event_type_display = serializers.CharField(
        source="get_event_type_display", read_only=True
    )

    class Meta:
        model = MatchEvent
        fields = [
            "id",
            "event_type",
            "event_type_display",
            "minute",
            "inning_number",
            "inning_half",
            "rbi",
            "player",
            "player_name",
            "team",
            "team_name",
            "description",
        ]
        extra_kwargs = {"minute": {"required": False, "allow_null": True}}

    def validate(self, attrs):
        instance = self.instance
        if instance is None:
            return attrs

        player = attrs["player"] if "player" in attrs else instance.player
        if player is None:
            return attrs

        match = instance.match
        if player.team_id not in (match.home_team_id, match.away_team_id):
            raise serializers.ValidationError(
                {
                    "player": (
                        "El jugador no pertenece a ninguno de los equipos del partido."
                    )
                }
            )
        attrs["team"] = player.team
        return attrs


class MatchListSerializer(serializers.ModelSerializer):
    """Serializer para listado de partidos"""

    home_team_name = serializers.CharField(source="home_team.name", read_only=True)
    away_team_name = serializers.CharField(source="away_team.name", read_only=True)
    home_team_abbreviation = serializers.CharField(source="home_team.abbreviation", read_only=True)
    away_team_abbreviation = serializers.CharField(source="away_team.abbreviation", read_only=True)
    home_team_logo = serializers.CharField(source="home_team.logo", read_only=True)
    away_team_logo = serializers.CharField(source="away_team.logo", read_only=True)
    tournament_name = serializers.CharField(source="tournament.name", read_only=True)
    tournament_owner_id = serializers.UUIDField(source="tournament.posted_by_id", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    can_manage = serializers.SerializerMethodField()

    class Meta:
        model = Match
        fields = [
            "id",
            "tournament",
            "tournament_name",
            "tournament_owner_id",
            "can_manage",
            "home_team",
            "home_team_name",
            "home_team_abbreviation",
            "home_team_logo",
            "away_team",
            "away_team_name",
            "away_team_abbreviation",
            "away_team_logo",
            "home_score",
            "away_score",
            "home_runs",
            "away_runs",  # Softbol
            "match_date",
            "venue",
            "started_at",
            "finished_at",
            "status",
            "status_display",
            "round_number",
            "match_week",
            "match_type",
            "phase",
            "group",
        ]

    def get_can_manage(self, obj):
        request = self.context.get("request")
        user = getattr(request, "user", None) if request else None
        return user_can_manage_match(user, obj)


class MatchDetailSerializer(serializers.ModelSerializer):
    """Serializer detallado de partido con eventos"""

    home_team_detail = TeamListSerializer(source="home_team", read_only=True)
    away_team_detail = TeamListSerializer(source="away_team", read_only=True)
    tournament_name = serializers.CharField(source="tournament.name", read_only=True)
    tournament_slug = serializers.CharField(source="tournament.slug", read_only=True)
    events = MatchEventSerializer(many=True, read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    # Logos
    home_team_logo = serializers.CharField(source="home_team.logo", read_only=True)
    away_team_logo = serializers.CharField(source="away_team.logo", read_only=True)
    sport_type = serializers.CharField(source="tournament.sport_type", read_only=True)
    regulation_innings = serializers.IntegerField(
        source="tournament.regulation_innings", read_only=True
    )
    # Dueño del torneo (posted_by). El cliente los lee como owner_id / created_by.
    tournament_owner_id = serializers.UUIDField(source="tournament.posted_by_id", read_only=True)
    tournament_created_by = serializers.UUIDField(source="tournament.posted_by_id", read_only=True)
    can_manage = serializers.SerializerMethodField()
    line_score = serializers.SerializerMethodField()

    class Meta:
        model = Match
        fields = "__all__"

    def get_can_manage(self, obj):
        request = self.context.get("request")
        user = getattr(request, "user", None) if request else None
        return user_can_manage_match(user, obj)

    def get_line_score(self, obj):
        if obj.tournament.sport_type != "softball":
            return None
        from sports.services.innings import build_line_score

        return build_line_score(obj)


class GroupMembershipSerializer(serializers.ModelSerializer):
    team = TeamListSerializer(read_only=True)
    team_id = serializers.PrimaryKeyRelatedField(
        queryset=Team.objects.all(), source="team", write_only=True
    )

    class Meta:
        model = GroupMembership
        fields = ["id", "team", "team_id", "seed"]


class CompetitionGroupSerializer(serializers.ModelSerializer):
    memberships = GroupMembershipSerializer(many=True, read_only=True)
    teams_count = serializers.SerializerMethodField()

    class Meta:
        model = CompetitionGroup
        fields = [
            "id",
            "name",
            "slug",
            "order",
            "max_teams",
            "teams_count",
            "memberships",
        ]

    def get_teams_count(self, obj):
        return len(obj.memberships.all())


class BracketNodeSerializer(serializers.ModelSerializer):
    round_display = serializers.SerializerMethodField()
    match = MatchListSerializer(read_only=True)
    home_team = serializers.SerializerMethodField()
    away_team = serializers.SerializerMethodField()
    home_label = serializers.SerializerMethodField()
    away_label = serializers.SerializerMethodField()

    class Meta:
        model = BracketNode
        fields = [
            "id",
            "round",
            "round_display",
            "position",
            "match",
            "home_source",
            "away_source",
            "home_team",
            "away_team",
            "home_label",
            "away_label",
        ]

    def get_round_display(self, obj):
        label = obj.get_round_display()
        if label == obj.round and str(obj.round).startswith("round_"):
            return f"Ronda de {str(obj.round).split('_', 1)[1]}"
        return label

    def _resolve(self, obj, side):
        from sports.services.advancement import resolve_team_source

        source = obj.home_source if side == "home" else obj.away_source
        tournament = obj.bracket.phase.tournament
        from_phase = self.context.get("from_phase")
        team = resolve_team_source(source, tournament, from_phase=from_phase)
        if team:
            return TeamListSerializer(team).data
        return None

    def get_home_team(self, obj):
        return self._resolve(obj, "home")

    def get_away_team(self, obj):
        return self._resolve(obj, "away")

    def _label(self, source):
        if not source:
            return "Por definir"
        t = source.get("type")
        if t == "bye":
            return "Pasa de ronda"
        if t == "group_rank":
            slug = str(source.get("group_slug") or "")
            suffix = slug.rsplit("-", 1)[-1]
            group_name = f"Grupo {suffix.upper()}" if len(suffix) == 1 else slug or "grupo"
            return f"{source.get('rank')}° {group_name}"
        if t == "overall_rank":
            return f"{source.get('rank')}° fase regular"
        if t == "bracket_winner":
            return f"Ganador {source.get('round')} #{source.get('position')}"
        if t == "team":
            return "Equipo fijo"
        return "Por definir"

    def get_home_label(self, obj):
        return self._label(obj.home_source)

    def get_away_label(self, obj):
        return self._label(obj.away_source)


class BracketSerializer(serializers.ModelSerializer):
    nodes = BracketNodeSerializer(many=True, read_only=True)

    class Meta:
        model = Bracket
        fields = ["id", "name", "nodes"]


class TournamentPhaseSerializer(serializers.ModelSerializer):
    groups = CompetitionGroupSerializer(many=True, read_only=True)
    bracket = BracketSerializer(read_only=True)
    phase_type_display = serializers.CharField(
        source="get_phase_type_display", read_only=True
    )
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = TournamentPhase
        fields = [
            "id",
            "name",
            "slug",
            "phase_type",
            "phase_type_display",
            "order",
            "status",
            "status_display",
            "config",
            "advancement_rules",
            "groups",
            "bracket",
        ]


class TournamentStructureSerializer(serializers.Serializer):
    structure_mode = serializers.CharField()
    format_template = serializers.CharField(allow_blank=True)
    format_label = serializers.CharField()
    supports_second_group_phase = serializers.BooleanField()
    has_second_group_phase = serializers.BooleanField()
    first_phase_qualified_per_group = serializers.IntegerField()
    second_phase_groups_count = serializers.IntegerField(allow_null=True)
    second_phase_qualified_per_group = serializers.IntegerField(allow_null=True)
    second_phase_assignment_method = serializers.CharField(allow_blank=True)
    phases = TournamentPhaseSerializer(many=True)


class AssignTeamsToGroupSerializer(serializers.Serializer):
    group_id = serializers.UUIDField()
    team_ids = serializers.ListField(
        child=serializers.UUIDField(), allow_empty=False
    )
    max_teams = serializers.IntegerField(required=False, min_value=2, max_value=32)


class GenerateFixtureSerializer(serializers.Serializer):
    phase_id = serializers.UUIDField()
    group_id = serializers.UUIDField(required=False, allow_null=True)
    match_date = bogota_datetime_field()
    venue = serializers.CharField(required=False, allow_blank=True, default="")


class AdvancePhaseSerializer(serializers.Serializer):
    from_phase = serializers.SlugField()
    match_date = bogota_datetime_field(required=False, allow_null=True)
    venue = serializers.CharField(required=False, allow_blank=True, default="")


class MatchCreateUpdateSerializer(serializers.ModelSerializer):
    """Serializer para crear/actualizar partidos"""

    match_date = bogota_datetime_field()

    class Meta:
        model = Match
        fields = [
            "tournament",
            "home_team",
            "away_team",
            "match_date",
            "venue",
            "stadium",
            "round_number",
            "match_week",
            "notes",
            "phase",
            "group",
            "match_type",
        ]

    def validate(self, data):
        # En PATCH parcial los equipos pueden no venir: se validan contra los guardados.
        home_team = data.get("home_team", getattr(self.instance, "home_team", None))
        away_team = data.get("away_team", getattr(self.instance, "away_team", None))
        if home_team is None or away_team is None:
            return data

        if home_team == away_team:
            raise serializers.ValidationError("Los equipos deben ser diferentes")

        if home_team.tournament_id != away_team.tournament_id:
            raise serializers.ValidationError(
                "Los equipos deben pertenecer al mismo torneo"
            )

        return data


class StandingsSerializer(serializers.Serializer):
    """Serializer para tabla de posiciones"""

    position = serializers.IntegerField()
    team = TeamListSerializer()
    played = serializers.IntegerField()
    won = serializers.IntegerField()
    drawn = serializers.IntegerField()
    lost = serializers.IntegerField()
    goals_for = serializers.IntegerField()
    goals_against = serializers.IntegerField()
    goal_difference = serializers.IntegerField()
    points = serializers.IntegerField()
    # Softbol
    runs = serializers.IntegerField(required=False)
    runs_against = serializers.IntegerField(required=False)
    average = serializers.FloatField(required=False)


# en tournaments/serializers.py


class MatchLineupSerializer(serializers.ModelSerializer):
    """Ver alineación de un partido"""

    player_name = serializers.CharField(source="player.full_name", read_only=True)
    player_photo = serializers.CharField(source="player.photo", read_only=True)
    team_name = serializers.CharField(source="team.name", read_only=True)
    position_display = serializers.CharField(
        source="get_position_display", read_only=True
    )
    status = serializers.SerializerMethodField()  # ← NUEVO
    status_display = serializers.SerializerMethodField()  # ← NUEVO
    minute_out = serializers.SerializerMethodField()  # ← NUEVO
    minute_in = serializers.SerializerMethodField()
    entry_number = serializers.IntegerField(read_only=True)

    class Meta:
        model = MatchLineup
        fields = [
            "id",
            "match",
            "team",
            "team_name",
            "player",
            "player_name",
            "player_photo",
            "is_starter",
            "is_on_field",
            "position",
            "position_display",
            "jersey_number",
            "batting_order",
            "substitution_minute",
            "status",
            "status_display",
            "minute_out",
            "minute_in",
            "entry_number",
        ]

    def get_status(self, obj):
        if obj.is_starter and obj.is_on_field:
            return "playing"  # titular jugando

        if obj.is_starter and not obj.is_on_field:
            return "substituted"  # titular que salió

        if not obj.is_starter and obj.is_on_field:
            return "entered"  # suplente que entró

        if not obj.is_starter and not obj.is_on_field:
            return "on_bench"  # suplente en banca

        return "unknown"

    def get_status_display(self, obj):
        return dict(MatchLineup.STATUS_CHOICES).get(self.get_status(obj), "")

    def get_minute_out(self, obj):
        # Salió si estaba en cancha y ya no está (is_starter y no is_on_field)
        if not obj.is_on_field and obj.substitution_minute is not None:
            return obj.substitution_minute
        return None

    def get_minute_in(self, obj):
        # Entró como sustituto (no es starter y está en cancha)
        if (
            not obj.is_starter
            and obj.is_on_field
            and obj.substitution_minute is not None
        ):
            return obj.substitution_minute
        return None


class MatchLineupCreateSerializer(serializers.ModelSerializer):
    """Crear/actualizar alineación"""

    posted_by = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = MatchLineup
        fields = [
            "match",
            "team",
            "player",
            "is_starter",
            "is_on_field",
            "position",
            "jersey_number",
            "batting_order",
            "substitution_minute",
            "posted_by",
        ]

    def validate(self, data):
        # El jugador debe pertenecer al equipo
        if data["player"].team != data["team"]:
            raise serializers.ValidationError("El jugador no pertenece a este equipo")
        # El equipo debe pertenecer al partido
        match = data["match"]
        team = data["team"]
        if team != match.home_team and team != match.away_team:
            raise serializers.ValidationError("El equipo no participa en este partido")
        return data


class MatchLineupBulkCreateSerializer(serializers.Serializer):
    """Crear la alineación completa de un equipo de una sola vez"""

    team = serializers.PrimaryKeyRelatedField(queryset=Team.objects.all())
    players = serializers.ListField(child=serializers.DictField())

    def validate(self, data):
        from sports.services.lineup import validate_lineup_for_sport

        match = self.context.get("match")
        if not match:
            return data

        tournament = match.tournament
        errors = validate_lineup_for_sport(
            tournament.sport_type,
            data["players"],
            lineup_size=getattr(tournament, "lineup_size", 9) or 9,
        )
        if errors:
            raise serializers.ValidationError({"players": errors})
        return data


class AdvertisementBannerSerializer(serializers.ModelSerializer):
    """Serializer para listado público de banners"""

    position_display = serializers.CharField(
        source="get_position_display", read_only=True
    )
    is_visible = serializers.BooleanField(read_only=True)
    posted_by_name = serializers.CharField(
        source="posted_by.get_full_name", read_only=True
    )
    tournament_name = serializers.CharField(source="tournament.name", read_only=True)
    tournament_slug = serializers.CharField(source="tournament.slug", read_only=True)

    class Meta:
        model = AdvertisementBanner
        fields = [
            "id",
            "title",
            "description",
            "image",
            "link_url",
            "position",
            "position_display",
            "tournament",  # ← ID del torneo
            "tournament_name",
            "tournament_slug",
            "is_active",
            "display_order",
            "start_date",
            "end_date",
            "is_visible",
            "clicks",
            "impressions",
            "posted_by",  # ← ID del usuario
            "posted_by_name",
            "created_at",
        ]


class AdvertisementBannerCreateUpdateSerializer(serializers.ModelSerializer):
    """Serializer para crear/actualizar banners (requiere autenticación)"""

    posted_by = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = AdvertisementBanner
        fields = [
            "id",
            "title",
            "description",
            "image",
            "link_url",
            "position",
            "is_active",
            "display_order",
            "start_date",
            "end_date",
            "tournament",
            "posted_by",
        ]

    def validate(self, data):
        # Obtener start_date de los datos o de la instancia existente o usar hoy
        start = data.get("start_date")
        if not start:
            if self.instance:
                start = self.instance.start_date
            else:
                start = timezone.localdate()
                data["start_date"] = start

        # Si no se envía end_date, poner automáticamente 30 días después de start_date
        end = data.get("end_date")
        if not end:
            end = start + timedelta(days=30)
            data["end_date"] = end

        # Validar que fecha fin sea posterior a fecha inicio
        if end < start:
            raise serializers.ValidationError(
                {"end_date": "La fecha de fin debe ser posterior a la fecha de inicio."}
            )
        return data
