from swapping import Clock

from cambista.api.rate_limit import RequestLimit


def test_the_address_seen_longest_ago_is_forgotten_when_there_is_no_room_for_another() -> None:
    requests = RequestLimit(limit=1, window_seconds=60, max_addresses=2, clock=Clock())

    assert [requests.admits(address) for address in ("first", "second", "first")] == [True, True, False]
    assert requests.admits("third")
    assert not requests.admits("first")
    assert requests.admits("second")


def test_only_as_many_addresses_as_configured_are_kept() -> None:
    requests = RequestLimit(limit=120, window_seconds=60, max_addresses=100, clock=Clock())

    for number in range(10_000):
        requests.admits(str(number))

    assert len(requests) == 100
