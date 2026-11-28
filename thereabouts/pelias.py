"""A Pelias-compatible subset (/pelias/v1/reverse and /pelias/v1/search), for clients with
a Pelias venue provider and no Thereabouts one, such as Simple Location 6.x."""

# category_key/value -> Pelias taxonomy (https://github.com/pelias/pelias/wiki/Taxonomy-v1)
_BY_VALUE = {
    "restaurant": "food", "fast_food": "food", "cafe": "food", "ice_cream": "food", "food_court": "food",
    "bakery": "food", "bar": "nightlife", "pub": "nightlife", "nightclub": "nightlife", "biergarten": "nightlife",
    "hotel": "accommodation", "motel": "accommodation", "hostel": "accommodation", "guest_house": "accommodation",
    "camp_site": "accommodation", "school": "education", "university": "education", "college": "education",
    "library": "education", "kindergarten": "education", "hospital": "health", "clinic": "health",
    "pharmacy": "health", "doctors": "health", "dentist": "health", "place_of_worship": "religion",
    "townhall": "government", "courthouse": "government", "police": "government", "fire_station": "government",
    "post_office": "government", "bank": "finance", "cinema": "entertainment", "theatre": "entertainment",
    "museum": "entertainment", "gallery": "entertainment", "zoo": "entertainment", "aquarium": "entertainment",
    "theme_park": "entertainment", "arts_centre": "entertainment", "attraction": "entertainment",
    "park": "recreation", "playground": "recreation", "sports_centre": "recreation", "stadium": "recreation",
    "fitness_centre": "recreation", "golf_course": "recreation", "beach": "recreation", "peak": "recreation",
    "nature_reserve": "recreation", "aerodrome": "transport:air", "terminal": "transport:air",
    "station": "transport:rail", "halt": "transport:rail", "bus_station": "transport:bus",
    "ferry_terminal": "transport:sea", "fuel": "transport", "parking": "transport",
}
_BY_KEY = {"shop": "retail", "office": "professional", "craft": "professional", "tourism": "entertainment",
           "leisure": "recreation", "historic": "entertainment", "aeroway": "transport:air",
           "railway": "transport:rail", "natural": "recreation", "boundary": "recreation"}


def categories(card):
    cat = _BY_VALUE.get(card.get("category", "")) or _BY_KEY.get(card.get("category-key", ""))
    return [cat] if cat else []


def feature(card):
    uid = card["uid"]
    source, _, source_id = uid.partition(":")
    props = {
        "id": source_id, "gid": f"{source}:venue:{source_id}", "layer": "venue",
        "source": "openstreetmap" if source == "osm" else source, "source_id": source_id,
        "name": card["name"], "housenumber": card.get("street-number"), "street": card.get("street"),
        "postalcode": card.get("postal-code"), "locality": card.get("locality"), "region": card.get("region"),
        "region_a": card.get("region-code"), "country_a": card.get("country-code"),
        "category": categories(card),
        "distance": round(card["distance"] / 1000, 3) if "distance" in card else None,
        "addendum": {"osm": {k: v for k, v in {"website": card.get("url"), "phone": card.get("tel"),
                                               "wikipedia": card.get("wikipedia"),
                                               "opening_hours": card.get("opening-hours")}.items() if v}},
    }
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [card["longitude"], card["latitude"]]},
            "properties": {k: v for k, v in props.items() if v not in (None, "", [])}}


def collection(cards, attribution):
    return {"geocoding": {"version": "0.2", "attribution": attribution, "engine": {"name": "Thereabouts"}},
            "type": "FeatureCollection", "features": [feature(c) for c in cards]}
