"""
Weather MCP Entry
"""

import httpx
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("weather")

_GET_WEATHER_DESCRIPTION = (
    "Get the current weather for a location by name (city, or city plus "
    "region/country if the name is ambiguous)."
)

# WMO weather interpretation codes, as used by Open-Meteo.
_WEATHER_CODES = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "depositing rime fog",
    51: "light drizzle",
    53: "moderate drizzle",
    55: "dense drizzle",
    56: "light freezing drizzle",
    57: "dense freezing drizzle",
    61: "slight rain",
    63: "moderate rain",
    65: "heavy rain",
    66: "light freezing rain",
    67: "heavy freezing rain",
    71: "slight snow fall",
    73: "moderate snow fall",
    75: "heavy snow fall",
    77: "snow grains",
    80: "slight rain showers",
    81: "moderate rain showers",
    82: "violent rain showers",
    85: "slight snow showers",
    86: "heavy snow showers",
    95: "thunderstorm",
    96: "thunderstorm with slight hail",
    99: "thunderstorm with heavy hail",
}


def _geocode(location: str) -> tuple[float, float, str] | None:
    response = httpx.get(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={"name": location, "count": 1},
        timeout=10,
    )
    response.raise_for_status()
    results = response.json().get("results")
    if not results:
        return None
    match = results[0]
    label = match["name"]
    if match.get("admin1"):
        label += f", {match['admin1']}"
    if match.get("country"):
        label += f", {match['country']}"
    return match["latitude"], match["longitude"], label


@mcp.tool(description=_GET_WEATHER_DESCRIPTION)
def get_weather(location: str) -> str:
    """
    Get the current weather for a location by name.

    Args:
        - location (str): city name, optionally with region/country if
          ambiguous (e.g. "Waterloo, Canada" vs "Waterloo, Iowa").

    Returns:
        - A short natural-language weather summary, or an error message.
    """
    try:
        geocoded = _geocode(location)
    except httpx.HTTPError:
        return "Could not reach the weather service."
    if geocoded is None:
        return f"Could not find a location matching '{location}'."
    latitude, longitude, label = geocoded

    try:
        response = httpx.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": latitude,
                "longitude": longitude,
                "current": "temperature_2m,weather_code,wind_speed_10m,relative_humidity_2m",
            },
            timeout=10,
        )
        response.raise_for_status()
    except httpx.HTTPError:
        return "Could not reach the weather service."

    current = response.json().get("current")
    if not current:
        return f"Weather data isn't available for {label} right now."

    condition = _WEATHER_CODES.get(current.get("weather_code"), "unknown conditions")
    # Rounded to whole numbers and spelled out, not symbols - this is read
    # aloud by TTS, and a decimal glued directly to a symbol (e.g. "23.3°C")
    # confuses the phonemizer into pausing mid-number instead of saying
    # "point". Whole-degree precision also just reads as more natural
    # spoken weather ("23 degrees", not "23.3 degrees").
    temperature = round(current.get("temperature_2m", 0))
    wind = round(current.get("wind_speed_10m", 0))
    humidity = round(current.get("relative_humidity_2m", 0))

    return (
        f"It's currently {temperature} degrees Celsius and {condition} in {label}, "
        f"with wind at {wind} kilometers per hour and {humidity} percent humidity."
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
