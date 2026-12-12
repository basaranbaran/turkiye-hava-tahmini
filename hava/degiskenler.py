"""Test edilen hava değişkenleri."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Degisken:
    """Bir hava değişkeninin veri alanları ve değer sınırları."""

    ad: str  # komut satırındaki ad
    baslik: str
    birim: str
    metar_alani: str  # IEM METAR alanı
    nwp_alani: str  # Open-Meteo değişkeni
    alt_sinir: float | None = None
    ust_sinir: float | None = None
    ikili: bool = False  # hedef 0/1 olay mı (Brier puanı kullanılır)


SICAKLIK = Degisken("sicaklik", "Sıcaklık", "°C", "tmpc", "temperature_2m")
RUZGAR = Degisken("ruzgar", "Rüzgâr hızı", "km/sa", "sknt", "wind_speed_10m", alt_sinir=0.0)
YAGIS = Degisken(
    "yagis",
    "Yağış olayı (ölçüm anında yağış var/yok)",
    "olasılık",
    "wxcodes",
    "precipitation",
    alt_sinir=0.0,
    ust_sinir=1.0,
    ikili=True,
)

DEGISKENLER: dict[str, Degisken] = {d.ad: d for d in (SICAKLIK, RUZGAR, YAGIS)}
