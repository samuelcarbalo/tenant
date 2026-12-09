"""Volumen, conteo de SQL y permisos de escritura del módulo de Deportes."""

from datetime import timedelta

from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APITestCase

from authentication.models import User
from organizations.models import Organization
from sports.models import Match, MatchEvent, MatchLineup, Player, Team, Tournament

MATCH_COUNT = 120
TEAM_COUNT = 12
EVENT_MATCHES = 40
EVENTS_PER_MATCH = 3


class SportsQueryPerformanceTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(
            name="Org Rendimiento",
            slug="org-rendimiento",
        )
        expires = timezone.now() + timedelta(days=30)
        self.owner = User.objects.create_user(
            email="owner-rendimiento@test.com",
            username="owner_rendimiento",
            password="SecurePass123!",
            organization=self.org,
            role="manager",
            sports_module_active=True,
            sports_module_expires_at=expires,
        )
        self.outsider = User.objects.create_user(
            email="outsider-rendimiento@test.com",
            username="outsider_rendimiento",
            password="SecurePass123!",
            organization=self.org,
            role="user",
        )
        self.level1 = User.objects.create_user(
            email="l1-rendimiento@test.com",
            username="l1_rendimiento",
            password="SecurePass123!",
            role="admin",
            admin_level=1,
            is_superuser=True,
            is_staff=True,
        )
        self.level2 = User.objects.create_user(
            email="l2-rendimiento@test.com",
            username="l2_rendimiento",
            password="SecurePass123!",
            role="admin",
            admin_level=2,
        )
        start = timezone.now().date()
        self.tournament = Tournament.objects.create(
            name="Copa Rendimiento",
            slug="copa-rendimiento",
            sport_type="football",
            organization=self.org,
            posted_by=self.owner,
            start_date=start,
            end_date=start + timedelta(days=90),
            status="active",
            moderation_status="approved",
        )
        Tournament.objects.create(
            name="Copa Paralela",
            slug="copa-paralela",
            sport_type="football",
            organization=self.org,
            posted_by=self.owner,
            start_date=start,
            end_date=start + timedelta(days=90),
            status="active",
            moderation_status="approved",
        )
        self.teams = [
            Team.objects.create(
                name=f"Equipo {index:02d}",
                slug=f"equipo-{index:02d}",
                abbreviation=f"E{index:02d}",
                tournament=self.tournament,
                organization=self.org,
                posted_by=self.owner,
                points=TEAM_COUNT - index,
                goals_for=index,
            )
            for index in range(1, TEAM_COUNT + 1)
        ]
        self.players = [
            Player.objects.create(
                first_name="Jugador",
                last_name=f"{index:02d}",
                jersey_number=index,
                position="forward",
                posted_by=self.owner,
                team=team,
                tournament=self.tournament,
            )
            for index, team in enumerate(self.teams, 1)
        ]
        base = timezone.now().replace(minute=0, second=0, microsecond=0)
        matches = []
        for index in range(MATCH_COUNT):
            home = self.teams[index % TEAM_COUNT]
            away = self.teams[(index + 1) % TEAM_COUNT]
            matches.append(
                Match(
                    tournament=self.tournament,
                    posted_by=self.owner,
                    home_team=home,
                    away_team=away,
                    match_date=base + timedelta(hours=index),
                    status="finished" if index % 4 == 0 else "scheduled",
                    venue="Cancha municipal",
                    home_score=1 if index % 4 == 0 else None,
                    away_score=0 if index % 4 == 0 else None,
                )
            )
        self.matches = Match.objects.bulk_create(matches)
        events = []
        for match in self.matches[:EVENT_MATCHES]:
            player = next(
                item for item in self.players if item.team_id == match.home_team_id
            )
            for minute in range(1, EVENTS_PER_MATCH + 1):
                events.append(
                    MatchEvent(
                        posted_by=self.owner,
                        match=match,
                        team_id=match.home_team_id,
                        player=player,
                        event_type="goal" if minute == 1 else "foul",
                        minute=minute * 10,
                    )
                )
        MatchEvent.objects.bulk_create(events)
        self.focus = self.matches[1]
        self.finished = next(match for match in self.matches if match.status == "finished")

    def _capture(self, method, url):
        with CaptureQueriesContext(connection) as captured:
            response = method(url)
        return response, captured

    def test_list_and_detail_stay_on_a_small_query_budget(self):
        list_response, list_queries = self._capture(
            self.client.get, "/api/v1/sports/tournaments/"
        )
        self.assertEqual(list_response.status_code, 200, list_response.content)
        self.assertGreaterEqual(list_response.data["count"], 2)
        self.assertLessEqual(
            len(list_queries),
            6,
            self._sql_dump(list_queries),
        )

        detail_response, detail_queries = self._capture(
            self.client.get,
            f"/api/v1/sports/tournaments/{self.tournament.slug}/",
        )
        self.assertEqual(detail_response.status_code, 200, detail_response.content)
        self.assertEqual(detail_response.data["teams_count"], TEAM_COUNT)
        self.assertEqual(detail_response.data["matches_count"], MATCH_COUNT)
        self.assertLessEqual(len(detail_queries), 8, self._sql_dump(detail_queries))

        schedule_url = (
            f"/api/v1/sports/tournaments/{self.tournament.slug}/schedule/"
            "?status=scheduled"
        )
        schedule_response, schedule_queries = self._capture(self.client.get, schedule_url)
        self.assertEqual(schedule_response.status_code, 200, schedule_response.content)
        scheduled_count = sum(1 for match in self.matches if match.status == "scheduled")
        self.assertEqual(len(schedule_response.data), scheduled_count)
        self.assertTrue(schedule_response.data[0]["home_team_abbreviation"])
        self.assertLessEqual(
            len(schedule_queries),
            6,
            self._sql_dump(schedule_queries),
        )
        self.assertFalse(
            any("match_events" in query["sql"].lower() for query in schedule_queries)
        )

        team = self.teams[0]
        matches_url = (
            f"/api/v1/sports/matches/?tournament={self.tournament.slug}"
            f"&status=scheduled&team={team.id}"
        )
        matches_response, matches_queries = self._capture(self.client.get, matches_url)
        self.assertEqual(matches_response.status_code, 200, matches_response.content)
        self.assertGreater(matches_response.data["count"], 0)
        self.assertLessEqual(len(matches_response.data["results"]), 20)
        sample = matches_response.data["results"][0]
        self.assertTrue(sample["home_team_abbreviation"])
        self.assertTrue(sample["away_team_abbreviation"])
        self.assertNotIn("events", sample)
        self.assertLessEqual(len(matches_queries), 8, self._sql_dump(matches_queries))
        self.assertFalse(
            any("match_events" in query["sql"].lower() for query in matches_queries)
        )

        match_response, match_queries = self._capture(
            self.client.get,
            f"/api/v1/sports/matches/{self.finished.id}/",
        )
        self.assertEqual(match_response.status_code, 200, match_response.content)
        self.assertEqual(len(match_response.data["events"]), EVENTS_PER_MATCH)
        self.assertTrue(match_response.data["events"][0]["player_name"])
        self.assertTrue(match_response.data["events"][0]["team_name"])
        self.assertLessEqual(len(match_queries), 10, self._sql_dump(match_queries))
        event_sql = [
            query["sql"]
            for query in match_queries
            if "match_events" in query["sql"].lower()
        ]
        self.assertEqual(len(event_sql), 1)

        lineup_response, lineup_queries = self._capture(
            self.client.get,
            f"/api/v1/sports/matches/{self.focus.id}/lineup/",
        )
        self.assertEqual(lineup_response.status_code, 200, lineup_response.content)
        self.assertIn("home_team", lineup_response.data)
        self.assertLessEqual(len(lineup_queries), 6, self._sql_dump(lineup_queries))

    def test_timeline_and_roster_writes_respect_roles(self):
        player = next(
            item for item in self.players if item.team_id == self.focus.home_team_id
        )
        event_url = f"/api/v1/sports/matches/{self.focus.id}/events/"
        payload = {
            "event_type": "goal",
            "minute": 77,
            "team": str(self.focus.home_team_id),
            "player": str(player.id),
            "description": "Gol de prueba",
        }
        self.client.force_authenticate(user=self.outsider)
        denied = self.client.post(event_url, payload, format="json")
        self.assertEqual(denied.status_code, 403, denied.content)

        self.client.force_authenticate(user=self.owner)
        created = self.client.post(event_url, payload, format="json")
        self.assertEqual(created.status_code, 201, created.content)
        event_id = created.data["id"]

        self.client.force_authenticate(user=self.level2)
        edited = self.client.patch(
            f"/api/v1/sports/match-events/{event_id}/",
            {"minute": 81},
            format="json",
        )
        self.assertEqual(edited.status_code, 200, edited.content)
        self.assertEqual(edited.data["minute"], 81)

        self.client.force_authenticate(user=self.outsider)
        denied_edit = self.client.patch(
            f"/api/v1/sports/match-events/{event_id}/",
            {"minute": 1},
            format="json",
        )
        self.assertEqual(denied_edit.status_code, 403, denied_edit.content)

        self.client.force_authenticate(user=self.level1)
        deleted = self.client.delete(f"/api/v1/sports/match-events/{event_id}/")
        self.assertEqual(deleted.status_code, 204, deleted.content)
        self.assertFalse(MatchEvent.objects.filter(pk=event_id).exists())

        home_team = next(team for team in self.teams if team.id == self.focus.home_team_id)
        roster_players = [player]
        for extra in range(5):
            roster_players.append(
                Player.objects.create(
                    first_name="Titular",
                    last_name=f"Extra {extra}",
                    jersey_number=30 + extra,
                    position="midfielder",
                    posted_by=self.owner,
                    team=home_team,
                    tournament=self.tournament,
                )
            )
        roster_url = f"/api/v1/sports/matches/{self.focus.id}/roster/"
        roster_payload = {
            "team": str(self.focus.home_team_id),
            "players": [
                {
                    "player": str(item.id),
                    "is_starter": True,
                    "position": item.position,
                    "jersey_number": item.jersey_number,
                }
                for item in roster_players
            ],
        }
        self.client.force_authenticate(user=self.outsider)
        denied_roster = self.client.post(roster_url, roster_payload, format="json")
        self.assertEqual(denied_roster.status_code, 403, denied_roster.content)

        self.client.force_authenticate(user=self.owner)
        roster = self.client.post(roster_url, roster_payload, format="json")
        self.assertEqual(roster.status_code, 201, roster.content)
        self.assertEqual(
            MatchLineup.objects.filter(match=self.focus, team_id=self.focus.home_team_id).count(),
            6,
        )

        self.client.force_authenticate(user=self.level2)
        cleared = self.client.delete(f"{roster_url}?team={self.focus.home_team_id}")
        self.assertEqual(cleared.status_code, 200, cleared.content)
        self.assertFalse(
            MatchLineup.objects.filter(match=self.focus, team_id=self.focus.home_team_id).exists()
        )

    def _sql_dump(self, captured):
        return "\n".join(query["sql"] for query in captured)
