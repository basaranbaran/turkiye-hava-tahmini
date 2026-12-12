"""Veri indirme ve hazırlama.

Üç kaynak kullanılır:
- Saatlik ölçüm: Iowa State IEM METAR arşivi (havalimanı istasyonları).
- Günlük yağış miktarı: NOAA GHCNh arşivi (06:00 UTC raporundaki 24 saatlik toplam).
- Sayısal hava tahmini (NWP): Open-Meteo Previous Runs API. Her saat için,
  o saatten 1..7 gün önce yayımlanmış tahmini verir.

Bütün zamanlar UTC'dir ve saat dilimi bilgisi taşımaz.
"""

from __future__ import annotations

import io
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TextIO

import numpy as np
import pandas as pd

IEM_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
ONCEKI_TAHMIN_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
GUNCEL_TAHMIN_URL = "https://api.open-meteo.com/v1/forecast"
EK_NWP_ALANLARI = {
    "weather_code": "hava_kodu",
    "precipitation_probability": "yagis_olasiligi",
    "precipitation": "yagis",
    "wind_speed_10m": "ruzgar",
    "is_day": "gunduz",
}
ONGORU_GUNLERI: tuple[int, ...] = (1, 2, 3, 4, 5, 6, 7)
METAR_ALANLARI: tuple[str, ...] = ("tmpc", "sknt", "wxcodes")
NWP_ALANLARI: tuple[str, ...] = ("temperature_2m", "wind_speed_10m", "precipitation")
KNOT_KMSA = 1.852
GUN_SAAT = 24
GHCNH_URL = (
    "https://www.ncei.noaa.gov/oa/global-historical-climatology-network/hourly/access/"
    "by-year/{yil}/psv/GHCNh_{kimlik}_{yil}.psv"
)
YAGIS_RAPOR_SAATI = 6  # UTC; 24 saatlik yağış toplamı bu saatte bildirilir
_GHCNH_SUTUNLARI = ("DATE", "LATITUDE", "LONGITUDE", "ELEVATION", "precipitation_24_hour")
_KULLANICI_AJANI = "turkiye-hava-tahmini/0.1"
_GECICI_HATALAR = (429, 500, 502, 503, 504)
_IEM_ARA_BEKLEME = 6.0  # saniye
# Yağış bildiren METAR kodu: isteğe bağlı şiddet (-/+), isteğe bağlı SH/TS/FZ, sonra yağış türleri.
# VCSH (çevrede sağanak), BLSN (savrulan kar), TS (yağışsız oraj) ve sis kodları eşleşmez.
_YAGIS_KODU = re.compile(r"^[-+]?(?:SH|TS|FZ)?(?:DZ|RA|SN|SG|IC|PL|GR|GS|UP)+$")


@dataclass(frozen=True)
class Konum:
    """İstasyonun konumu."""

    enlem: float
    boylam: float
    rakim: float


def _indir(url: str, deneme: int = 5, bekleme: float = 10.0) -> str:
    """URL'yi indirir. Hız sınırı ya da geçici hata yanıtında bekler, yeniden dener."""
    son_hata = "bilinmiyor"
    for sira in range(deneme):
        istek = urllib.request.Request(url, headers={"User-Agent": _KULLANICI_AJANI})
        try:
            with urllib.request.urlopen(istek, timeout=90) as yanit:
                metin: str = yanit.read().decode("utf-8")
        except urllib.error.HTTPError as hata:
            if hata.code not in _GECICI_HATALAR:
                raise
            son_hata = f"HTTP {hata.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError) as hata:
            # Okuma zaman aşımı URLError'a sarılmaz; ayrıca yakalanır.
            son_hata = str(getattr(hata, "reason", hata)) or type(hata).__name__
        else:
            if not metin.startswith("Too many requests"):
                return metin
            son_hata = "hız sınırı"
        time.sleep(bekleme * (sira + 1))
    raise RuntimeError(f"İndirilemedi ({son_hata}): {url}")


def _sutunlar_var(yol: Path, sutunlar: Iterable[str]) -> bool:
    """CSV dosyasının başlığında istenen sütunların hepsi var mı?"""
    with yol.open(encoding="utf-8") as dosya:
        baslik = dosya.readline().strip().split(",")
    return set(sutunlar) <= set(baslik)


def yagis_kodu_mu(kodlar: object) -> float:
    """METAR hava olayı kodlarında yağış varsa 1.0, yoksa 0.0 döner."""
    if not isinstance(kodlar, str):
        return 0.0
    return float(any(_YAGIS_KODU.match(kod) for kod in kodlar.split()))


def metar_metni(
    kod: str, baslangic: date, bitis: date, alanlar: tuple[str, ...] = METAR_ALANLARI
) -> str:
    """İstasyonun METAR ölçümlerini CSV metni olarak indirir. `bitis` günü dahil değildir."""
    parametreler: dict[str, str | int | list[str]] = {
        "station": kod,
        "data": list(alanlar),
        "year1": baslangic.year,
        "month1": baslangic.month,
        "day1": baslangic.day,
        "year2": bitis.year,
        "month2": bitis.month,
        "day2": bitis.day,
        "tz": "Etc/UTC",
        "format": "onlycomma",
        "latlon": "yes",
        "elev": "yes",
        "missing": "M",
        "trace": "T",
        "direct": "no",
        "report_type": "3",
    }
    metin = _indir(f"{IEM_URL}?{urllib.parse.urlencode(parametreler, doseq=True)}")
    if not metin.startswith("station,valid"):
        raise RuntimeError(f"{kod} için beklenmeyen METAR yanıtı: {metin[:120]}")
    if metin.count("\n") < 2:
        raise RuntimeError(f"{kod} için METAR ölçümü bulunamadı.")
    return metin


def metar_indir(kod: str, baslangic: date, bitis: date, klasor: Path) -> Path:
    """METAR ölçümlerini dosyaya indirir. Dosya bütün alanları içeriyorsa yeniden indirmez."""
    yol = klasor / f"metar_{kod}_{baslangic}_{bitis}.csv"
    if yol.exists() and _sutunlar_var(yol, METAR_ALANLARI):
        return yol
    metin = metar_metni(kod, baslangic, bitis)
    klasor.mkdir(parents=True, exist_ok=True)
    yol.write_text(metin, encoding="utf-8")
    time.sleep(_IEM_ARA_BEKLEME)  # IEM art arda gelen istekleri reddeder
    return yol


def metar_saatlik(kaynak: Path | TextIO, alan: str = "tmpc") -> tuple[pd.Series, Konum]:
    """METAR CSV'sindeki bir alanı tam saatlik seriye çevirir. Eksik saat NaN kalır.

    - tmpc: sıcaklık, °C.
    - sknt: rüzgâr hızı; knot değeri km/sa birimine çevrilir.
    - wxcodes: ölçüm anında yağış varsa 1.0, yoksa 0.0.
    """
    tablo = pd.read_csv(kaynak, na_values=["M"])
    zaman = pd.to_datetime(tablo["valid"]).dt.round("h")
    if alan == "wxcodes":
        olay = tablo["wxcodes"].map(yagis_kodu_mu).astype(np.float64)
        if "tmpc" in tablo.columns:
            olay[tablo["tmpc"].isna()] = np.nan  # ölçümün kendisi eksik
        seri = olay.groupby(zaman).max()
    else:
        deger = pd.to_numeric(tablo[alan], errors="coerce")
        if alan == "sknt":
            deger = deger * KNOT_KMSA
        seri = deger.groupby(zaman).mean()
    tam_saatler = pd.date_range(seri.index.min(), seri.index.max(), freq="h")
    seri = seri.reindex(tam_saatler)
    seri.name = "olcum"
    konum = Konum(
        enlem=float(tablo["lat"].iloc[0]),
        boylam=float(tablo["lon"].iloc[0]),
        rakim=float(tablo["elevation"].iloc[0]),
    )
    return seri, konum


def _nwp_sutunlari(alanlar: Iterable[str], gunler: tuple[int, ...]) -> list[str]:
    """Dosyadaki NWP sütun adları: <alan>_g0 ve <alan>_gK."""
    return [f"{alan}_g{gun}" for alan in alanlar for gun in (0, *gunler)]


def _nwp_tablosu(
    parametreler: dict[str, str | float], alanlar: tuple[str, ...], gunler: tuple[int, ...]
) -> pd.DataFrame:
    """Open-Meteo'dan NWP verisini indirir. Sütunlar: zaman, <alan>_g0, <alan>_gK."""
    degiskenler = [
        ad for alan in alanlar for ad in (alan, *(f"{alan}_previous_day{g}" for g in gunler))
    ]
    sorgu = urllib.parse.urlencode({**parametreler, "hourly": ",".join(degiskenler)})
    veri = json.loads(_indir(f"{ONCEKI_TAHMIN_URL}?{sorgu}"))
    if "hourly" not in veri:
        raise RuntimeError(f"NWP yanıtı hatalı: {veri.get('reason', veri)}")
    saatlik = veri["hourly"]
    sutunlar: dict[str, list[float | None] | list[str]] = {"zaman": saatlik["time"]}
    for alan in alanlar:
        sutunlar[f"{alan}_g0"] = saatlik[alan]
        for gun in gunler:
            sutunlar[f"{alan}_g{gun}"] = saatlik[f"{alan}_previous_day{gun}"]
    return pd.DataFrame(sutunlar)


def nwp_indir(
    kod: str,
    konum: Konum,
    baslangic: date,
    bitis: date,
    klasor: Path,
    alanlar: tuple[str, ...] = NWP_ALANLARI,
) -> Path:
    """Arşivlenmiş NWP tahminlerini indirir. Dosya istenen alanları içeriyorsa yeniden indirmez.

    Sütunlar: <alan>_g0 = en güncel tahmin, <alan>_gK = K gün önce yayımlanmış tahmin.
    Birimler: sıcaklık °C, rüzgâr km/sa, yağış mm/sa.
    """
    yol = klasor / f"nwp_{kod}_{baslangic}_{bitis}.csv"
    if yol.exists() and _sutunlar_var(yol, _nwp_sutunlari(alanlar, ONGORU_GUNLERI)):
        return yol
    parametreler: dict[str, str | float] = {
        "latitude": konum.enlem,
        "longitude": konum.boylam,
        "start_date": baslangic.isoformat(),
        "end_date": bitis.isoformat(),
        "timezone": "GMT",
    }
    tablo = _nwp_tablosu(parametreler, alanlar, ONGORU_GUNLERI)
    klasor.mkdir(parents=True, exist_ok=True)
    tablo.to_csv(yol, index=False)
    return yol


def ghcnh_sabah_raporlari(metin: str) -> pd.DataFrame:
    """GHCNh yıl dosyasından (PSV metni) 06:00 UTC raporlarını ayıklar.

    Sütunlar: zaman, yagis_24s (mm; grup yoksa NaN), enlem, boylam, rakim.
    """
    tablo = pd.read_csv(io.StringIO(metin), sep="|", usecols=list(_GHCNH_SUTUNLARI), dtype=str)
    zaman = pd.to_datetime(tablo["DATE"])
    secili = (zaman.dt.hour == YAGIS_RAPOR_SAATI) & (zaman.dt.minute == 0)
    return pd.DataFrame(
        {
            "zaman": zaman[secili],
            "yagis_24s": pd.to_numeric(tablo.loc[secili, "precipitation_24_hour"], errors="coerce"),
            "enlem": pd.to_numeric(tablo.loc[secili, "LATITUDE"], errors="coerce"),
            "boylam": pd.to_numeric(tablo.loc[secili, "LONGITUDE"], errors="coerce"),
            "rakim": pd.to_numeric(tablo.loc[secili, "ELEVATION"], errors="coerce"),
        }
    ).reset_index(drop=True)


def ghcnh_indir(kimlik: str, ilk_yil: int, son_yil: int, klasor: Path) -> Path:
    """NOAA GHCNh yıl dosyalarını indirir, yalnız 06:00 UTC raporlarını dosyaya yazar.

    Yıl dosyaları büyüktür (5-15 MB) ve saklanmaz. Dosya varsa yeniden indirmez.
    """
    yol = klasor / f"ghcnh_{kimlik}_{ilk_yil}_{son_yil}.csv"
    if yol.exists():
        return yol
    parcalar = [
        ghcnh_sabah_raporlari(_indir(GHCNH_URL.format(yil=yil, kimlik=kimlik)))
        for yil in range(ilk_yil, son_yil + 1)
    ]
    klasor.mkdir(parents=True, exist_ok=True)
    pd.concat(parcalar, ignore_index=True).to_csv(yol, index=False)
    return yol


def gunluk_yagis(yol: Path) -> tuple[pd.Series, Konum]:
    """06:00 UTC raporlarındaki 24 saatlik yağış toplamını günlük seriye çevirir.

    İndeks, 24 saatlik pencerenin bittiği gündür. İstasyonlar kuru günde yağış
    grubunu göndermez. Bu yüzden rapor var ama yağış grubu yoksa değer 0 sayılır.
    Rapor hiç yoksa değer NaN kalır.
    """
    tablo = pd.read_csv(yol, parse_dates=["zaman"])
    seri = tablo.groupby(tablo["zaman"].dt.normalize())["yagis_24s"].max().fillna(0.0)
    seri = seri.reindex(pd.date_range(seri.index.min(), seri.index.max(), freq="D"))
    seri.name = "yagis"
    konum = Konum(
        enlem=float(tablo["enlem"].iloc[-1]),
        boylam=float(tablo["boylam"].iloc[-1]),
        rakim=float(tablo["rakim"].iloc[-1]),
    )
    return seri, konum


def gunluk_topla(saatlik: pd.DataFrame, bitis_saati: int = YAGIS_RAPOR_SAATI) -> pd.DataFrame:
    """Saatlik yağışı 24 saatlik pencerelere toplar. Pencere `bitis_saati` UTC'de biter.

    Saatlik değer, o saatte biten bir saatin yağışıdır. İndeks pencerenin bittiği
    gündür. 24 saatinden biri eksik olan pencere NaN olur.
    """
    kaydirilmis = saatlik.index - pd.Timedelta(hours=bitis_saati, seconds=1)
    bitis_gunu = kaydirilmis.floor("D") + pd.Timedelta(days=1)
    return saatlik.groupby(bitis_gunu).sum(min_count=GUN_SAAT)


def nwp_oku(yol: Path, alan: str = "temperature_2m") -> pd.DataFrame:
    """NWP dosyasından bir alanı okur. Sütunlar g0..g7, indeks saatliktir."""
    tablo = pd.read_csv(yol, parse_dates=["zaman"], index_col="zaman")
    adlar = {f"{alan}_g{gun}": f"g{gun}" for gun in (0, *ONGORU_GUNLERI)}
    return tablo[list(adlar)].rename(columns=adlar)


def nwp_donem(
    konum: Konum, baslangic: date, bitis: date, alan: str = "temperature_2m"
) -> pd.DataFrame:
    """Bir dönemin arşivlenmiş NWP tahminlerini dosyaya yazmadan indirir.

    Sütunlar g0..g7, indeks saatliktir. `bitis` günü dahildir.
    """
    parametreler: dict[str, str | float] = {
        "latitude": konum.enlem,
        "longitude": konum.boylam,
        "start_date": baslangic.isoformat(),
        "end_date": bitis.isoformat(),
        "timezone": "GMT",
    }
    tablo = _nwp_tablosu(parametreler, (alan,), ONGORU_GUNLERI)
    tablo["zaman"] = pd.to_datetime(tablo["zaman"])
    adlar = {f"{alan}_g{gun}": f"g{gun}" for gun in (0, *ONGORU_GUNLERI)}
    return tablo.set_index("zaman").rename(columns=adlar)


def nwp_model_tablolari(
    saatlik: dict[str, list[float | None] | list[str]],
    modeller: tuple[str, ...],
    alan: str = "temperature_2m",
) -> dict[str, pd.DataFrame]:
    """Open-Meteo'nun çok modelli yanıtını modele göre ayırır. Sütunlar g1..g7, indeks saatliktir.

    Bir modelin arşivinde olmayan öngörü günü NaN sütunu olur. Tek model istenirse
    Open-Meteo sütun adına model ekini koymaz; bu durum da okunur.
    """
    zaman = pd.to_datetime(saatlik["time"])
    tablolar: dict[str, pd.DataFrame] = {}
    for model in modeller:
        sutunlar: dict[str, np.ndarray] = {}
        for gun in ONGORU_GUNLERI:
            ad = f"{alan}_previous_day{gun}"
            degerler = saatlik.get(f"{ad}_{model}")
            if degerler is None and len(modeller) == 1:
                degerler = saatlik.get(ad)
            sutunlar[f"g{gun}"] = (
                np.full(zaman.size, np.nan)
                if degerler is None
                else np.array(degerler, dtype=np.float64)
            )
        tablolar[model] = pd.DataFrame(sutunlar, index=zaman)
    return tablolar


def nwp_modeller_donem(
    konum: Konum,
    baslangic: date,
    bitis: date,
    modeller: tuple[str, ...],
    alan: str = "temperature_2m",
) -> dict[str, pd.DataFrame]:
    """Birden çok NWP modelinin arşivlenmiş tahminlerini tek istekle indirir.

    Anahtar Open-Meteo model adıdır (örnek: ecmwf_ifs025). `bitis` günü dahildir.
    """
    sorgu = urllib.parse.urlencode(
        {
            "latitude": konum.enlem,
            "longitude": konum.boylam,
            "start_date": baslangic.isoformat(),
            "end_date": bitis.isoformat(),
            "timezone": "GMT",
            "hourly": ",".join(f"{alan}_previous_day{gun}" for gun in ONGORU_GUNLERI),
            "models": ",".join(modeller),
        }
    )
    yanit = json.loads(_indir(f"{ONCEKI_TAHMIN_URL}?{sorgu}"))
    if "hourly" not in yanit:
        raise RuntimeError(f"NWP yanıtı hatalı: {yanit.get('reason', yanit)}")
    return nwp_model_tablolari(yanit["hourly"], modeller, alan)


def nwp_canli(konum: Konum, gecmis_gun: int, ileri_gun: int) -> pd.DataFrame:
    """Güncel sıcaklık NWP verisini indirir: son `gecmis_gun` gün ve önümüzdeki `ileri_gun` gün.

    Sütunlar: g0 = en güncel tahmin, g1 = 1 gün önce yayımlanmış tahmin.
    """
    alan = "temperature_2m"
    parametreler: dict[str, str | float] = {
        "latitude": konum.enlem,
        "longitude": konum.boylam,
        "past_days": gecmis_gun,
        "forecast_days": ileri_gun,
        "timezone": "GMT",
    }
    tablo = _nwp_tablosu(parametreler, (alan,), (1,))
    tablo["zaman"] = pd.to_datetime(tablo["zaman"])
    return tablo.set_index("zaman").rename(columns={f"{alan}_g0": "g0", f"{alan}_g1": "g1"})


def nwp_ek_canli(konum: Konum, ileri_gun: int) -> pd.DataFrame:
    """Güncel NWP tahmininden hava durumu kodunu, yağışı ve rüzgârı indirir.

    Bu alanlar ham NWP değerleridir; TimesFM bunları düzeltmez. Sütunlar: hava_kodu
    (WMO), yagis_olasiligi (%), yagis (mm/sa), ruzgar (km/sa), gunduz (0 ya da 1).
    İndeks saatliktir ve UTC'dir.
    """
    sorgu = urllib.parse.urlencode(
        {
            "latitude": konum.enlem,
            "longitude": konum.boylam,
            "hourly": ",".join(EK_NWP_ALANLARI),
            "past_days": 1,
            "forecast_days": ileri_gun,
            "timezone": "GMT",
        }
    )
    yanit = json.loads(_indir(f"{GUNCEL_TAHMIN_URL}?{sorgu}"))
    if "hourly" not in yanit:
        raise RuntimeError(f"NWP yanıtı hatalı: {yanit.get('reason', yanit)}")
    saatlik = yanit["hourly"]
    tablo = pd.DataFrame(
        {ad: saatlik[alan] for alan, ad in EK_NWP_ALANLARI.items()},
        index=pd.to_datetime(saatlik["time"]),
    )
    tablo.index.name = "zaman"
    return tablo.astype(np.float64)


def bosluk_doldur(dizi: np.ndarray) -> np.ndarray:
    """NaN değerleri doğrusal ara değerle doldurur. Uçlarda en yakın değeri kullanır."""
    dizi = np.asarray(dizi, dtype=np.float64)
    gecerli = ~np.isnan(dizi)
    if gecerli.all():
        return dizi.copy()
    if not gecerli.any():
        raise ValueError("Dizide geçerli değer yok.")
    konumlar = np.arange(dizi.size)
    return np.interp(konumlar, konumlar[gecerli], dizi[gecerli])
