# 2. Geoapify for locations and places

Status: accepted, 2026-12-26. Updated 2026-12-28 with the minimum search area.

## Context

The agent needs coordinates and real places for any destination, from a service that is free and allows
use in an app. OpenStreetMap has the data, but there are several ways to reach it. In December 2026 we
tried these with Goa, Jaipur and Lisbon:

- **Open-Meteo geocoding:** the first result for "Goa" was Genoa, Italy.
- **Nominatim and the main Overpass server:** Nominatim found Goa correctly, but it only finds
  locations. The Overpass server is meant for the OpenStreetMap community, discourages apps, and refused
  our requests.
- **Dresel's Overpass server:** allowed for apps, and found 15 of 16 well-known sights in Goa and Jaipur.
  It is a small shared server, with a different address for each continent, and one search timed out.
- **Geoapify:** one address for the whole world, and quick answers. It keeps the original OpenStreetMap
  tags, such as diet and opening hours. It found 13 of the 16 sights, one fewer than our target of 14.

## Decision

Use Geoapify for both locations and places, and accept that some sights are missing. One reliable service
is worth more to us than two extra sights. Open-Meteo is still used for weather.

Only `GeoapifyPlaceSource` and `PlaceMapper` know about Geoapify. The rest of the app uses the
`PlaceSource` interface.

## Consequences

- One service, one key and one set of errors to handle, for every country.
- Place IDs are still OpenStreetMap IDs, so another OpenStreetMap service could replace Geoapify later.
- Some famous places are missing. Splitting full searches, described below, found one of the three sights
  that the test missed. That makes 14 of 16, which is our target. Se Cathedral and Mangeshi Temple in Goa
  are still not found.
- Geoapify does not sort by importance, so we rank places ourselves. A Wikidata link is our only sign that
  a place is well known.
- The area Geoapify gives for a small town can be too small for a trip. For Ooty it was about 9 by 9 km,
  with one well-known sight. We search at least 40 by 40 km around a city or town, about the size of
  Jaipur, so nearby places such as Coonoor are found too. States and islands keep their own area.
- Near a border, the wider area can include places in the next state or country. We do not filter them out
  or tell the user.
- A search returns at most 500 places. A full search is split into four once, so a very busy area can
  still miss some.
- The free plan allows 3,000 credits a day and 5 requests a second. We save results for 30 days and
  send one request at a time, so a new destination takes a few seconds and data can be a month old.
- A new and very busy area can need 40 requests, which we estimate at 1,000 credits. A public demo needs a
  limit on new destinations.
- The key is part of every URL, so URLs must never be logged or shown in errors.
- The app must show "Powered by Geoapify" and credit OpenStreetMap.
- Check Geoapify's terms before using the free plan in a paid project.
