from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from hava import veri
from hava.istasyonlar import Istasyon
from hava.yagis_miktari import (
    Ayar,
    GunlukVeri,
    baslangic_konumlari,
    nwp_gunluk_dik,
    nwp_olcekli,
    olcek_katsayisi,
)

GHCNH = """STATION|Station_name|DATE|LATITUDE|LONGITUDE|ELEVATION|temperature|precipitation_24_hour
TUM00017130|ANKARA/CENTRAL|2026-01-01T00:00:00|39.95|32.8833|891.0|1.0|
TUM00017130|ANKARA/CENTRAL|2026-01-01T06:00:00|39.95|32.8833|891.0|2.0|4.2
TUM00017130|ANKARA/CENTRAL|2026-01-01T12:00:00|39.95|32.8833|891.0|5.0|9.9
TUM00017130|ANKARA/CENTRAL|2026-01-02T06:00:00|39.95|32.8833|891.0|3.0|
TUM00017130|ANKARA/CENTRAL|2026-01-04T06:00:00|39.95|32.8833|891.0|3.0|0.0
"""


def test_ghcnh_sabah_raporlari_yalniz_06_utc_satirlarini_alir() -> None:
    tablo = veri.ghcnh_sabah_raporlari(GHCNH)
    assert list(tablo["zaman"]) == [
        pd.Timestamp("2026-01-01 06:00"),
        pd.Timestamp("2026-01-02 06:00"),
        pd.Timestamp("2026-01-04 06:00"),
    ]
    assert tablo["yagis_24s"].iloc[0] == pytest.approx(4.2)
    assert np.isnan(tablo["yagis_24s"].iloc[1])
    assert tablo["enlem"].iloc[0] == pytest.approx(39.95)


def test_gunluk_yagis_grup_yoksa_sifir_rapor_yoksa_nan(tmp_path: Path) -> None:
    yol = tmp_path / "ghcnh.csv"
    veri.ghcnh_sabah_raporlari(GHCNH).to_csv(yol, index=False)
    seri, konum = veri.gunluk_yagis(yol)
    assert list(seri.index) == list(pd.date_range("2026-01-01", "2026-01-04", freq="D"))
    assert seri.iloc[0] == pytest.approx(4.2)
    assert seri.iloc[1] == 0.0  # rapor var, yağış grubu yok: kuru gün
    assert np.isnan(seri.iloc[2])  # 3 Ocak'ta rapor yok
    assert seri.iloc[3] == 0.0
    assert konum == veri.Konum(enlem=39.95, boylam=32.8833, rakim=891.0)


def test_gunluk_topla_pencere_0600_utc_de_biter() -> None:
    saatler = pd.date_range("2026-01-01 00:00", "2026-01-03 23:00", freq="h")
    saatlik = pd.DataFrame({"g1": 0.0}, index=saatler)
    saatlik.loc[pd.Timestamp("2026-01-02 06:00"), "g1"] = 5.0  # 2 Ocak penceresinin son saati
    saatlik.loc[pd.Timestamp("2026-01-02 07:00"), "g1"] = 7.0  # 3 Ocak penceresinin ilk saati
    gunluk = veri.gunluk_topla(saatlik)
    assert gunluk.loc[pd.Timestamp("2026-01-02"), "g1"] == 5.0
    assert gunluk.loc[pd.Timestamp("2026-01-03"), "g1"] == 7.0
    # Eksik saati olan pencereler (ilk ve son) NaN olur.
    assert np.isnan(gunluk.loc[pd.Timestamp("2026-01-01"), "g1"])
    assert np.isnan(gunluk.loc[pd.Timestamp("2026-01-04"), "g1"])


def test_nwp_gunluk_dik_her_gun_icin_dogru_satiri_ve_gunu_secer() -> None:
    # nwp[k, t] = 100 * (k + 1) + t
    nwp = 100.0 * np.arange(1, 8)[:, None] + np.arange(50)[None, :]
    np.testing.assert_array_equal(
        nwp_gunluk_dik(nwp, baslangic=10, ufuk=7), [110, 211, 312, 413, 514, 615, 716]
    )


def test_olcek_katsayisi() -> None:
    olcum = np.full(200, 2.0)
    tahmin = np.full(200, 1.0)
    assert olcek_katsayisi(olcum, tahmin, baslangic=150) == pytest.approx(2.0)
    assert olcek_katsayisi(olcum * 100, tahmin, baslangic=150) == 4.0  # üst sınır
    assert olcek_katsayisi(olcum, np.zeros(200), baslangic=150) == 1.0  # tahmin toplamı sıfır


def test_olcek_katsayisi_gelecegi_ve_eksik_gunu_kullanmaz() -> None:
    olcum = np.full(200, 2.0)
    tahmin = np.full(200, 1.0)
    olcum[150:] = 1000.0
    olcum[100] = np.nan
    assert olcek_katsayisi(olcum, tahmin, baslangic=150) == pytest.approx(2.0)


def test_nwp_olcekli_her_ongoru_gununu_ayri_olcekler() -> None:
    nwp = np.repeat(np.arange(1, 8, dtype=float)[:, None], 200, axis=1)  # satır k-1 hep k mm
    olcum = np.full(200, 2.0)
    np.testing.assert_allclose(nwp_olcekli(olcum, nwp, baslangic=150, ufuk=7), 2.0)


def _gunluk_veri(gun_sayisi: int = 300) -> GunlukVeri:
    return GunlukVeri(
        istasyon=Istasyon("TEST", "Test"),
        gunler=pd.date_range("2026-01-01", periods=gun_sayisi, freq="D"),
        olcum=np.ones(gun_sayisi),
        nwp=np.ones((7, gun_sayisi)),
    )


def test_baslangic_konumlari_yalniz_secilen_donemi_alir() -> None:
    v = _gunluk_veri()
    ayar = Ayar(
        test_baslangic=date(2026, 6, 1), test_bitis=date(2026, 6, 10), baglam=100, timesfm=False
    )
    gunler = [v.gunler[k].date() for k in baslangic_konumlari(v, ayar)]
    assert gunler == [date(2026, 6, gun) for gun in range(1, 11)]


def test_baslangic_konumlari_ufuk_veri_sonunu_asmaz() -> None:
    v = _gunluk_veri()
    ayar = Ayar(
        test_baslangic=date(2026, 6, 1), test_bitis=date(2026, 11, 30), baglam=100, timesfm=False
    )
    assert max(baslangic_konumlari(v, ayar)) == len(v.gunler) - ayar.ufuk
