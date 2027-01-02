"""Depots. Codes are matched without regard to case."""

from zoneinfo import ZoneInfo


class Depot:
    __slots__ = ("code", "cutoff_hour", "tz")

    def __init__(self, code, tz, cutoff_hour):
        self.code = code
        self.tz = ZoneInfo(tz)
        self.cutoff_hour = cutoff_hour

    def __repr__(self):
        return f"Depot({self.code})"


def get(client, code):
    record = client.get("/depots/" + code.upper())
    return Depot(record["code"], record["tz"], int(record["cutoffHour"]))
