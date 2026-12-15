from utils.geocoding import describe_place

MCD = {
    "category": "amenity", "type": "fast_food", "name": "McDonald's",
    "address": {"amenity": "McDonald's", "house_number": "6035", "road": "South Park Avenue",
                "municipality": "Town of Hamburg", "county": "Erie County", "state": "New York",
                "ISO3166-2-lvl4": "US-NY", "postcode": "14075", "country": "United States", "country_code": "us"},
}


def test_business_with_good_accuracy():
    assert describe_place(MCD, 11) == "**McDonald's**\n6035 South Park Avenue, Hamburg, NY"


def test_unknown_accuracy_treated_as_precise():
    assert describe_place(MCD, None).startswith("**McDonald's**")


def test_poor_accuracy_names_only_the_street():
    assert describe_place(MCD, 300) == "near South Park Avenue, Hamburg, NY"


def test_house_on_a_street():
    data = {"category": "building", "type": "house", "name": "",
            "address": {"house_number": "12", "road": "Main Street", "city": "Buffalo",
                        "state": "New York", "ISO3166-2-lvl4": "US-NY", "country_code": "us"}}
    assert describe_place(data, 10) == "12 Main Street, Buffalo, NY"


def test_on_a_road():
    data = {"category": "highway", "type": "primary", "name": "Route 20",
            "address": {"road": "Route 20", "hamlet": "Scranton", "municipality": "Town of Hamburg",
                        "state": "New York", "ISO3166-2-lvl4": "US-NY", "country_code": "us"}}
    assert describe_place(data, 10) == "Route 20, Hamburg, NY"


def test_outside_us_uses_state_name():
    data = {"category": "amenity", "type": "cafe", "name": "Tim Hortons",
            "address": {"amenity": "Tim Hortons", "road": "Queen Street", "city": "Toronto",
                        "state": "Ontario", "country_code": "ca"}}
    assert describe_place(data, 10) == "**Tim Hortons**\nQueen Street, Toronto, Ontario"


def test_nothing_useful_falls_back_to_display_name():
    assert describe_place({"address": {}, "display_name": "Somewhere"}, 10) == "Somewhere"
