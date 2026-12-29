import json
import os
import re
from pathlib import Path

import requests


MOVIES_FILE = Path("movies_list.txt")
DATA_FILE = Path("movies_data.json")
WATCHMODE_URL = "https://api.watchmode.com/v1"
WIKIDATA_URL = "https://query.wikidata.org/sparql"
SUFFIX_PATTERN = re.compile(r"\s*-\s*(?:watchlist|unranked)\s*$", re.IGNORECASE)
YEAR_PATTERN = re.compile(r"(.+?)[\s:(]+((?:18|19|20)\d{2})\)?$")


def clean_movie_name(name):
    return SUFFIX_PATTERN.sub("", name).strip()


def watchmode_get(endpoint, api_key, **params):
    response = requests.get(
        f"{WATCHMODE_URL}/{endpoint}/",
        params=params,
        headers={"X-API-Key": api_key},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def search_movie(movie_name, api_key):
    year_match = YEAR_PATTERN.fullmatch(movie_name)
    title, year = year_match.groups() if year_match else (movie_name, None)
    results = watchmode_get(
        "search",
        api_key,
        search_field="name",
        search_value=title,
        types="movie,tv_movie",
    ).get("title_results", [])
    if not year:
        return next(iter(results), None)

    # A trailing number can also be part of the title, as in Blade Runner 2049.
    return next(
        (result for result in results if result.get("name", "").casefold() == movie_name.casefold()),
        next((result for result in results if str(result.get("year")) == year), None),
    )


def get_studio_and_subjects(imdb_id):
    """Use Wikidata's production companies and main subjects, keyed by IMDb ID."""
    if not re.fullmatch(r"tt\d+", imdb_id or ""):
        return None, []

    query = f"""
        SELECT DISTINCT ?kind ?label WHERE {{
            ?film wdt:P345 "{imdb_id}" .
            {{ ?film wdt:P272 ?item . BIND("studio" AS ?kind) }}
            UNION
            {{ ?film wdt:P921 ?item . BIND("subject" AS ?kind) }}
            ?item rdfs:label ?label .
            FILTER(LANG(?label) = "en")
        }}
        ORDER BY ?kind ?label
    """
    try:
        response = requests.get(
            WIKIDATA_URL,
            params={"query": query, "format": "json"},
            headers={"User-Agent": "RankingsMovieData/1.0 (https://github.com/mcv-s/rankings)"},
            timeout=10,
        )
        response.raise_for_status()
        rows = response.json()["results"]["bindings"]
    except (requests.RequestException, KeyError) as error:
        print(f"  WARNING: Wikidata lookup failed ({type(error).__name__}).")
        return None, []

    studios = []
    subjects = []
    for row in rows:
        labels = studios if row["kind"]["value"] == "studio" else subjects
        labels.append(row["label"]["value"])
    return ", ".join(studios) or None, subjects


def get_movie_metadata(movie_name, api_key):
    result = search_movie(movie_name, api_key)
    if not result or not result.get("id"):
        return None

    details = watchmode_get(f"title/{result['id']}/details", api_key)
    poster = details.get("posterLarge") or details.get("poster")
    genres = details.get("genre_names") or []
    rating = details.get("user_rating")
    if isinstance(rating, bool) or not isinstance(rating, (int, float)) or not 0 <= rating <= 10:
        rating = None
    studio, subjects = get_studio_and_subjects(
        details.get("imdb_id") or result.get("imdb_id")
    )

    return {
        "description": details.get("plot_overview"),
        "poster": poster.split("?", 1)[0] if poster else None,
        "release_date": details.get("release_date") or details.get("year"),
        "genres": genres,
        "rating": rating,
        "rating_source": "Watchmode" if rating is not None else None,
        "studio": studio,
        "tags": list(dict.fromkeys(tag.lower() for tag in (subjects or genres))),
    }


def main():
    api_key = os.environ.get("API_KEY")
    if not api_key:
        raise SystemExit("ERROR: API_KEY environment variable is not set.")

    try:
        movies = MOVIES_FILE.read_text(encoding="utf-8").splitlines()
        existing = json.loads(DATA_FILE.read_text(encoding="utf-8")) if DATA_FILE.exists() else {}
    except (OSError, ValueError) as error:
        raise SystemExit(f"ERROR: Could not read movie files: {error}") from error
    if not isinstance(existing, dict):
        raise SystemExit("ERROR: movies_data.json must contain a JSON object.")

    movie_data = {clean_movie_name(title): details for title, details in existing.items()}
    known_titles = {title.casefold() for title in movie_data}
    for line in movies:
        title = clean_movie_name(line)
        if not title or title.casefold() in known_titles:
            continue
        print(f"Looking up: {title}")
        try:
            metadata = get_movie_metadata(title, api_key)
        except requests.RequestException as error:
            print(f"  ERROR: Watchmode request failed ({type(error).__name__}).")
            continue
        if metadata is None:
            print(f"  WARNING: Could not find '{title}'")
            continue
        movie_data[title] = metadata
        known_titles.add(title.casefold())
        print("  Added successfully.")

    if movie_data != existing or not DATA_FILE.exists():
        with DATA_FILE.open("w", encoding="utf-8", newline="\n") as file:
            json.dump(movie_data, file, indent=2, ensure_ascii=False)
            file.write("\n")
    print(f"Total movies in JSON: {len(movie_data)}")


if __name__ == "__main__":
    main()
