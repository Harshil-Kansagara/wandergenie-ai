import re
import unicodedata
from itertools import zip_longest

from app.checks.distance import straight_km
from app.enums.diet import Diet
from app.models.location import BoundingBox
from app.models.place import Place

MAX_SIGHTS = 60
MAX_RESTAURANTS = 20
GRID_SIZE = 3
SAME_SIGHT_KM = 0.5
NOT_SIGHTS = {"beach_resort"}  # Geoapify lists them as beaches, but many are hotels


class PlaceRanker:
    """Chooses which places the model sees. No network calls."""

    def pick_sights(self, places: list[Place], box: BoundingBox) -> list[Place]:
        """Return up to MAX_SIGHTS places, with well-known ones (in Wikidata) first."""
        sights = [place for place in places if place.kind not in NOT_SIGHTS]
        places = self._without_same_sights(sights)
        known = [place for place in places if place.wikidata_id]
        others = [place for place in places if not place.wikidata_id]
        return self._spread_groups([known, others], box, MAX_SIGHTS)

    def pick_restaurants(
        self, places: list[Place], box: BoundingBox, diet: set[Diet] | None = None
    ) -> list[Place]:
        """Return up to MAX_RESTAURANTS places, with the best match for the diet first.

        A place that states "no" to any of the diets is never included.
        """
        if not diet:
            ranked = sorted(places, key=lambda p: not (p.diet_options or p.opening_hours))
            return self._spread(ranked, box, MAX_RESTAURANTS)

        groups: dict[int, list[Place]] = {}
        for place in sorted(places, key=lambda p: not p.opening_hours):
            answers = [place.diet_options.get(d) for d in diet]
            if False not in answers:
                groups.setdefault(answers.count(True), []).append(place)

        best_first = [groups[yes_count] for yes_count in sorted(groups, reverse=True)]
        return self._spread_groups(best_first, box, MAX_RESTAURANTS)

    def _without_same_sights(self, places: list[Place]) -> list[Place]:
        """Keep one entry for each sight. OpenStreetMap has "Fort Aguada" and "Aguada Fort"."""
        words = {place.id: self._words(place.name) for place in places}
        kept_ids: set[str] = set()
        wikidata_ids: set[str] = set()
        # The same sight always shares a word, so only those places have to be compared.
        by_word: dict[str, list[Place]] = {}

        # The first one stays: the entry that says more, or else the shorter name.
        for place in sorted(
            places, key=lambda p: (not p.wikidata_id, not p.opening_hours, len(words[p.id]))
        ):
            similar = [other for word in words[place.id] for other in by_word.get(word, [])]
            if place.wikidata_id in wikidata_ids or any(
                self._is_same_name(words[place.id], words[other.id])
                and straight_km(place, other) <= SAME_SIGHT_KM
                for other in similar
            ):
                continue
            kept_ids.add(place.id)
            for word in words[place.id]:
                by_word.setdefault(word, []).append(place)
            if place.wikidata_id:
                wikidata_ids.add(place.wikidata_id)
        return [place for place in places if place.id in kept_ids]

    def _is_same_name(self, first: frozenset[str], second: frozenset[str]) -> bool:
        """Also True if one name has all the words of the other, such as "Albert Hall Museum"."""
        common = first & second
        return first == second or (len(common) >= 2 and common in (first, second))

    def _words(self, name: str) -> frozenset[str]:
        """Return the words without capitals and accents."""
        letters = unicodedata.normalize("NFKD", name.casefold())
        plain = "".join(letter for letter in letters if not unicodedata.combining(letter))
        return frozenset(re.findall(r"\w+", plain))

    def _spread_groups(
        self, groups: list[list[Place]], box: BoundingBox, limit: int
    ) -> list[Place]:
        """Spread each group on its own, so a place never replaces one from a better group."""
        result: list[Place] = []
        for group in groups:
            result.extend(self._spread(group, box, limit - len(result)))
        return result

    def _spread(self, ranked: list[Place], box: BoundingBox, limit: int) -> list[Place]:
        """Return up to limit places, so that one busy area does not fill the list.

        Takes the best place from each cell of a grid, then the second best from each, and so on.
        """
        cells: list[list[Place]] = [[] for _ in range(GRID_SIZE * GRID_SIZE)]
        for place in ranked:
            column = self._cell(place.longitude, box.west, box.east)
            row = self._cell(place.latitude, box.south, box.north)
            cells[row * GRID_SIZE + column].append(place)

        rounds = zip_longest(*cells)
        return [place for one_round in rounds for place in one_round if place][:limit]

    def _cell(self, value: float, start: float, end: float) -> int:
        """Return the grid column or row. A value outside the box goes in the nearest one."""
        if start == end:
            return 0
        cell = int((value - start) / (end - start) * GRID_SIZE)
        return max(0, min(GRID_SIZE - 1, cell))
