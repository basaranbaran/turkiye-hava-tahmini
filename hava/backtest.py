"""Geriye dönük test: TimesFM 3.0, NWP ve basit referansları gerçek ölçümle karşılaştırır.

Çalıştırma:
    uv run python -m hava.backtest --degisken sicaklik --adim-gun 1
"""

from __future__ import annotations

import argparse
import time
import warnings
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from hava import modeller, veri
from hava.degiskenler import DEGISKENLER, SICAKLIK, Degisken
from hava.istasyonlar import ISTASYONLAR, Istasyon

KOK = Path(__file__).resolve().parent.parent
SUREKLILIK = "Süreklilik (dünün aynısı)"
IKLIM = "Son 30 günün yağış oranı"
TFM = "TimesFM 3.0 (yalnız geçmiş ölçüm)"
NWP = "NWP ham (Open-Meteo)"
NWP_DUZELTILMIS = "NWP + 30 günlük sapma düzeltme"
NWP_KALIBRE = "NWP + geçmişe göre kalibrasyon"
TFM_NWP = "TimesFM 3.0 + NWP"
SAPMA_PENCERESI = 720
VARSAYILAN_TEST_BASLANGIC = date(2025, 12, 1)
VARSAYILAN_TEST_BITIS = date(2026, 11, 30)
VARSAYILAN_VERI_BITIS = date(2026, 11, 30)


def donem_eki(test_baslangic: date, test_bitis: date) -> str:
    """Sonuç dosyası adına eklenen dönem ekini verir. Varsayılan dönemde ek yoktur."""
    if (test_baslangic, test_bitis) == (VARSAYILAN_TEST_BASLANGIC, VARSAYILAN_TEST_BITIS):
        return ""
    return f"_{test_baslangic.isoformat()}_{test_bitis.isoformat()}"


@dataclass(frozen=True)
class Ayar:
    """Test ayarları. Tarihler UTC'dir.

    Test dönemi, tahmin başlangıç günlerinin aralığıdır (iki uç dahil). Veri dönemi
    değişmezse indirilmiş dosyalar yeniden kullanılır.
    """

    veri_baslangic: date
    test_baslangic: date
    test_bitis: date
    adim_gun: int
    baglam: int
    ufuk: int
    timesfm: bool
    degisken: Degisken = SICAKLIK
    veri_bitis: date | None = None

    @property
    def son_veri_gunu(self) -> date:
        """Verinin son günü. Belirtilmezse test döneminin son günüdür."""
        return self.veri_bitis or self.test_bitis


@dataclass(frozen=True)
class IstasyonVerisi:
    """Bir istasyonun hizalanmış saatlik verisi."""

    istasyon: Istasyon
    zaman: pd.DatetimeIndex
    olcum: np.ndarray  # (T,), eksik saat NaN
    nwp: np.ndarray  # (7, T), satır k-1 = k gün önce yayımlanmış tahmin


def istasyon_yukle(istasyon: Istasyon, ayar: Ayar, klasor: Path) -> IstasyonVerisi:
    """İstasyonun ölçüm ve NWP verisini indirir, ortak saatlik eksene hizalar."""
    son_gun = ayar.son_veri_gunu
    metar_yolu = veri.metar_indir(istasyon.kod, ayar.veri_baslangic, son_gun, klasor)
    olcum, konum = veri.metar_saatlik(metar_yolu, ayar.degisken.metar_alani)
    nwp_yolu = veri.nwp_indir(istasyon.kod, konum, ayar.veri_baslangic, son_gun, klasor)
    nwp = veri.nwp_oku(nwp_yolu, ayar.degisken.nwp_alani)
    zaman = pd.date_range(
        pd.Timestamp(ayar.veri_baslangic),
        pd.Timestamp(son_gun) + pd.Timedelta(hours=23),
        freq="h",
    )
    sutunlar = [f"g{gun}" for gun in veri.ONGORU_GUNLERI]
    return IstasyonVerisi(
        istasyon=istasyon,
        zaman=zaman,
        olcum=olcum.reindex(zaman).to_numpy(dtype=np.float64),
        nwp=nwp.reindex(zaman)[sutunlar].to_numpy(dtype=np.float64).T,
    )


def baslangic_konumlari(zaman: pd.DatetimeIndex, ayar: Ayar) -> list[int]:
    """Test dönemindeki tahmin başlangıçlarının konumlarını verir (00:00 UTC, adım gün)."""
    gunler = pd.date_range(
        pd.Timestamp(ayar.test_baslangic),
        pd.Timestamp(ayar.test_bitis),
        freq=f"{ayar.adim_gun}D",
    )
    konumlar = zaman.get_indexer(gunler)
    gecmis = max(ayar.baglam, SAPMA_PENCERESI)
    return [int(k) for k in konumlar if k >= gecmis and k + ayar.ufuk <= len(zaman)]


def baslangic_gecerli(v: IstasyonVerisi, konum: int, ayar: Ayar) -> bool:
    """Başlangıç için yeterli ölçüm ve eksiksiz NWP var mı?"""
    baglam = v.olcum[konum - ayar.baglam : konum]
    gercek = v.olcum[konum : konum + ayar.ufuk]
    if np.isnan(baglam).mean() > 0.10 or np.isnan(baglam[-modeller.GUN_SAAT :]).any():
        return False
    if np.isnan(gercek).mean() > 0.50:
        return False
    if np.isnan(modeller.nwp_dik(v.nwp, konum, ayar.ufuk)).any():
        return False
    return bool(np.isnan(v.nwp[0, konum - ayar.baglam : konum]).mean() <= 0.02)


def gun_bazli_ortalama(hata: np.ndarray) -> np.ndarray:
    """(başlangıç, ufuk) hata dizisinden gün gün ortalama üretir. NaN sayılmaz."""
    gun_sayisi = hata.shape[1] // modeller.GUN_SAAT
    kesit = hata[:, : gun_sayisi * modeller.GUN_SAAT]
    return np.nanmean(kesit.reshape(hata.shape[0], gun_sayisi, modeller.GUN_SAAT), axis=(0, 2))


def gun_bazli_kapsama(gercek: np.ndarray, alt: np.ndarray, ust: np.ndarray) -> np.ndarray:
    """Ölçümün [alt, ust] bandına düştüğü saatlerin oranını gün gün verir. Eksik ölçüm sayılmaz."""
    icinde = np.where(np.isnan(gercek), np.nan, (gercek >= alt) & (gercek <= ust))
    return gun_bazli_ortalama(icinde)


def fark_guven_araligi(
    hata_a: np.ndarray,
    hata_b: np.ndarray,
    bloklar: np.ndarray,
    tekrar: int = 2000,
    tohum: int = 0,
) -> tuple[float, float, float]:
    """A - B ortalama hata farkı ve %95 blok bootstrap aralığı.

    Yakın tarihli başlangıçlar aynı havayı görür, bu yüzden bağımsız değildir.
    Yeniden örnekleme tek tek başlangıçlarla değil, `bloklar` etiketleriyle
    (takvim haftası) yapılır. Dilimindeki bütün ölçümleri eksik olan başlangıç sayılmaz.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        fark = np.nanmean(hata_a, axis=1) - np.nanmean(hata_b, axis=1)
    gecerli = ~np.isnan(fark)
    fark, bloklar = fark[gecerli], np.asarray(bloklar)[gecerli]
    etiketler, ters = np.unique(bloklar, return_inverse=True)
    toplam = np.bincount(ters, weights=fark)
    adet = np.bincount(ters)
    uretec = np.random.default_rng(tohum)
    secim = uretec.integers(0, etiketler.size, size=(tekrar, etiketler.size))
    ornekler = toplam[secim].sum(axis=1) / adet[secim].sum(axis=1)
    alt, ust = np.percentile(ornekler, [2.5, 97.5])
    return float(fark.mean()), float(alt), float(ust)


def referans_tahminleri(
    noktalar: list[tuple[IstasyonVerisi, int]], baglamlar: list[np.ndarray], ayar: Ayar
) -> dict[str, np.ndarray]:
    """TimesFM kullanmayan yöntemlerin tahminlerini üretir. Her dizi (başlangıç, ufuk) biçimindedir."""
    ufuk = ayar.ufuk
    ham = np.stack([modeller.nwp_dik(v.nwp, k, ufuk) for v, k in noktalar])
    tahmin = {SUREKLILIK: np.stack([modeller.sureklilik(b, ufuk) for b in baglamlar])}
    if ayar.degisken.ikili:
        tahmin[IKLIM] = np.stack(
            [np.full(ufuk, modeller.olay_orani(v.olcum, k, SAPMA_PENCERESI)) for v, k in noktalar]
        )
        tahmin[NWP] = (ham >= modeller.YAGIS_OLAY_ESIGI).astype(np.float64)
        tahmin[NWP_KALIBRE] = np.stack(
            [modeller.nwp_olay_olasiligi(v.olcum, v.nwp, k, ufuk) for v, k in noktalar]
        )
    else:
        tahmin[NWP] = ham
        tahmin[NWP_DUZELTILMIS] = np.stack(
            [
                modeller.nwp_sapma_duzeltilmis(v.olcum, v.nwp, k, ufuk, SAPMA_PENCERESI)
                for v, k in noktalar
            ]
        )
    return tahmin


def calistir(ayar: Ayar, klasor: Path, cikti: Path) -> dict[str, np.ndarray]:
    """Testi çalıştırır. Yöntem adı -> (başlangıç, ufuk) hata dizisi döner.

    Hata, sürekli değişkende mutlak hatadır. Olay değişkeninde (yağış) kare hatadır (Brier).
    """
    d = ayar.degisken
    veriler: list[IstasyonVerisi] = []
    for istasyon in ISTASYONLAR:
        v = istasyon_yukle(istasyon, ayar, klasor)
        veriler.append(v)
        print(f"veri: {istasyon.kod} {istasyon.ad}: ölçüm eksik %{np.isnan(v.olcum).mean() * 100:.1f}")

    noktalar: list[tuple[IstasyonVerisi, int]] = []
    for v in veriler:
        adaylar = baslangic_konumlari(v.zaman, ayar)
        gecerli = [k for k in adaylar if baslangic_gecerli(v, k, ayar)]
        print(f"başlangıç: {v.istasyon.kod}: {len(gecerli)} geçerli / {len(adaylar)} aday")
        noktalar.extend((v, k) for k in gecerli)
    if not noktalar:
        raise SystemExit("Hata: seçilen dönemde geçerli tahmin başlangıcı yok.")

    gercek = np.stack([v.olcum[k : k + ayar.ufuk] for v, k in noktalar])
    baglamlar = [veri.bosluk_doldur(v.olcum[k - ayar.baglam : k]) for v, k in noktalar]
    tahmin = referans_tahminleri(noktalar, baglamlar, ayar)

    yuzdelik: np.ndarray | None = None
    if ayar.timesfm:
        tahminci = modeller.TimesFMTahminci()
        t0 = time.perf_counter()
        tahmin[TFM] = np.stack(tahminci.tek_degiskenli(baglamlar, ayar.ufuk))
        t1 = time.perf_counter()
        print(f"süre: {TFM}: {t1 - t0:.1f} sn / {len(noktalar)} tahmin")
        ortaklar = [
            veri.bosluk_doldur(
                modeller.ortak_degisken_dizisi(
                    v.nwp, k, ayar.baglam, ayar.ufuk, hizala=not d.ikili
                )
            )
            for v, k in noktalar
        ]
        yuzdelik = modeller.sinirla(
            np.stack(
                [
                    tahminci.ortak_degiskenli_yuzdelik(b, o, ayar.ufuk)
                    for b, o in zip(baglamlar, ortaklar, strict=True)
                ]
            ),
            d.alt_sinir,
            d.ust_sinir,
        )
        tahmin[TFM_NWP] = yuzdelik[:, :, modeller.MEDYAN]
        print(f"süre: {TFM_NWP}: {time.perf_counter() - t1:.1f} sn / {len(noktalar)} tahmin")

    hata: dict[str, np.ndarray] = {}
    for ad, deger in tahmin.items():
        fark = modeller.sinirla(deger, d.alt_sinir, d.ust_sinir) - gercek
        hata[ad] = fark**2 if d.ikili else np.abs(fark)

    if d.ikili:
        print(f"\nTest dönemindeki yağışlı saat oranı: %{np.nanmean(gercek) * 100:.1f}")
    raporla(hata, noktalar, ayar, cikti)
    if yuzdelik is not None and not d.ikili:
        kapsama = gun_bazli_kapsama(
            gercek, yuzdelik[:, :, modeller.ALT], yuzdelik[:, :, modeller.UST]
        )
        print("\nTimesFM 3.0 + NWP: %10-%90 bandının ölçümü kapsama oranı (beklenen %80)")
        print("  " + "  ".join(f"{g}. gün %{k * 100:.0f}" for g, k in enumerate(kapsama, start=1)))
    return hata


def raporla(
    hata: dict[str, np.ndarray],
    noktalar: list[tuple[IstasyonVerisi, int]],
    ayar: Ayar,
    cikti: Path,
) -> None:
    """Sonuç tablolarını yazdırır ve CSV olarak kaydeder."""
    d = ayar.degisken
    olcut = "Brier puanı" if d.ikili else f"ortalama mutlak hata ({d.birim})"
    basamak = 3 if d.ikili else 2
    cikti.mkdir(parents=True, exist_ok=True)
    gun_sayisi = ayar.ufuk // modeller.GUN_SAAT
    gun_adlari = [f"{g}. gün" for g in range(1, gun_sayisi + 1)]

    gun_tablosu = pd.DataFrame(
        {ad: gun_bazli_ortalama(h) for ad, h in hata.items()}, index=gun_adlari
    ).T
    gun_tablosu["ortalama"] = gun_tablosu.mean(axis=1)
    ek = donem_eki(ayar.test_baslangic, ayar.test_bitis)
    ilk_gun = min(v.zaman[k] for v, k in noktalar).date()
    son_gun = max(v.zaman[k] for v, k in noktalar).date()
    print(f"\nTahmin başlangıç günleri: {ilk_gun} .. {son_gun}")
    print(f"{d.baslik}: {olcut}, düşük olan iyi. {len(noktalar)} tahmin başlangıcı")
    print(gun_tablosu.round(basamak).to_string())
    gun_tablosu.round(basamak + 1).to_csv(cikti / f"{d.ad}{ek}_gun.csv")

    kodlar = np.array([v.istasyon.kod for v, _ in noktalar])
    satirlar = {
        ad: {kod: float(np.nanmean(h[kodlar == kod])) for kod in dict.fromkeys(kodlar)}
        for ad, h in hata.items()
    }
    istasyon_tablosu = pd.DataFrame(satirlar).T
    print(f"\nİstasyona göre {olcut}, {gun_sayisi} günün ortalaması")
    print(istasyon_tablosu.round(basamak).to_string())
    istasyon_tablosu.round(basamak + 1).to_csv(cikti / f"{d.ad}{ek}_istasyon.csv")

    haftalar = np.array([v.zaman[k].toordinal() // 7 for v, k in noktalar])
    if TFM_NWP in hata:
        print("\nTimesFM 3.0 + NWP ile fark; eksi değer TimesFM 3.0 + NWP daha iyi demek")
        for rakip in (NWP, NWP_KALIBRE if d.ikili else NWP_DUZELTILMIS):
            for etiket, dilim in (("1-3. gün", slice(0, 72)), ("4-7. gün", slice(72, ayar.ufuk))):
                ort, alt, ust = fark_guven_araligi(
                    hata[TFM_NWP][:, dilim], hata[rakip][:, dilim], haftalar
                )
                print(
                    f"  {rakip} | {etiket}: {ort:+.{basamak}f} "
                    f"(%95: {alt:+.{basamak}f} .. {ust:+.{basamak}f})"
                )

    baslangiclar = np.array([str(v.zaman[k].date()) for v, k in noktalar])
    np.savez_compressed(
        cikti / f"{d.ad}{ek}_hatalar.npz",
        kod=kodlar,
        baslangic=baslangiclar,
        **{ad: h for ad, h in hata.items()},
    )


def ayar_oku() -> Ayar:
    """Komut satırı seçeneklerini okur."""
    ayrici = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ayrici.add_argument("--degisken", choices=list(DEGISKENLER), default=SICAKLIK.ad)
    ayrici.add_argument("--veri-baslangic", type=date.fromisoformat, default=date(2025, 6, 1))
    ayrici.add_argument("--veri-bitis", type=date.fromisoformat, default=VARSAYILAN_VERI_BITIS)
    ayrici.add_argument(
        "--test-baslangic",
        type=date.fromisoformat,
        default=VARSAYILAN_TEST_BASLANGIC,
        help="ilk tahmin başlangıç günü, YYYY-AA-GG",
    )
    ayrici.add_argument(
        "--test-bitis",
        type=date.fromisoformat,
        default=VARSAYILAN_TEST_BITIS,
        help="son tahmin başlangıç günü, YYYY-AA-GG",
    )
    ayrici.add_argument("--adim-gun", type=int, default=3)
    ayrici.add_argument("--baglam", type=int, default=2048, help="geçmiş uzunluğu, saat")
    ayrici.add_argument("--ufuk", type=int, default=168, help="tahmin uzunluğu, saat (en çok 168)")
    ayrici.add_argument("--timesfm-yok", action="store_true", help="TimesFM'i çalıştırma")
    secim = ayrici.parse_args()
    if not 24 <= secim.ufuk <= 168 or secim.ufuk % 24 != 0:
        ayrici.error("ufuk 24'ün katı ve en çok 168 olmalı.")
    if secim.test_baslangic > secim.test_bitis:
        ayrici.error("test başlangıcı test bitişinden sonra olamaz.")
    if secim.test_bitis > secim.veri_bitis:
        ayrici.error(f"test bitişi veri bitişinden ({secim.veri_bitis}) sonra olamaz.")
    return Ayar(
        veri_bitis=secim.veri_bitis,
        veri_baslangic=secim.veri_baslangic,
        test_baslangic=secim.test_baslangic,
        test_bitis=secim.test_bitis,
        adim_gun=secim.adim_gun,
        baglam=secim.baglam,
        ufuk=secim.ufuk,
        timesfm=not secim.timesfm_yok,
        degisken=DEGISKENLER[secim.degisken],
    )


if __name__ == "__main__":
    calistir(ayar_oku(), KOK / "data", KOK / "sonuclar")
