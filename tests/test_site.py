from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from hava import veri
from hava.haftalik import WEB_KAYIT_SURUMU
from hava.site import GECMIS_SAAT, istasyon_kaydi, karsilastirma_guncel_mi
from hava.tahmin import CanliSonuc, girdi_hazirla, saatlik_tablo

BAGLAM, UFUK = 48, 24


def _sonuc() -> CanliSonuc:
    saatler = pd.date_range("2026-12-01 00:00", "2026-12-20 23:00", freq="h")
    olcum = pd.Series(np.arange(saatler.size, dtype=float), index=saatler)
    olcum[olcum.index > pd.Timestamp("2026-12-12 14:00")] = np.nan
    nwp = pd.DataFrame({"g0": 100.0, "g1": 200.0}, index=saatler)
    girdi = girdi_hazirla(olcum, nwp, BAGLAM, UFUK)
    yuzdelik = np.tile(np.arange(9.0), (UFUK, 1))
    return CanliSonuc(
        kod="LTFM",
        konum=veri.Konum(enlem=41.26, boylam=28.74, rakim=99.0),
        olcum=olcum,
        ruzgar=pd.Series(20.0, index=saatler[:300]),
        girdi=girdi,
        saatlik=saatlik_tablo(girdi, yuzdelik),
    )


def _ek(sonuc: CanliSonuc) -> pd.DataFrame:
    ek = pd.DataFrame(
        {"hava_kodu": 3.0, "yagis_olasiligi": 40.0, "yagis": 0.2, "ruzgar": 15.0, "gunduz": 1.0},
        index=sonuc.girdi.saatler,
    )
    ek.iloc[-1] = np.nan  # NWP son saati kapsamıyor
    return ek


def test_istasyon_kaydi_saatlik_ve_gecmis_uzunluklari() -> None:
    sonuc = _sonuc()
    kayit = istasyon_kaydi(sonuc, _ek(sonuc))
    assert kayit["kod"] == "LTFM" and kayit["sehir"] == "İstanbul"
    assert len(kayit["saatlik"]) == UFUK
    assert len(kayit["gecmis"]) == GECMIS_SAAT
    assert kayit["saatlik"][0]["t"] == "2026-12-12T15:00Z"
    assert kayit["gecmis"][-1]["t"] == kayit["son_olcum"]["t"] == "2026-12-12T14:00Z"
    ilk = kayit["saatlik"][0]
    assert (ilk["s"], ilk["alt"], ilk["ust"], ilk["nwp"]) == (4.0, 0.0, 8.0, 100.0)
    assert (ilk["kod"], ilk["yo"], ilk["gunduz"]) == (3, 40, 1)
    assert kayit["son_olcum"]["r"] == 20.0


def test_istasyon_kaydi_eksik_degeri_null_yazar() -> None:
    sonuc = _sonuc()
    kayit = istasyon_kaydi(sonuc, _ek(sonuc))
    son = kayit["saatlik"][-1]
    assert son["kod"] is None and son["yo"] is None and son["r"] is None
    assert son["s"] == 4.0  # sıcaklık tahmini NWP ek alanlarına bağlı değil
    # NaN içeren belge geçerli JSON değildir; allow_nan=False bunu yakalar.
    json.dumps(kayit, allow_nan=False)


def test_karsilastirma_guncel_mi(tmp_path: Path) -> None:
    yol = tmp_path / "karsilastirma.json"
    dun = date(2026, 12, 11)
    assert not karsilastirma_guncel_mi(yol, dun)  # dosya yok
    yol.write_text("bozuk", encoding="utf-8")
    assert not karsilastirma_guncel_mi(yol, dun)
    hafta = {"ilk_gun": "2026-12-05", "son_gun": "2026-12-11"}
    yol.write_text(json.dumps(hafta), encoding="utf-8")
    assert not karsilastirma_guncel_mi(yol, dun)  # eski biçim: sürüm yok
    yol.write_text(json.dumps({**hafta, "surum": WEB_KAYIT_SURUMU}), encoding="utf-8")
    assert karsilastirma_guncel_mi(yol, dun)
    assert not karsilastirma_guncel_mi(yol, date(2026, 12, 12))  # bir gün eski
    yol.write_text(
        json.dumps({"ilk_gun": "2026-11-14", "son_gun": "2026-12-11", "surum": WEB_KAYIT_SURUMU}),
        encoding="utf-8",
    )
    assert not karsilastirma_guncel_mi(yol, dun)  # 7 günlük pencere değil
