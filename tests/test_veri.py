from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from hava import veri
from hava.backtest import Ayar, baslangic_konumlari, donem_eki

METAR = """station,valid,lon,lat,elevation,tmpc
LTFM,2026-11-01 00:50,28.7413,41.2629,120.47,15.00
LTFM,2026-11-01 01:20,28.7413,41.2629,120.47,13.00
LTFM,2026-11-01 01:50,28.7413,41.2629,120.47,M
LTFM,2026-11-01 04:50,28.7413,41.2629,120.47,11.00
"""


def test_metar_saatlik_yuvarlar_ve_eksigi_nan_birakir(tmp_path: Path) -> None:
    yol = tmp_path / "metar.csv"
    yol.write_text(METAR, encoding="utf-8")
    seri, konum = veri.metar_saatlik(yol)
    assert list(seri.index) == list(pd.date_range("2026-11-01 01:00", "2026-11-01 05:00", freq="h"))
    # 00:50 ve 01:20 aynı saate (01:00) yuvarlanır, ortalaması alınır.
    assert seri.iloc[0] == pytest.approx(14.0)
    assert np.isnan(seri.iloc[1:4]).all()
    assert seri.iloc[4] == pytest.approx(11.0)
    assert konum == veri.Konum(enlem=41.2629, boylam=28.7413, rakim=120.47)


METAR_UC_ALAN = """station,valid,lon,lat,elevation,tmpc,sknt,wxcodes
LTFM,2026-11-01 00:50,28.7413,41.2629,120.47,15.00,10.00,M
LTFM,2026-11-01 01:20,28.7413,41.2629,120.47,15.00,20.00,-SHRA BR
LTFM,2026-11-01 01:50,28.7413,41.2629,120.47,14.00,M,VCSH
LTFM,2026-11-01 02:50,28.7413,41.2629,120.47,M,M,M
"""


@pytest.mark.parametrize(
    ("kodlar", "beklenen"),
    [
        ("-SHRA", 1.0),
        ("+TSRA", 1.0),
        ("-SHRASN", 1.0),
        ("-DZ", 1.0),
        ("FZRA", 1.0),
        ("BR -RA", 1.0),
        ("BR", 0.0),
        ("BCFG", 0.0),
        ("VCSH", 0.0),
        ("VCTS", 0.0),
        ("TS", 0.0),
        ("BLSN", 0.0),
        ("RERA", 0.0),
        (float("nan"), 0.0),
    ],
)
def test_yagis_kodu_mu(kodlar: object, beklenen: float) -> None:
    assert veri.yagis_kodu_mu(kodlar) == beklenen


def test_metar_saatlik_ruzgari_kmsa_birimine_cevirir(tmp_path: Path) -> None:
    yol = tmp_path / "metar.csv"
    yol.write_text(METAR_UC_ALAN, encoding="utf-8")
    seri, _ = veri.metar_saatlik(yol, "sknt")
    assert seri.iloc[0] == pytest.approx(15.0 * veri.KNOT_KMSA)  # 10 ve 20 knot ortalaması
    assert np.isnan(seri.iloc[1])


def test_metar_saatlik_yagis_olayi(tmp_path: Path) -> None:
    yol = tmp_path / "metar.csv"
    yol.write_text(METAR_UC_ALAN, encoding="utf-8")
    seri, _ = veri.metar_saatlik(yol, "wxcodes")
    # 01:00: iki ölçümden biri yağışlı. 02:00: yalnız çevrede sağanak. 03:00: ölçüm eksik.
    assert seri.iloc[0] == 1.0
    assert seri.iloc[1] == 0.0
    assert np.isnan(seri.iloc[2])


def test_nwp_oku_istenen_alani_secer(tmp_path: Path) -> None:
    sutunlar = veri._nwp_sutunlari(veri.NWP_ALANLARI, veri.ONGORU_GUNLERI)
    tablo = pd.DataFrame({ad: [float(sira)] * 3 for sira, ad in enumerate(sutunlar)})
    tablo.insert(0, "zaman", pd.date_range("2026-01-01", periods=3, freq="h"))
    yol = tmp_path / "nwp.csv"
    tablo.to_csv(yol, index=False)
    ruzgar = veri.nwp_oku(yol, "wind_speed_10m")
    assert list(ruzgar.columns) == [f"g{k}" for k in range(8)]
    assert ruzgar["g0"].iloc[0] == 8.0  # ikinci alanın ilk sütunu
    assert veri._sutunlar_var(yol, sutunlar)
    assert not veri._sutunlar_var(yol, [*sutunlar, "olmayan_sutun"])


def test_bosluk_doldur() -> None:
    dizi = np.array([np.nan, 1.0, np.nan, 3.0, np.nan])
    np.testing.assert_allclose(veri.bosluk_doldur(dizi), [1.0, 1.0, 2.0, 3.0, 3.0])


def test_bosluk_doldur_bos_diziyi_reddeder() -> None:
    with pytest.raises(ValueError):
        veri.bosluk_doldur(np.array([np.nan, np.nan]))


def test_baslangic_konumlari_gecmis_ve_ufuk_sinirina_uyar() -> None:
    ayar = Ayar(
        veri_baslangic=date(2026, 1, 1),
        test_baslangic=date(2026, 1, 1),
        test_bitis=date(2026, 3, 31),
        adim_gun=3,
        baglam=240,
        ufuk=168,
        timesfm=False,
    )
    zaman = pd.date_range("2026-01-01", "2026-03-31 23:00", freq="h")
    konumlar = baslangic_konumlari(zaman, ayar)
    assert konumlar, "en az bir başlangıç olmalı"
    assert all(zaman[k].hour == 0 for k in konumlar)
    assert min(konumlar) >= 720  # sapma penceresi 720 saat
    assert max(konumlar) + ayar.ufuk <= len(zaman)
    assert all((b - a) == 72 for a, b in zip(konumlar, konumlar[1:]))


def test_baslangic_konumlari_veri_uzunsa_test_bitis_gununu_de_alir() -> None:
    ayar = Ayar(
        veri_baslangic=date(2026, 1, 1),
        veri_bitis=date(2026, 3, 31),
        test_baslangic=date(2026, 2, 10),
        test_bitis=date(2026, 2, 12),
        adim_gun=1,
        baglam=240,
        ufuk=168,
        timesfm=False,
    )
    assert ayar.son_veri_gunu == date(2026, 3, 31)
    zaman = pd.date_range("2026-01-01", "2026-03-31 23:00", freq="h")
    gunler = [zaman[k] for k in baslangic_konumlari(zaman, ayar)]
    assert gunler == list(pd.date_range("2026-02-10", "2026-02-12", freq="D"))


def test_ayar_veri_bitisi_yoksa_test_bitisini_kullanir() -> None:
    ayar = Ayar(
        veri_baslangic=date(2026, 1, 1),
        test_baslangic=date(2026, 2, 1),
        test_bitis=date(2026, 3, 31),
        adim_gun=1,
        baglam=240,
        ufuk=168,
        timesfm=False,
    )
    assert ayar.son_veri_gunu == date(2026, 3, 31)


def test_donem_eki_varsayilan_donemde_bostur() -> None:
    assert donem_eki(date(2025, 12, 1), date(2026, 11, 30)) == ""
    assert donem_eki(date(2026, 6, 1), date(2026, 8, 31)) == "_2026-06-01_2026-08-31"
