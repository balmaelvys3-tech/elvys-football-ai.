"""Contexte météo pré-match optionnel via Open-Meteo.

Aucune géolocalisation n'est devinée : sans coordonnées de stade fournies
par la donnée du match, le module retourne explicitement indisponible.
La météo est descriptive et n'ajuste pas les probabilités du modèle.
"""
from datetime import date
from functools import lru_cache
import math

import requests

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
TIMEOUT_SECONDS = 8


@lru_cache(maxsize=256)
def _fetch_daily(latitude, longitude, target_date):
    response = requests.get(
        OPEN_METEO_URL,
        params={
            "latitude": latitude,
            "longitude": longitude,
            "daily": (
                "temperature_2m_mean,precipitation_sum,"
                "precipitation_probability_max,wind_speed_10m_max"
            ),
            "start_date": target_date,
            "end_date": target_date,
            "timezone": "auto"
        },
        timeout=TIMEOUT_SECONDS
    )
    response.raise_for_status()
    return response.json()


def _number(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def derive_weather_context(fixture, get_json=None):
    fixture = fixture or {}
    def first_present(*keys):
        for key in keys:
            if fixture.get(key) is not None and fixture.get(key) != "":
                return fixture.get(key)
        return None

    latitude = _number(first_present(
        "latitude", "lat", "venue_latitude", "venue_lat"
    ))
    longitude = _number(first_present(
        "longitude", "lon", "venue_longitude", "venue_lon"
    ))
    if latitude is None or longitude is None:
        return {
            "available": False,
            "status": "missing_stadium_coordinates",
            "note": "Coordonnées du stade absentes ; aucune météo n'est supposée."
        }
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return {
            "available": False,
            "status": "invalid_coordinates",
            "note": "Coordonnées du stade invalides."
        }

    raw_date = str(fixture.get("date") or "")[:10]
    try:
        target_date = date.fromisoformat(raw_date)
    except ValueError:
        return {
            "available": False,
            "status": "invalid_match_date",
            "note": "Date du match invalide pour la météo."
        }

    try:
        if get_json is None:
            payload = _fetch_daily(
                round(latitude, 4), round(longitude, 4), target_date.isoformat()
            )
        else:
            payload = get_json({
                "latitude": latitude,
                "longitude": longitude,
                "daily": (
                    "temperature_2m_mean,precipitation_sum,"
                    "precipitation_probability_max,wind_speed_10m_max"
                ),
                "start_date": target_date.isoformat(),
                "end_date": target_date.isoformat(),
                "timezone": "auto"
            })
        daily = payload.get("daily") or {}
        times = daily.get("time") or []
        if target_date.isoformat() not in times:
            return {
                "available": False,
                "status": "forecast_unavailable",
                "note": "Prévision météo indisponible pour cette date."
            }
        index = times.index(target_date.isoformat())

        def at(name):
            values = daily.get(name) or []
            return values[index] if index < len(values) else None

        return {
            "available": True,
            "status": "forecast",
            "date": target_date.isoformat(),
            "temperature_mean_c": at("temperature_2m_mean"),
            "precipitation_mm": at("precipitation_sum"),
            "precipitation_probability_max_pct": at("precipitation_probability_max"),
            "wind_speed_max_kmh": at("wind_speed_10m_max"),
            "provider": "Open-Meteo",
            "attribution": "Weather data by Open-Meteo.com",
            "note": (
                "Prévision journalière au point géographique fourni, "
                "pas une mesure exacte sur la pelouse. Affichée à titre "
                "informatif ; non intégrée aux probabilités."
            )
        }
    except (requests.RequestException, ValueError, TypeError, KeyError) as exc:
        return {
            "available": False,
            "status": "provider_error",
            "note": f"Prévision météo momentanément indisponible ({type(exc).__name__})."
        }
