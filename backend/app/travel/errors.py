class TravelDataError(Exception):
    """Real travel data could not be fetched, or the destination cannot be used.

    The message may be shown to the user, so it says what went wrong and what to try. It never
    contains a URL, because Geoapify URLs contain the key.
    """
