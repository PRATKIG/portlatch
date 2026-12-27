"""An MCP server with two tools. Start it with: python examples/timetable.py"""

from typing import Literal

from portlatch import Server, ToolError

server = Server("timetable", "1.0.0", instructions="Times are local and use the 24-hour clock.")
TRAINS = {("Lyon", "Paris"): ["07:04", "09:34", "17:04"], ("Paris", "Lyon"): ["08:00", "18:30"]}


@server.tool(read_only=True)
def find_trains(origin: str, destination: str, after: str = "00:00") -> dict:
    """List direct trains between two cities.

    origin: city to leave from, for example Lyon
    destination: city to arrive in
    after: earliest departure as HH:MM
    """
    if (origin, destination) not in TRAINS:
        raise ToolError(f"No direct trains from {origin} to {destination}. Known cities: Lyon, Paris.")
    return {"departures": [t for t in TRAINS[origin, destination] if t >= after]}


@server.tool(destructive=False)
def book_seat(departure: str, travel_class: Literal["first", "second"] = "second") -> str:
    """Reserve one seat on a train."""
    print("this goes to stderr, not into the protocol")
    return f"Booked one {travel_class} class seat on the {departure} train."


if __name__ == "__main__":
    server.run()
