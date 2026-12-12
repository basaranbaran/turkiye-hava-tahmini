"""Test edilen meteoroloji istasyonları (havalimanı METAR istasyonları).

Koordinat burada tutulmaz. Koordinat, indirilen METAR dosyasından okunur.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Istasyon:
    """Bir METAR istasyonu."""

    kod: str  # ICAO kodu
    ad: str


# Günlük yağış miktarı için NOAA GHCNh istasyonları. `kod` GHCNh kimliğidir.
# İstanbul Havalimanı dosyasında yağış miktarı yok. Ankara Esenboğa GHCNh listesinde yok.
# Bu iki şehir için aynı şehirdeki bir sinoptik istasyon seçildi.
YAGIS_ISTASYONLARI: tuple[Istasyon, ...] = (
    Istasyon("TUMU0017061", "İstanbul Sarıyer"),
    Istasyon("TUM00017130", "Ankara (merkez)"),
    Istasyon("TUI0000LTBJ", "İzmir Adnan Menderes"),
    Istasyon("TUI0000LTAI", "Antalya"),
    Istasyon("TUUR0017096", "Erzurum"),
)

ISTASYONLAR: tuple[Istasyon, ...] = (
    Istasyon("LTFM", "İstanbul Havalimanı"),
    Istasyon("LTAC", "Ankara Esenboğa"),
    Istasyon("LTBJ", "İzmir Adnan Menderes"),
    Istasyon("LTAI", "Antalya"),
    Istasyon("LTCE", "Erzurum"),
)

# Web sayfasında gösterilen istasyonlar. Geriye dönük test yalnız ISTASYONLAR'ı kullanır.
# Bodrum için ölçüm Milas-Bodrum Havalimanı'ndan gelir. Bu istasyon test edilmedi.
SITE_ISTASYONLARI: tuple[Istasyon, ...] = (
    *ISTASYONLAR[:3],
    Istasyon("LTFE", "Bodrum Milas Havalimanı"),
    *ISTASYONLAR[3:],
)
