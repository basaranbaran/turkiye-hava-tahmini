"""Son günlerin karşılaştırması: ölçüm, hava durumu modelleri ve TimesFM 3.0 + NWP.

Hedef günler, seçilen son günle biten tam günlerdir (varsayılan: dünle biten 7 gün).
Gün 00:00 UTC'de (03:00 TSİ) başlar. Her hedef gün için 1..7 gün önceden yapılan
tahmin ölçümle karşılaştırılır. Tahmin başlangıcı bir günün 00:00 UTC anıdır;
yalnız o andan önceki veri kullanılır. Kural, geriye dönük testteki kuralın aynısıdır.

Hava durumu modelleri, Open-Meteo arşivindeki ham NWP tahminleridir. Uygulamaların
kendi düzeltmesi bu veride yoktur.

Çalıştırma:
    uv run python -m hava.haftalik
    uv run python -m hava.haftalik --bitis 2026-12-11 --gun 7 --ongoru 3
"""

from __future__ import annotations

import argparse
import io
import time
import warnings
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from hava import modeller, veri
from hava.istasyonlar import SITE_ISTASYONLARI, Istasyon
from hava.tahmin import GECMIS_GUN, HIZALAMA_PENCERESI, KOK, gecmis_girdi_hazirla

GUN_SAAT = modeller.GUN_SAAT
UFUK = 168
ONGORU = UFUK // GUN_SAAT
SAPMA_PENCERESI = 720
ISTASYON_ARASI_BEKLEME = 6.0  # saniye; IEM hız sınırı için
EN_AZ_GUNLUK_SAAT = 18  # günlük en düşük ve en yüksek için gereken ölçümlü saat
KAYNAK_ESIGI = 0.5  # bir kaynağın bir öngörü gününde sayılması için gereken dolu saat oranı

BIZIM = "TimesFM+NWP"
DUZELTILMIS = "OM+sapma"
HAM = "Open-Meteo"
# Open-Meteo model adı -> tablodaki kısa ad
HAVA_MODELLERI: dict[str, str] = {
    "best_match": HAM,
    "ecmwf_ifs025": "ECMWF",
    "gfs_seamless": "GFS",
    "icon_seamless": "ICON",
    "ukmo_seamless": "UKMO",
    "meteofrance_seamless": "MeteoFrance",
    "gem_seamless": "GEM",
    "jma_seamless": "JMA",
}
ACIKLAMALAR: dict[str, str] = {
    BIZIM: "bizim yöntem: istasyon ölçümü + Open-Meteo tahmini, TimesFM 3.0 ile",
    DUZELTILMIS: "basit yöntem: Open-Meteo tahmini + son 30 günün saatlik sapması",
    HAM: "Open-Meteo'nun konum için seçtiği model karışımı (ham)",
    "ECMWF": "Avrupa merkezi, IFS 0,25°",
    "GFS": "ABD, NOAA",
    "ICON": "Almanya, DWD",
    "UKMO": "Birleşik Krallık, Met Office",
    "MeteoFrance": "Fransa",
    "GEM": "Kanada",
    "JMA": "Japonya",
}


# Web sayfası için: kısa ad -> (etiket, tablo başlığı, açıklama)
WEB_ETIKETLERI: dict[str, tuple[str, str, str]] = {
    BIZIM: ("TimesFM 3.0 + NWP", "Bizim", "bizim yöntem"),
    DUZELTILMIS: ("Open-Meteo + düzeltme", "Düzeltme", "son 30 günün sapması eklenir"),
    HAM: ("Open-Meteo", "Open-Meteo", "ham tahmin"),
    "ECMWF": ("ECMWF", "ECMWF", "Avrupa"),
    "GFS": ("GFS", "GFS", "ABD"),
    "ICON": ("ICON", "ICON", "Almanya"),
    "UKMO": ("UKMO", "UKMO", "Birleşik Krallık"),
    "MeteoFrance": ("Météo-France", "M-France", "Fransa"),
    "GEM": ("GEM", "GEM", "Kanada"),
    "JMA": ("JMA", "JMA", "Japonya"),
}
WEB_GUN_KAYNAKLARI = (BIZIM, HAM, "ECMWF", "GFS")  # sayfadaki gün tablosunun sütunları
WEB_KAYIT_SURUMU = 2  # web kaydının biçimi değişince artır; eski dosya yeniden üretilir


@dataclass(frozen=True)
class IstasyonHaftasi:
    """Bir istasyonun hedef günlerdeki ölçümü ve tahminleri."""

    kod: str
    ad: str
    olcum: np.ndarray  # (gun, 24), °C; eksik saat NaN
    tahmin: dict[str, np.ndarray]  # kaynak -> (ongoru, gun, 24)
    bant: np.ndarray  # (2, ongoru, gun, 24): TimesFM %10 ve %90


@dataclass(frozen=True)
class Yigin:
    """Bütün istasyonların üst üste konmuş verisi."""

    olcum: np.ndarray  # (istasyon, gun, 24)
    tahmin: dict[str, np.ndarray]  # kaynak -> (istasyon, ongoru, gun, 24)


def hedef_gunleri(bitis: date, gun_sayisi: int) -> list[date]:
    """`bitis` günüyle biten ardışık hedef günleri verir."""
    return [bitis - timedelta(days=geri) for geri in range(gun_sayisi - 1, -1, -1)]


def baslangic_gunleri(hedefler: list[date], ongoru: int = ONGORU) -> list[date]:
    """Hedef günleri 1..`ongoru` gün önceden kapsayan tahmin başlangıç günlerini verir."""
    ilk = hedefler[0] - timedelta(days=ongoru - 1)
    return [ilk + timedelta(days=sira) for sira in range((hedefler[-1] - ilk).days + 1)]


def yerlestir(dizi: np.ndarray, hedefler: list[date], baslangic: date, tahmin: np.ndarray) -> None:
    """`baslangic` günü 00:00 UTC'de başlayan saatlik tahmini (ongoru, gun, 24) dizisine yazar.

    Tahminin k. günü, k. öngörü gününün satırına gider. Hedef olmayan günler atlanır.
    """
    sira = {gun: konum for konum, gun in enumerate(hedefler)}
    for k in range(min(tahmin.size // GUN_SAAT, dizi.shape[0])):
        konum = sira.get(baslangic + timedelta(days=k))
        if konum is not None:
            dizi[k, konum] = tahmin[k * GUN_SAAT : (k + 1) * GUN_SAAT]


def gun_saat_dizisi(seri: pd.Series, hedefler: list[date]) -> np.ndarray:
    """Saatlik seriyi (gun, 24) dizisine çevirir. Eksik saat NaN olur."""
    eksen = pd.date_range(pd.Timestamp(hedefler[0]), periods=len(hedefler) * GUN_SAAT, freq="h")
    return seri.reindex(eksen).to_numpy(dtype=np.float64).reshape(len(hedefler), GUN_SAAT)


def sapma_duzeltilmis(olcum: pd.Series, nwp: pd.DataFrame, baslangic: date) -> np.ndarray:
    """Ham NWP tahminine son 30 günün saatlik sapmasını ekler. Yalnız başlangıçtan önceki ölçümü kullanır."""
    an = pd.Timestamp(baslangic)
    eksen = pd.date_range(
        an - pd.Timedelta(hours=SAPMA_PENCERESI), periods=SAPMA_PENCERESI + UFUK, freq="h"
    )
    olcumler = olcum.reindex(eksen).to_numpy(dtype=np.float64)
    sutunlar = [f"g{gun}" for gun in veri.ONGORU_GUNLERI]
    nwp_gunleri = nwp[sutunlar].reindex(eksen).to_numpy(dtype=np.float64).T
    return modeller.nwp_sapma_duzeltilmis(
        olcumler, nwp_gunleri, SAPMA_PENCERESI, UFUK, SAPMA_PENCERESI
    )


def istasyon_haftasi(
    istasyon: Istasyon,
    hedefler: list[date],
    baglam: int,
    tahminci: modeller.TimesFMTahminci,
) -> IstasyonHaftasi:
    """Bir istasyonun verisini indirir ve bütün kaynakların tahminini hedef günlere yerleştirir."""
    baslangiclar = baslangic_gunleri(hedefler)
    geri_gun = max(GECMIS_GUN, max(baglam, HIZALAMA_PENCERESI) // GUN_SAAT + 2)
    ilk_gun = baslangiclar[0] - timedelta(days=geri_gun)
    metin = veri.metar_metni(istasyon.kod, ilk_gun, hedefler[-1] + timedelta(days=1))
    olcum, konum = veri.metar_saatlik(io.StringIO(metin))
    nwp = veri.nwp_donem(konum, ilk_gun, baslangiclar[-1] + timedelta(days=ONGORU - 1))
    model_tablolari = veri.nwp_modeller_donem(
        konum, hedefler[0], hedefler[-1], tuple(HAVA_MODELLERI)
    )

    bicim = (ONGORU, len(hedefler), GUN_SAAT)
    tahmin = {ad: np.full(bicim, np.nan) for ad in (BIZIM, DUZELTILMIS, *HAVA_MODELLERI.values())}
    bant = np.full((2, *bicim), np.nan)
    for model, ad in HAVA_MODELLERI.items():
        for k in range(ONGORU):
            tahmin[ad][k] = gun_saat_dizisi(model_tablolari[model][f"g{k + 1}"], hedefler)
    for baslangic in baslangiclar:
        try:
            girdi = gecmis_girdi_hazirla(olcum, nwp, baslangic, baglam, UFUK)
        except ValueError as hata:
            print(f"  UYARI {istasyon.kod} {baslangic}: {hata}")
            continue
        yuzdelik = tahminci.ortak_degiskenli_yuzdelik(girdi.baglam, girdi.ortak, UFUK)
        yerlestir(tahmin[BIZIM], hedefler, baslangic, yuzdelik[:, modeller.MEDYAN])
        yerlestir(bant[0], hedefler, baslangic, yuzdelik[:, modeller.ALT])
        yerlestir(bant[1], hedefler, baslangic, yuzdelik[:, modeller.UST])
        yerlestir(tahmin[DUZELTILMIS], hedefler, baslangic, sapma_duzeltilmis(olcum, nwp, baslangic))
    return IstasyonHaftasi(
        kod=istasyon.kod,
        ad=istasyon.ad,
        olcum=gun_saat_dizisi(olcum, hedefler),
        tahmin=tahmin,
        bant=bant,
    )


def yigin(haftalar: list[IstasyonHaftasi]) -> Yigin:
    """İstasyonları üst üste koyar."""
    return Yigin(
        olcum=np.stack([hafta.olcum for hafta in haftalar]),
        tahmin={
            ad: np.stack([hafta.tahmin[ad] for hafta in haftalar]) for ad in haftalar[0].tahmin
        },
    )


def ortak_maske(y: Yigin, k: int) -> tuple[np.ndarray, list[str]]:
    """k. öngörü günü (0 tabanlı) için karşılaştırılan saatleri ve kaynakları verir.

    Arşivinde o öngörü günü olmayan kaynak sayılmaz. Kalan bütün kaynakların ve
    ölçümün dolu olduğu saatler ortak maskedir. Böylece her kaynak aynı saatlerle ölçülür.
    """
    maske = np.isfinite(y.olcum)
    if not maske.any():
        return maske, []
    kaynaklar = [
        ad
        for ad, dizi in y.tahmin.items()
        if np.isfinite(dizi[:, k][maske]).mean() >= KAYNAK_ESIGI
    ]
    for ad in kaynaklar:
        maske = maske & np.isfinite(y.tahmin[ad][:, k])
    return maske, kaynaklar


def _ongoru_sayisi(y: Yigin) -> int:
    return next(iter(y.tahmin.values())).shape[1]


def _gun_sutunlari(sayi: int) -> list[str]:
    return [f"{k + 1}. gün" for k in range(sayi)]


def hata_tablosu(y: Yigin) -> tuple[pd.DataFrame, list[int]]:
    """Kaynağa ve öngörü gününe göre ortalama mutlak hatayı (°C) verir.

    İkinci değer, her öngörü gününde karşılaştırılan saat sayısıdır. `1-3 ort.` ve
    `1-7 ort.` sütunları öngörü günlerinin ortalamasıdır; eksik günü olan kaynakta boştur.
    """
    sayi = _ongoru_sayisi(y)
    satirlar: dict[str, list[float]] = {ad: [np.nan] * sayi for ad in y.tahmin}
    saatler: list[int] = []
    for k in range(sayi):
        maske, kaynaklar = ortak_maske(y, k)
        saatler.append(int(maske.sum()))
        for ad in kaynaklar:
            satirlar[ad][k] = float(np.abs(y.tahmin[ad][:, k][maske] - y.olcum[maske]).mean())
    tablo = pd.DataFrame.from_dict(satirlar, orient="index", columns=_gun_sutunlari(sayi))
    gunler = tablo.copy()
    tablo["1-3 ort."] = gunler.iloc[:, :3].mean(axis=1, skipna=False)
    tablo[f"1-{sayi} ort."] = gunler.mean(axis=1, skipna=False)
    return tablo, saatler


def kazanma_orani(y: Yigin, bizim: str = BIZIM) -> pd.DataFrame:
    """`bizim` kaynağının günlük hatasının daha küçük olduğu istasyon-gün yüzdesini verir."""
    sayi = _ongoru_sayisi(y)
    satirlar: dict[str, list[float]] = {ad: [np.nan] * sayi for ad in y.tahmin if ad != bizim}
    for k in range(sayi):
        maske, kaynaklar = ortak_maske(y, k)
        if bizim not in kaynaklar:
            continue
        gecerli = maske.any(axis=-1)
        bizim_hata = _gunluk_hata(y, bizim, k, maske)
        for ad in kaynaklar:
            if ad != bizim:
                diger = _gunluk_hata(y, ad, k, maske)
                satirlar[ad][k] = float((bizim_hata[gecerli] < diger[gecerli]).mean() * 100)
    return pd.DataFrame.from_dict(satirlar, orient="index", columns=_gun_sutunlari(sayi))


def _gunluk_hata(y: Yigin, ad: str, k: int, maske: np.ndarray) -> np.ndarray:
    """İstasyon-gün başına ortalama mutlak hata, biçim (istasyon, gun). Maskesiz gün 0 olur."""
    hata = np.where(maske, np.abs(y.tahmin[ad][:, k] - y.olcum), 0.0)
    return hata.sum(axis=-1) / np.maximum(maske.sum(axis=-1), 1)


def gunluk_uc_hatasi(y: Yigin, k: int) -> pd.DataFrame:
    """Günlük en yüksek ve en düşük sıcaklığın ortalama mutlak hatasını (°C) verir.

    Yalnız en az `EN_AZ_GUNLUK_SAAT` ölçümlü saati olan istasyon-günler sayılır.
    """
    maske, kaynaklar = ortak_maske(y, k)
    dolu = maske.sum(axis=-1) >= EN_AZ_GUNLUK_SAAT
    satirlar: dict[str, dict[str, float]] = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        olcum = np.where(maske, y.olcum, np.nan)
        olcum_ust, olcum_alt = np.nanmax(olcum, axis=-1), np.nanmin(olcum, axis=-1)
        for ad in kaynaklar:
            tahmin = np.where(maske, y.tahmin[ad][:, k], np.nan)
            ust, alt = np.nanmax(tahmin, axis=-1), np.nanmin(tahmin, axis=-1)
            satirlar[ad] = {
                "en yüksek": float(np.abs(ust - olcum_ust)[dolu].mean()) if dolu.any() else np.nan,
                "en düşük": float(np.abs(alt - olcum_alt)[dolu].mean()) if dolu.any() else np.nan,
            }
    tablo = pd.DataFrame.from_dict(satirlar, orient="index")
    tablo.attrs["istasyon_gun"] = int(dolu.sum())
    return tablo


def sehir_tablosu(haftalar: list[IstasyonHaftasi], k: int) -> pd.DataFrame:
    """Şehre ve kaynağa göre ortalama mutlak hatayı (°C) verir; k. öngörü günü (0 tabanlı)."""
    y = yigin(haftalar)
    maske, kaynaklar = ortak_maske(y, k)
    satirlar: dict[str, dict[str, float]] = {}
    for sira, hafta in enumerate(haftalar):
        secili = maske[sira]
        satirlar[hafta.ad.split()[0]] = {
            ad: float(np.abs(y.tahmin[ad][sira, k][secili] - y.olcum[sira][secili]).mean())
            if secili.any()
            else np.nan
            for ad in kaynaklar
        }
    return pd.DataFrame.from_dict(satirlar, orient="index")


def _alt_ust(dizi: np.ndarray) -> tuple[float, float] | None:
    """Dizinin en düşük ve en yüksek değerini verir. Dolu değer yoksa None döner."""
    if not np.isfinite(dizi).any():
        return None
    return float(np.nanmin(dizi)), float(np.nanmax(dizi))


def _uclar(dizi: np.ndarray) -> str:
    uclar = _alt_ust(dizi)
    return "–" if uclar is None else f"{round(uclar[0])} / {round(uclar[1])}"


def gunluk_tablo(hafta: IstasyonHaftasi, hedefler: list[date], k: int) -> pd.DataFrame:
    """Bir şehir için gün gün "en düşük / en yüksek" değerlerini verir: ölçüm ve her kaynak.

    Her kaynak yalnız ölçümü olan saatlerle özetlenir.
    """
    satirlar: dict[str, dict[str, str]] = {}
    for sira, gun in enumerate(hedefler):
        olculen = np.isfinite(hafta.olcum[sira])
        satir = {"Ölçüm": _uclar(hafta.olcum[sira])}
        for ad, dizi in hafta.tahmin.items():
            satir[ad] = _uclar(np.where(olculen, dizi[k, sira], np.nan))
        satirlar[f"{gun:%d.%m}"] = satir
    return pd.DataFrame.from_dict(satirlar, orient="index")


def bant_kapsamasi(haftalar: list[IstasyonHaftasi]) -> list[float]:
    """Her öngörü günü için %10-%90 bandının içinde kalan ölçüm yüzdesini verir."""
    olcum = np.stack([hafta.olcum for hafta in haftalar])
    bant = np.stack([hafta.bant for hafta in haftalar])  # (istasyon, 2, ongoru, gun, 24)
    oranlar: list[float] = []
    for k in range(bant.shape[2]):
        alt, ust = bant[:, 0, k], bant[:, 1, k]
        dolu = np.isfinite(olcum) & np.isfinite(alt)
        icinde = (olcum >= alt) & (olcum <= ust)
        oranlar.append(float(icinde[dolu].mean() * 100) if dolu.any() else np.nan)
    return oranlar


def saatlik_cerceve(haftalar: list[IstasyonHaftasi], hedefler: list[date]) -> pd.DataFrame:
    """Bütün saatlik değerleri uzun biçimde verir: istasyon, saat ve öngörü günü başına bir satır."""
    eksen = pd.date_range(pd.Timestamp(hedefler[0]), periods=len(hedefler) * GUN_SAAT, freq="h")
    parcalar: list[pd.DataFrame] = []
    for hafta in haftalar:
        for k in range(hafta.bant.shape[1]):
            sutunlar: dict[str, object] = {
                "istasyon": hafta.kod,
                "zaman_utc": eksen,
                "ongoru_gunu": k + 1,
                "olcum": hafta.olcum.ravel(),
            }
            sutunlar.update({ad: dizi[k].ravel() for ad, dizi in hafta.tahmin.items()})
            sutunlar["alt_p10"] = hafta.bant[0, k].ravel()
            sutunlar["ust_p90"] = hafta.bant[1, k].ravel()
            parcalar.append(pd.DataFrame(sutunlar))
    cerceve = pd.concat(parcalar, ignore_index=True)
    sayisal = cerceve.select_dtypes("float").columns
    cerceve[sayisal] = cerceve[sayisal].round(2)
    return cerceve


def _yaz(tablo: pd.DataFrame, ondalik: int = 2) -> str:
    return tablo.to_string(float_format=lambda deger: f"{deger:.{ondalik}f}", na_rep="–")


def raporla(haftalar: list[IstasyonHaftasi], hedefler: list[date], ongoru: int, cikti: Path) -> None:
    """Karşılaştırma tablolarını yazdırır ve CSV olarak kaydeder."""
    y = yigin(haftalar)
    k = ongoru - 1
    hata, saatler = hata_tablosu(y)

    print("\nKaynaklar")
    for ad in y.tahmin:
        print(f"  {ad:<12} {ACIKLAMALAR.get(ad, '')}")
    print(
        f"\nHedef günler: {hedefler[0]} .. {hedefler[-1]} (gün 03:00 TSİ'de başlar). "
        f"İstasyon: {len(haftalar)}."
    )
    print("\nOrtalama mutlak hata (°C). Sütun: tahmin kaç gün önceden yapıldı.")
    print(_yaz(hata))
    print("Karşılaştırılan saat: " + ", ".join(str(saat) for saat in saatler))
    print("\nTimesFM+NWP hatasının daha küçük olduğu istasyon-gün oranı (%)")
    print(_yaz(kazanma_orani(y), ondalik=0))
    uclar = gunluk_uc_hatasi(y, k)
    print(
        f"\nGünlük en yüksek ve en düşük sıcaklık hatası (°C), {ongoru} gün önceden. "
        f"İstasyon-gün: {uclar.attrs['istasyon_gun']}."
    )
    print(_yaz(uclar))
    print(f"\nŞehre göre ortalama mutlak hata (°C), {ongoru} gün önceden")
    print(_yaz(sehir_tablosu(haftalar, k)))
    kapsama = ", ".join(f"{g + 1}. gün %{oran:.0f}" for g, oran in enumerate(bant_kapsamasi(haftalar)))
    print(f"\nTimesFM %10-%90 bandının içinde kalan ölçüm (beklenen %80): {kapsama}")
    for hafta in haftalar:
        print(f"\n{hafta.ad}: en düşük / en yüksek (°C), {ongoru} gün önceden")
        print(gunluk_tablo(hafta, hedefler, k).to_string())

    cikti.mkdir(parents=True, exist_ok=True)
    ek = f"{hedefler[0]}_{hedefler[-1]}"
    hata.round(3).to_csv(cikti / f"haftalik_{ek}_hata.csv", index_label="kaynak")
    saatlik_cerceve(haftalar, hedefler).to_csv(cikti / f"haftalik_{ek}_saatlik.csv", index=False)
    print(f"\nDosyalar: {(cikti / f'haftalik_{ek}_hata.csv').relative_to(KOK)}, ..._saatlik.csv")
    print(
        "Not: bir hafta küçük bir örnektir. Aynı haftanın günleri birbirine bağlıdır. "
        "Genel sonuç için geriye dönük teste bak."
    )


def es_kaynaklar(y: Yigin) -> dict[str, str]:
    """Daha önceki bir kaynakla aynı değerleri taşıyan kaynakları verir: kopya -> asıl.

    İki kaynağın ortak dolu değerlerinin hepsi eşitse ikincisi kopyadır.
    Örnek: Open-Meteo'nun Türkiye için seçtiği model ICON'dur.
    """
    adlar = list(y.tahmin)
    esler: dict[str, str] = {}
    for sira, ad in enumerate(adlar):
        for onceki in adlar[:sira]:
            if onceki in esler:
                continue
            ortak = np.isfinite(y.tahmin[ad]) & np.isfinite(y.tahmin[onceki])
            if ortak.any() and np.array_equal(y.tahmin[ad][ortak], y.tahmin[onceki][ortak]):
                esler[ad] = onceki
                break
    return esler


def _yuvarla(deger: float, basamak: int = 2) -> float | None:
    return round(float(deger), basamak) if np.isfinite(deger) else None


def _cift(uclar: tuple[float, float] | None) -> list[float] | None:
    return None if uclar is None else [round(uclar[0], 1), round(uclar[1], 1)]


def _gun_araligi(gunler: list[int], toplam: int) -> str:
    """Öngörü günlerini kısa metne çevirir: hepsi "", ardışık "1–6. günde", değilse "1., 3. günde"."""
    if len(gunler) == toplam:
        return ""
    if gunler == list(range(gunler[0], gunler[-1] + 1)) and len(gunler) > 1:
        return f"{gunler[0]}–{gunler[-1]}. günde "
    return ", ".join(f"{gun}." for gun in gunler) + " günde "


def _kaynak_kayitlari(adlar: list[str], esler: dict[str, str], y: Yigin) -> list[dict[str, str]]:
    """Sayfadaki kaynak listesini kurar. Kopya kaynak, asıl kaynağın açıklamasında anılır.

    Kopyanın verisi yalnız bazı öngörü günlerinde varsa açıklama o günleri söyler.
    """
    sayi = _ongoru_sayisi(y)
    kayitlar: list[dict[str, str]] = []
    for ad in adlar:
        etiket, kisa, aciklama = WEB_ETIKETLERI.get(ad, (ad, ad, ""))
        for kopya, asil in esler.items():
            if asil != ad:
                continue
            gunler = [k + 1 for k in range(sayi) if np.isfinite(y.tahmin[kopya][:, k]).any()]
            kopya_adi = WEB_ETIKETLERI.get(kopya, (kopya, kopya, ""))[0]
            ek = f"{_gun_araligi(gunler, sayi)}{kopya_adi} ile aynı"
            aciklama = f"{aciklama}; {ek}" if aciklama else ek
        kayitlar.append({"ad": ad, "etiket": etiket, "kisa": kisa, "aciklama": aciklama})
    return kayitlar


def web_kaydi(
    haftalar: list[IstasyonHaftasi], hedefler: list[date], uretildi: datetime
) -> dict[str, object]:
    """Karşılaştırmayı web sayfasının okuduğu sözlüğe çevirir. NaN yerine None yazar.

    Her dizi öngörü gününe göredir (1..7 gün önceden). Kopya kaynaklar listeden çıkar.
    """
    y = yigin(haftalar)
    sayi = _ongoru_sayisi(y)
    hata, saatler = hata_tablosu(y)
    esler = es_kaynaklar(y)
    adlar = [ad for ad in y.tahmin if ad not in esler]
    gun_kaynaklari = [ad for ad in WEB_GUN_KAYNAKLARI if ad in adlar]

    uclar: dict[str, dict[str, list[float | None]]] = {
        ad: {"ust": [None] * sayi, "alt": [None] * sayi} for ad in adlar
    }
    sehir_hata: list[dict[str, list[float | None]]] = [
        {ad: [None] * sayi for ad in adlar} for _ in haftalar
    ]
    for k in range(sayi):
        uc_tablosu = gunluk_uc_hatasi(y, k)
        sehirler = sehir_tablosu(haftalar, k)
        for ad in adlar:
            if ad in uc_tablosu.index:
                uclar[ad]["ust"][k] = _yuvarla(uc_tablosu.loc[ad, "en yüksek"])
                uclar[ad]["alt"][k] = _yuvarla(uc_tablosu.loc[ad, "en düşük"])
            if ad in sehirler.columns:
                for sira in range(len(haftalar)):
                    sehir_hata[sira][ad][k] = _yuvarla(sehirler.iloc[sira][ad])

    sehir_kayitlari: list[dict[str, object]] = []
    for sira, hafta in enumerate(haftalar):
        gunler: list[dict[str, object]] = []
        for konum, gun in enumerate(hedefler):
            olculen = np.isfinite(hafta.olcum[konum])
            gunler.append(
                {
                    "gun": gun.isoformat(),
                    "olcum": _cift(_alt_ust(hafta.olcum[konum])),
                    "tahmin": {
                        ad: [
                            _cift(_alt_ust(np.where(olculen, hafta.tahmin[ad][k, konum], np.nan)))
                            for k in range(sayi)
                        ]
                        for ad in gun_kaynaklari
                    },
                }
            )
        sehir_kayitlari.append(
            {
                "kod": hafta.kod,
                "sehir": hafta.ad.split()[0],
                "hata": sehir_hata[sira],
                "gunler": gunler,
            }
        )
    return {
        "surum": WEB_KAYIT_SURUMU,
        "uretildi": f"{uretildi:%Y-%m-%dT%H:%MZ}",
        "ilk_gun": hedefler[0].isoformat(),
        "son_gun": hedefler[-1].isoformat(),
        "bizim": BIZIM,
        "ham": HAM,
        "kaynaklar": _kaynak_kayitlari(adlar, esler, y),
        "gun_kaynaklari": gun_kaynaklari,
        "hata": {ad: [_yuvarla(deger) for deger in hata.loc[ad].iloc[:sayi]] for ad in adlar},
        "saat": saatler,
        "uclar": uclar,
        "kapsama": [_yuvarla(oran, 0) for oran in bant_kapsamasi(haftalar)],
        "sehirler": sehir_kayitlari,
    }


def hesapla(
    hedefler: list[date], baglam: int, tahminci: modeller.TimesFMTahminci | None = None
) -> list[IstasyonHaftasi]:
    """Bütün istasyonların verisini indirir ve tahminlerini üretir. Hatalı istasyonu atlar."""
    tahminci = tahminci or modeller.TimesFMTahminci()
    haftalar: list[IstasyonHaftasi] = []
    for sira, istasyon in enumerate(SITE_ISTASYONLARI):
        if sira:
            time.sleep(ISTASYON_ARASI_BEKLEME)
        try:
            haftalar.append(istasyon_haftasi(istasyon, hedefler, baglam, tahminci))
        except (RuntimeError, ValueError, OSError) as hata:
            print(f"UYARI {istasyon.kod} {istasyon.ad}: atlandı ({hata})")
            continue
        print(f"{istasyon.kod} {istasyon.ad}: tamam")
    if not haftalar:
        raise RuntimeError("hiçbir istasyon için veri alınamadı.")
    return haftalar


def calistir(bitis: date, gun_sayisi: int, ongoru: int, baglam: int, cikti: Path) -> None:
    """Veriyi indirir, tahminleri üretir ve raporu yazar."""
    hedefler = hedef_gunleri(bitis, gun_sayisi)
    raporla(hesapla(hedefler, baglam), hedefler, ongoru, cikti)


if __name__ == "__main__":
    dun = datetime.now(UTC).date() - timedelta(days=1)
    ayrici = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ayrici.add_argument(
        "--bitis", type=date.fromisoformat, default=dun, help="son hedef gün, YYYY-AA-GG (varsayılan: dün)"
    )
    ayrici.add_argument("--gun", type=int, default=7, help="hedef gün sayısı")
    ayrici.add_argument(
        "--ongoru", type=int, default=1, help="şehir ve gün tablolarında tahmin kaç gün önceden (1-7)"
    )
    ayrici.add_argument("--baglam", type=int, default=2048, help="geçmiş uzunluğu, saat")
    secim = ayrici.parse_args()
    if secim.bitis > dun:
        ayrici.error("--bitis en geç dün olabilir. Bugünün ölçümü tam değil.")
    if not 1 <= secim.gun <= 31:
        ayrici.error("--gun 1 ile 31 arasında olmalı.")
    if not 1 <= secim.ongoru <= ONGORU:
        ayrici.error(f"--ongoru 1 ile {ONGORU} arasında olmalı.")
    try:
        calistir(secim.bitis, secim.gun, secim.ongoru, secim.baglam, KOK / "sonuclar" / "haftalik")
    except RuntimeError as hata:
        raise SystemExit(f"Hata: {hata}") from None
