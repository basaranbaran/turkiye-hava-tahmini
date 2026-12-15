'use strict';

// Türkiye Hava Tahmini sayfası. Veri: data/tahmin.json (hava.site üretir).

const DILIM = 'Europe/Istanbul';
// Veriyi GitHub Actions üretir ve GitHub Pages'e yükler. Sayfa başka bir alan adında
// (baranbasaran.com) yayınlanırken veriyi Pages'ten okur. Yerelde ve Pages'te kendi data/ klasörünü okur.
const PAGES_VERI_KOKU = 'https://basaranbaran.github.io/turkiye-hava-tahmini/data/';
const YEREL = ['localhost', '127.0.0.1', '[::1]', ''].includes(location.hostname);
const VERI_KOKU = YEREL || location.hostname.endsWith('.github.io') ? 'data/' : PAGES_VERI_KOKU;
const VERI_YOLU = `${VERI_KOKU}tahmin.json`;

/** Veri eksik ya da eskiyse gösterilen yönerge. Yerelde komutu, yayında bekleme notunu verir. */
function yenilemeNotu(onEk) {
  if (YEREL) return [`${onEk} Yenilemek için `, dugum('code', '', 'uv run python -m hava.site'), ' komutunu çalıştır.'];
  return [`${onEk} Biraz sonra yeniden dene.`];
}

// "Yenile" düğmesi: veri 3 saatten eskiyse ziyaretçi yeni tahmini başlatır. Uç nokta baranbasaran.com'un
// Worker'ındadır (GitHub'daki iş akışını başlatır); yerelde ve GitHub Pages kopyasında yoktur.
const YENILEME_UCU = YEREL || location.hostname.endsWith('.github.io') ? null : '/api/hava-yenile';
const YENILEME_SAAT = 3;
const YOKLAMA_MS = 60000;
const YOKLAMA_SINIRI_MS = 25 * 60000;
const SAATLIK_ADET = 48;
const BAYAT_SAAT = 6;
const EN_AZ_GUN_SAATI = 12;
const SVG_AD_ALANI = 'http://www.w3.org/2000/svg';
const SAAT_MS = 3600000;

const bicim = {
  saat: new Intl.DateTimeFormat('tr-TR', { timeZone: DILIM, hour: '2-digit', hourCycle: 'h23' }),
  saatDakika: new Intl.DateTimeFormat('tr-TR', { timeZone: DILIM, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }),
  gunKisa: new Intl.DateTimeFormat('tr-TR', { timeZone: DILIM, weekday: 'short' }),
  gunUzun: new Intl.DateTimeFormat('tr-TR', { timeZone: DILIM, weekday: 'long' }),
  gunAy: new Intl.DateTimeFormat('tr-TR', { timeZone: DILIM, day: 'numeric', month: 'long' }),
  anahtar: new Intl.DateTimeFormat('en-CA', { timeZone: DILIM, year: 'numeric', month: '2-digit', day: '2-digit' }),
};

// WMO hava durumu kodu grupları. `onem` büyüdükçe günün simgesi olarak öne geçer.
const GRUPLAR = {
  acik: { ad: 'Açık', onem: 0 },
  az: { ad: 'Az bulutlu', onem: 1 },
  parcali: { ad: 'Parçalı bulutlu', onem: 2 },
  kapali: { ad: 'Kapalı', onem: 3 },
  sis: { ad: 'Sisli', onem: 4 },
  cisenti: { ad: 'Çisenti', onem: 5 },
  yagmur: { ad: 'Yağmurlu', onem: 6 },
  saganak: { ad: 'Sağanak yağışlı', onem: 6 },
  kar: { ad: 'Karlı', onem: 7 },
  firtina: { ad: 'Gök gürültülü sağanak', onem: 8 },
};
const YAGIS_ONEMI = 5;

const RENK_DURAKLARI = [
  [-10, [90, 200, 250]],
  [0, [100, 210, 255]],
  [10, [99, 230, 190]],
  [18, [200, 230, 100]],
  [25, [255, 214, 10]],
  [32, [255, 159, 10]],
  [40, [255, 69, 58]],
];

let veri = null;
let aktif = null;
let yenileme = 'yok'; // yok | hazir | basliyor | suruyor | gecikti | hata
let yoklama = 0;

const el = (kimlik) => document.getElementById(kimlik);
const sayi = (deger, basamak = 0) =>
  deger.toLocaleString('tr-TR', { minimumFractionDigits: basamak, maximumFractionDigits: basamak });
const derece = (deger) => (deger == null ? '–' : `${Math.round(deger) || 0}°`.replace('-', '−'));
const enKucuk = (dizi) => dizi.reduce((a, b) => Math.min(a, b), Infinity);
const enBuyuk = (dizi) => dizi.reduce((a, b) => Math.max(a, b), -Infinity);
const ortalama = (dizi) => dizi.reduce((a, b) => a + b, 0) / dizi.length;
const dolu = (dizi) => dizi.filter((deger) => deger != null);

function dugum(etiket, sinif, metin) {
  const d = document.createElement(etiket);
  if (sinif) d.className = sinif;
  if (metin != null) d.textContent = metin;
  return d;
}

function svgDugum(etiket, ozellikler = {}) {
  const d = document.createElementNS(SVG_AD_ALANI, etiket);
  for (const [ad, deger] of Object.entries(ozellikler)) d.setAttribute(ad, deger);
  return d;
}

function simge(ad) {
  const svg = svgDugum('svg', { viewBox: '0 0 32 32', 'aria-hidden': 'true' });
  svg.append(svgDugum('use', { href: `#i-${ad}` }));
  return svg;
}

function grup(kod) {
  if (kod == null) return null;
  if (kod === 0) return 'acik';
  if (kod === 1) return 'az';
  if (kod === 2) return 'parcali';
  if (kod === 3) return 'kapali';
  if (kod === 45 || kod === 48) return 'sis';
  if (kod >= 51 && kod <= 57) return 'cisenti';
  if (kod >= 61 && kod <= 67) return 'yagmur';
  if ((kod >= 71 && kod <= 77) || kod === 85 || kod === 86) return 'kar';
  if (kod >= 80 && kod <= 82) return 'saganak';
  if (kod >= 95) return 'firtina';
  return 'kapali';
}

function simgeAdi(grupAdi, gunduz) {
  switch (grupAdi) {
    case 'acik':
    case 'az':
      return gunduz ? 'gunes' : 'ay';
    case 'parcali':
      return gunduz ? 'parcali-gun' : 'parcali-gece';
    case 'sis':
      return 'sis';
    case 'cisenti':
    case 'yagmur':
    case 'saganak':
      return 'yagmur';
    case 'kar':
      return 'kar';
    case 'firtina':
      return 'firtina';
    default:
      return 'bulut';
  }
}

function arkaPlanTuru(grupAdi, gunduz) {
  if (['cisenti', 'yagmur', 'saganak', 'firtina'].includes(grupAdi)) return 'yagis';
  if (grupAdi === 'kar') return 'kar';
  const acik = ['acik', 'az', 'parcali'].includes(grupAdi);
  if (!gunduz) return acik ? 'gece' : 'gece-bulutlu';
  return acik ? 'acik' : 'bulutlu';
}

function sicaklikRengi(sicaklik) {
  const ilk = RENK_DURAKLARI[0];
  const son = RENK_DURAKLARI[RENK_DURAKLARI.length - 1];
  if (sicaklik <= ilk[0]) return `rgb(${ilk[1].join(',')})`;
  if (sicaklik >= son[0]) return `rgb(${son[1].join(',')})`;
  for (let i = 1; i < RENK_DURAKLARI.length; i += 1) {
    const [t1, r1] = RENK_DURAKLARI[i - 1];
    const [t2, r2] = RENK_DURAKLARI[i];
    if (sicaklik <= t2) {
      const oran = (sicaklik - t1) / (t2 - t1);
      return `rgb(${r1.map((kanal, k) => Math.round(kanal + (r2[k] - kanal) * oran)).join(',')})`;
    }
  }
  return `rgb(${son[1].join(',')})`;
}

// --- Günlere ayırma -------------------------------------------------------

function gunlereAyir(istasyon) {
  const gunler = new Map();
  for (const saat of istasyon.saatlik) {
    const anahtar = bicim.anahtar.format(saat.zaman);
    if (!gunler.has(anahtar)) gunler.set(anahtar, { zaman: saat.zaman, saatler: [], olculen: [] });
    gunler.get(anahtar).saatler.push(saat);
  }
  for (const olcum of istasyon.gecmis) {
    const gun = gunler.get(bicim.anahtar.format(olcum.zaman));
    if (gun && olcum.s != null) gun.olculen.push(olcum.s);
  }
  return [...gunler.values()];
}

function baskinGrup(saatler) {
  const sayac = new Map();
  for (const saat of saatler) {
    const ad = grup(saat.kod);
    if (ad) sayac.set(ad, (sayac.get(ad) || 0) + 1);
  }
  let secilen = null;
  for (const [ad, adet] of sayac) {
    const onem = GRUPLAR[ad].onem;
    const yagisli = onem >= YAGIS_ONEMI && adet >= 2;
    const puan = yagisli ? 1000 + onem : adet + onem / 100;
    if (!secilen || puan > secilen.puan) secilen = { ad, puan };
  }
  return secilen ? secilen.ad : null;
}

function gunOzeti(gun, bugun) {
  const tahminler = dolu(gun.saatler.map((saat) => saat.s));
  const olculen = bugun ? gun.olculen : [];
  const gunduzSaatleri = gun.saatler.filter((saat) => saat.gunduz === 1 && saat.kod != null);
  const simgeSaatleri = gunduzSaatleri.length >= 3 ? gunduzSaatleri : gun.saatler;
  // Olasılık simgeyle aynı saatlerden gelir. Böylece simge ve yüzde çelişmez.
  const olasiliklar = dolu(simgeSaatleri.map((saat) => saat.yo));
  return {
    zaman: gun.zaman,
    bugun,
    enDusuk: enKucuk(tahminler.concat(olculen)),
    enYuksek: enBuyuk(tahminler.concat(olculen)),
    bantAlt: enKucuk(dolu(gun.saatler.map((saat) => saat.alt)).concat(olculen)),
    bantUst: enBuyuk(dolu(gun.saatler.map((saat) => saat.ust)).concat(olculen)),
    grup: baskinGrup(simgeSaatleri),
    gunduz: gunduzSaatleri.length >= 3,
    olasilik: olasiliklar.length ? enBuyuk(olasiliklar) : null,
  };
}

function gunOzetleri(istasyon) {
  return gunlereAyir(istasyon)
    .map((gun, sira) => ({ gun, sira }))
    .filter(({ gun, sira }) => sira === 0 || gun.saatler.length >= EN_AZ_GUN_SAATI)
    .map(({ gun, sira }) => gunOzeti(gun, sira === 0));
}

// --- Bölümler -------------------------------------------------------------

function ozetCiz(istasyon, gunler) {
  const ilk = istasyon.saatlik[0];
  const ilkGrup = grup(ilk.kod);
  const sicaklik = istasyon.son_olcum.s;
  document.body.dataset.tur = arkaPlanTuru(ilkGrup, ilk.gunduz !== 0);
  el('sehir-adi').textContent = istasyon.sehir;
  el('istasyon-adi').textContent = `${istasyon.ad} · ${istasyon.kod}`;
  el('derece').textContent = derece(sicaklik);
  el('derece').setAttribute('aria-label', `Son ölçüm ${Math.round(sicaklik)} derece`);
  el('durum').textContent = ilkGrup ? GRUPLAR[ilkGrup].ad : '';
  el('uclar').textContent = `En yüksek ${derece(gunler[0].enYuksek)}  ·  En düşük ${derece(gunler[0].enDusuk)}`;
  const uretim = new Date(veri.uretildi);
  el('olcum-zamani').textContent =
    `Son ölçüm ${bicim.saatDakika.format(istasyon.son_olcum.zaman)}  ·  ` +
    `Veri üretimi ${bicim.gunAy.format(uretim)} ${bicim.saatDakika.format(uretim)}`;

  bayatCiz();
}

// --- Yenileme -------------------------------------------------------------

const veriYasi = () => (Date.now() - new Date(veri.uretildi).getTime()) / SAAT_MS;

/** Üst bilginin altındaki not: verinin yaşı, varsa Yenile düğmesi ya da süren yenilemenin durumu. */
function bayatCiz() {
  const kutu = el('bayat');
  const yas = veriYasi();
  const yasMetni = `Bu veri ${sayi(Math.round(yas))} saat önce üretildi.`;
  const odakIcerde = kutu.contains(document.activeElement);
  const satir = (...icerik) => {
    const metin = dugum('span');
    metin.append(...icerik);
    return metin;
  };

  if (yenileme === 'suruyor') {
    kutu.replaceChildren(satir('Yeni tahmin hazırlanıyor. Yaklaşık 10 dakika sürer; sayfa kendiliğinden güncellenir.'));
  } else if (yenileme === 'gecikti') {
    kutu.replaceChildren(satir('Yenileme beklenenden uzun sürdü. Sayfayı biraz sonra yeniden aç.'));
  } else if (yenileme !== 'yok') {
    const bekliyor = yenileme === 'basliyor';
    const dugme = dugum('button', 'yenile', bekliyor ? 'Başlatılıyor…' : 'Yenile');
    dugme.type = 'button';
    // disabled yerine aria-disabled: klavye odağı düğmede kalır.
    dugme.setAttribute('aria-disabled', String(bekliyor));
    dugme.addEventListener('click', yenilemeyiBaslat);
    const ek = yenileme === 'hata' ? ' Yenileme başlatılamadı; biraz sonra yeniden dene.' : '';
    kutu.replaceChildren(satir(yasMetni + ek), dugme);
  } else if (yas >= BAYAT_SAAT) {
    kutu.replaceChildren(YEREL ? satir(...yenilemeNotu(yasMetni)) : satir(yasMetni));
  } else {
    kutu.hidden = true;
    return;
  }
  kutu.setAttribute('role', 'status');
  kutu.tabIndex = -1;
  kutu.hidden = false;
  if (odakIcerde) (kutu.querySelector('.yenile') || kutu).focus();
}

function yoklamayiDurdur() {
  clearInterval(yoklama);
  yoklama = 0;
}

/** Yenileme sürerken dakikada bir yayındaki veriye bakar; yeni üretim gelince sayfayı onunla çizer. */
function yoklamayiBaslat() {
  if (yoklama) return;
  const bitis = Date.now() + YOKLAMA_SINIRI_MS;
  let istekte = false;
  yoklama = setInterval(async () => {
    if (istekte) return;
    istekte = true;
    const geldi = await yeniVeriyiAl();
    istekte = false;
    if (geldi || Date.now() < bitis || yenileme !== 'suruyor') return;
    yoklamayiDurdur();
    yenileme = 'gecikti';
    bayatCiz();
  }, YOKLAMA_MS);
}

/** Sunucunun yanıtını sayfa durumuna çevirir. `basildi`: ziyaretçi düğmeye bastı. */
function yenilemeSonucu(durum, basildi) {
  if (durum === 'basladi' || durum === 'suruyor') {
    yenileme = 'suruyor';
    yoklamayiBaslat();
  } else if (durum === 'taze') {
    // Yayındaki veri sayfadakinden yeni: beklemeden al.
    yenileme = 'yok';
    yeniVeriyiAl();
  } else if (durum === 'hazir') {
    yenileme = 'hazir';
  } else {
    yenileme = basildi ? 'hata' : 'yok';
  }
  bayatCiz();
}

let denetimde = false;

/** Veri 3 saatten eskiyse sunucuya sorar: düğme gösterilsin mi, bir yenileme sürüyor mu? */
async function yenilemeyiDenetle() {
  if (!YENILEME_UCU || !veri || denetimde || yenileme !== 'yok' || veriYasi() < YENILEME_SAAT) return;
  denetimde = true;
  try {
    const yanit = await fetch(YENILEME_UCU, { cache: 'no-store' });
    const govde = yanit.ok ? await yanit.json() : {};
    yenilemeSonucu(govde.durum || 'kapali', false);
  } catch (hata) {
    /* uç noktaya ulaşılamadı: düğme gösterilmez */
  } finally {
    denetimde = false;
  }
}

async function yenilemeyiBaslat() {
  if (yenileme !== 'hazir' && yenileme !== 'hata') return;
  yenileme = 'basliyor';
  bayatCiz();
  let durum = 'hata';
  try {
    const yanit = await fetch(YENILEME_UCU, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
      cache: 'no-store',
    });
    const govde = await yanit.json();
    durum = govde.durum || 'hata';
  } catch (hata) {
    /* ağ hatası ya da JSON olmayan yanıt: durum "hata" kalır */
  }
  yenilemeSonucu(durum, true);
}

function saatlerCiz(istasyon) {
  const kap = el('saatler');
  const parcalar = istasyon.saatlik.slice(0, SAATLIK_ADET).map((saat) => {
    const yerelSaat = bicim.saat.format(saat.zaman);
    const gunBasi = yerelSaat === '00';
    const grupAdi = grup(saat.kod);
    const kutu = dugum('div', gunBasi ? 'saat gun-basi' : 'saat');
    kutu.setAttribute('role', 'listitem');
    kutu.setAttribute(
      'aria-label',
      `${bicim.gunUzun.format(saat.zaman)} ${yerelSaat}:00, ${Math.round(saat.s)} derece` +
        (grupAdi ? `, ${GRUPLAR[grupAdi].ad}` : ''),
    );
    kutu.append(
      dugum('span', 'ne-zaman', gunBasi ? bicim.gunKisa.format(saat.zaman) : yerelSaat),
      simge(simgeAdi(grupAdi, saat.gunduz !== 0)),
      dugum('span', 'olasilik', saat.yo != null && saat.yo >= 20 ? `%${saat.yo}` : ''),
      dugum('span', 'sicaklik', derece(saat.s)),
    );
    return kutu;
  });
  kap.replaceChildren(...parcalar);
  kap.scrollLeft = 0;
}

function gunlerCiz(gunler) {
  const taban = enKucuk(gunler.map((gun) => gun.bantAlt));
  const tavan = enBuyuk(gunler.map((gun) => gun.bantUst));
  const genislik = Math.max(tavan - taban, 1);
  const yuzde = (deger) => `${(Math.max(0, Math.min(1, deger)) * 100).toFixed(1)}%`;
  const cubuk = (sinif, alt, ust) => {
    const parca = dugum('span', sinif);
    const orta = ((alt + ust) / 2 - taban) / genislik;
    const yari = Math.max((ust - alt) / genislik / 2, 0.02);
    parca.style.setProperty('--bas', yuzde(orta - yari));
    parca.style.setProperty('--son', yuzde(1 - orta - yari));
    return parca;
  };

  const satirlar = gunler.map((gun) => {
    const satir = dugum('div', 'gun');
    const durum = gun.grup ? GRUPLAR[gun.grup].ad : '';
    const olasilik = gun.olasilik != null && gun.olasilik >= 20 ? `%${gun.olasilik}` : '';
    satir.setAttribute('role', 'listitem');
    satir.setAttribute(
      'aria-label',
      `${gun.bugun ? 'Bugün' : bicim.gunUzun.format(gun.zaman)}: en düşük ${Math.round(gun.enDusuk)}, ` +
        `en yüksek ${Math.round(gun.enYuksek)} derece${durum ? `, ${durum}` : ''}` +
        (olasilik ? `, yağış olasılığı ${olasilik}` : ''),
    );
    const aralik = dugum('span', 'aralik');
    const cekirdek = cubuk('cekirdek', gun.enDusuk, gun.enYuksek);
    cekirdek.style.background =
      `linear-gradient(90deg, ${sicaklikRengi(gun.enDusuk)}, ${sicaklikRengi(gun.enYuksek)})`;
    aralik.append(cubuk('bant', gun.bantAlt, gun.bantUst), cekirdek);
    satir.append(
      dugum('span', 'ad', gun.bugun ? 'Bugün' : bicim.gunKisa.format(gun.zaman)),
      simge(simgeAdi(gun.grup, gun.gunduz)),
      dugum('span', 'olasilik', olasilik),
      dugum('span', 'en-dusuk', derece(gun.enDusuk)),
      aralik,
      dugum('span', 'en-yuksek', derece(gun.enYuksek)),
    );
    return satir;
  });
  el('gunler').replaceChildren(...satirlar);
}

function degerYaz(kimlik, deger, birim) {
  const hedef = el(kimlik);
  hedef.replaceChildren(deger);
  if (birim) hedef.append(dugum('small', '', ` ${birim}`));
}

function kutularCiz(istasyon) {
  const gun = istasyon.saatlik.slice(0, 24);
  const ruzgarlar = dolu(gun.map((saat) => saat.r));
  const yagislar = dolu(gun.map((saat) => saat.y));
  const olasiliklar = dolu(gun.map((saat) => saat.yo));
  const olculenRuzgar = istasyon.son_olcum.r;

  degerYaz('ruzgar-deger', olculenRuzgar == null ? '–' : sayi(Math.round(olculenRuzgar)), 'km/sa');
  el('ruzgar-alt').textContent = ruzgarlar.length
    ? `Son ölçüm. 24 saatte en çok ${sayi(Math.round(enBuyuk(ruzgarlar)))} km/sa (NWP).`
    : 'Son ölçüm.';

  const toplam = yagislar.reduce((a, b) => a + b, 0);
  degerYaz('yagis-deger', yagislar.length ? sayi(toplam, 1) : '–', 'mm');
  el('yagis-alt').textContent = olasiliklar.length
    ? `Önümüzdeki 24 saat (NWP). En yüksek olasılık %${enBuyuk(olasiliklar)}.`
    : 'Önümüzdeki 24 saat (NWP).';

  const yariGenislik = (gunSirasi) => {
    const dilim = istasyon.saatlik.slice(gunSirasi * 24, gunSirasi * 24 + 24);
    return dilim.length ? ortalama(dilim.map((saat) => (saat.ust - saat.alt) / 2)) : null;
  };
  const [g1, g3, g7] = [yariGenislik(0), yariGenislik(2), yariGenislik(6)];
  degerYaz('bant-deger', g1 == null ? '–' : `±${sayi(g1, 1)}°`);
  el('bant-alt').textContent =
    '1. günde bandın yarı genişliği.' +
    (g3 != null ? ` 3. gün ±${sayi(g3, 1)}°.` : '') +
    (g7 != null ? ` 7. gün ±${sayi(g7, 1)}°.` : '');

  el('yontem-deger').textContent = veri.yontem;
  el('yontem-alt').textContent = 'Sıcaklığı model üretir. Simge, yağış ve rüzgâr ham NWP değeridir.';
  el('bant-notu').textContent = veri.bant_notu || '';
}

// --- Grafik ---------------------------------------------------------------

function yolMetni(noktalar) {
  return noktalar.map(([x, y], sira) => `${sira ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`).join('');
}

function grafikCiz(istasyon) {
  const kap = el('grafik');
  const genislik = kap.clientWidth;
  const yukseklik = kap.clientHeight;
  if (!genislik || !yukseklik) return;
  const kenar = { sol: 32, sag: 10, ust: 10, alt: 24 };

  const olcumler = istasyon.gecmis.filter((olcum) => olcum.s != null);
  const tahminler = istasyon.saatlik;
  const noktalar = olcumler
    .map((olcum) => ({ zaman: olcum.zaman, olcum: olcum.s }))
    .concat(tahminler.map((saat) => ({ zaman: saat.zaman, tahmin: saat })));
  const t0 = noktalar[0].zaman.getTime();
  const t1 = noktalar[noktalar.length - 1].zaman.getTime();

  const hepsi = olcumler
    .map((olcum) => olcum.s)
    .concat(tahminler.flatMap((saat) => [saat.alt, saat.ust, saat.nwp]));
  const adim = enBuyuk(hepsi) - enKucuk(hepsi) > 14 ? 5 : 2;
  const taban = Math.floor((enKucuk(hepsi) - 0.5) / adim) * adim;
  const tavan = Math.ceil((enBuyuk(hepsi) + 0.5) / adim) * adim;

  const x = (zaman) => kenar.sol + ((zaman.getTime() - t0) / (t1 - t0)) * (genislik - kenar.sol - kenar.sag);
  const y = (deger) => kenar.ust + ((tavan - deger) / (tavan - taban)) * (yukseklik - kenar.ust - kenar.alt);
  const altKenar = yukseklik - kenar.alt;

  const svg = svgDugum('svg', { viewBox: `0 0 ${genislik} ${yukseklik}`, 'aria-hidden': 'true' });

  for (let deger = taban; deger <= tavan; deger += adim) {
    svg.append(svgDugum('line', { class: 'izgara', x1: kenar.sol, x2: genislik - kenar.sag, y1: y(deger), y2: y(deger) }));
    const etiket = svgDugum('text', { x: kenar.sol - 7, y: y(deger), 'text-anchor': 'end', dy: '0.35em' });
    etiket.textContent = `${deger}°`;
    svg.append(etiket);
  }

  // Gün sınırları ve gün adları (yerel gece yarısı).
  const sinirlar = noktalar.filter((nokta) => bicim.saat.format(nokta.zaman) === '00').map((nokta) => nokta.zaman);
  const kenarlar = [noktalar[0].zaman, ...sinirlar, noktalar[noktalar.length - 1].zaman];
  for (const sinir of sinirlar) {
    svg.append(svgDugum('line', { class: 'gun-cizgisi', x1: x(sinir), x2: x(sinir), y1: kenar.ust, y2: altKenar }));
  }
  for (let i = 0; i < kenarlar.length - 1; i += 1) {
    const [sol, sag] = [x(kenarlar[i]), x(kenarlar[i + 1])];
    if (sag - sol < 34) continue;
    const etiket = svgDugum('text', { x: (sol + sag) / 2, y: yukseklik - 6, 'text-anchor': 'middle' });
    etiket.textContent = bicim.gunKisa.format(new Date(kenarlar[i].getTime() + SAAT_MS));
    svg.append(etiket);
  }

  const ust = tahminler.map((saat) => [x(saat.zaman), y(saat.ust)]);
  const alt = tahminler.map((saat) => [x(saat.zaman), y(saat.alt)]).reverse();
  svg.append(
    svgDugum('path', { class: 'bant', d: `${yolMetni(ust.concat(alt))}Z` }),
    svgDugum('path', { class: 'nwp', d: yolMetni(tahminler.map((saat) => [x(saat.zaman), y(saat.nwp)])) }),
    svgDugum('path', { class: 'tahmin', d: yolMetni(tahminler.map((saat) => [x(saat.zaman), y(saat.s)])) }),
  );
  if (olcumler.length > 1) {
    svg.append(svgDugum('path', { class: 'olcum', d: yolMetni(olcumler.map((olcum) => [x(olcum.zaman), y(olcum.s)])) }));
  }
  const simdi = x(tahminler[0].zaman);
  svg.append(svgDugum('line', { class: 'simdi', x1: simdi, x2: simdi, y1: kenar.ust, y2: altKenar }));

  const imlec = svgDugum('line', { class: 'imlec', y1: kenar.ust, y2: altKenar });
  const nokta = svgDugum('circle', { class: 'nokta', r: 4.5 });
  svg.append(imlec, nokta);
  kap.replaceChildren(svg);

  const okuma = el('okuma');
  const goster = (olay) => {
    const kutu = kap.getBoundingClientRect();
    const zaman = t0 + ((olay.clientX - kutu.left - kenar.sol) / (genislik - kenar.sol - kenar.sag)) * (t1 - t0);
    let secili = noktalar[0];
    for (const aday of noktalar) {
      if (Math.abs(aday.zaman.getTime() - zaman) < Math.abs(secili.zaman.getTime() - zaman)) secili = aday;
    }
    const deger = secili.tahmin ? secili.tahmin.s : secili.olcum;
    const konum = x(secili.zaman);
    imlec.setAttribute('x1', konum);
    imlec.setAttribute('x2', konum);
    nokta.setAttribute('cx', konum);
    nokta.setAttribute('cy', y(deger));
    const an = `${bicim.gunKisa.format(secili.zaman)} ${bicim.saatDakika.format(secili.zaman)}`;
    okuma.textContent = secili.tahmin
      ? `${an} · ${sayi(deger, 1)}° (${sayi(secili.tahmin.alt, 1)}° – ${sayi(secili.tahmin.ust, 1)}°) · NWP ${sayi(secili.tahmin.nwp, 1)}°`
      : `${an} · ölçüm ${sayi(deger, 0)}°`;
    kap.classList.add('etkin');
  };
  const gizle = () => {
    kap.classList.remove('etkin');
    okuma.textContent = '';
  };

  kap.onpointerdown = (olay) => {
    kap.setPointerCapture(olay.pointerId);
    goster(olay);
  };
  kap.onpointermove = (olay) => {
    if (olay.pointerType === 'mouse' || kap.hasPointerCapture(olay.pointerId)) goster(olay);
  };
  kap.onpointerup = (olay) => {
    if (olay.pointerType !== 'mouse') gizle();
  };
  kap.onpointercancel = gizle;
  kap.onpointerleave = (olay) => {
    if (!kap.hasPointerCapture(olay.pointerId)) gizle();
  };
}

// --- Şehir seçimi ve yükleme ---------------------------------------------

/* Geçen haftanın karşılaştırması: ölçüm, hava durumu modelleri ve bizim tahmin. */
const KARSILASTIRMA_YOLU = `${VERI_KOKU}karsilastirma.json`;
const SAPMA_ESIGI = 3; // °C; bu kadar sapan değer sarı görünür
const gunBicimi = new Intl.DateTimeFormat('tr-TR', { weekday: 'short', day: 'numeric', timeZone: 'UTC' });
const tarihBicimi = new Intl.DateTimeFormat('tr-TR', { day: 'numeric', month: 'long', timeZone: 'UTC' });
const oncekiOran = new Map();
let karsilastirma = null;
let ongoru = 0; // 0 tabanlı: 0 = 1 gün önceden
let kapsam = 'sehir'; // sıralama: 'sehir' = seçili şehir, 'hepsi' = bütün şehirlerin ortalaması

const hataMetni = (deger) => (deger == null ? '–' : `${sayi(deger, 2)}°`);
const gunTarihi = (metin) => new Date(`${metin}T12:00:00Z`);

function donemMetni() {
  const ilk = gunTarihi(karsilastirma.ilk_gun);
  const son = gunTarihi(karsilastirma.son_gun);
  const ayniAy = ilk.getUTCMonth() === son.getUTCMonth();
  return `${ayniAy ? ilk.getUTCDate() : tarihBicimi.format(ilk)}–${tarihBicimi.format(son)}`;
}

function kapsamSeciciKur() {
  const kap = el('kapsam-secici');
  kap.replaceChildren();
  for (const deger of ['sehir', 'hepsi']) {
    const dugme = dugum('button', 'ongoru');
    dugme.type = 'button';
    dugme.dataset.kapsam = deger;
    dugme.addEventListener('click', () => {
      kapsam = deger;
      siralamaCiz();
    });
    kap.append(dugme);
  }
}

function siralamaCiz() {
  const k = karsilastirma;
  const sehir = k.sehirler.find((kayit) => kayit.kod === aktif.kod);
  const sehirde = kapsam === 'sehir' && Boolean(sehir);
  const hatalar = sehirde ? sehir.hata : k.hata;
  const hepsiAdi = `${k.sehirler.length} şehrin ortalaması`;
  for (const dugme of el('kapsam-secici').children) {
    const sehirDugmesi = dugme.dataset.kapsam === 'sehir';
    dugme.textContent = sehirDugmesi ? aktif.sehir : hepsiAdi;
    dugme.hidden = sehirDugmesi && !sehir;
    dugme.setAttribute('aria-pressed', String(sehirDugmesi === sehirde));
  }

  const tavan = enBuyuk(dolu(Object.values(hatalar).flat()));
  const satirlar = k.kaynaklar
    .map((kaynak) => ({ kaynak, hata: hatalar[kaynak.ad][ongoru] }))
    .sort((a, b) => (a.hata ?? Infinity) - (b.hata ?? Infinity));

  const dugumler = satirlar.map(({ kaynak, hata }, sira) => {
    const satir = dugum('li', 'sira');
    if (kaynak.ad === k.bizim) satir.classList.add('bizim');
    if (hata == null) satir.classList.add('yok');
    const ad = dugum('span', 'sira-ad', kaynak.etiket);
    if (sira === 0 && hata != null) ad.append(dugum('span', 'rozet', 'en doğru'));
    ad.append(dugum('small', '', hata == null ? 'arşivde bu gün yok' : kaynak.aciklama));
    const cubuk = dugum('span', 'sira-cubuk');
    cubuk.setAttribute('aria-hidden', 'true');
    const dolgu = dugum('span', 'sira-dolgu');
    const oran = hata == null ? 0 : hata / tavan;
    // Çubuk önceki değerinden yeni değerine kayar.
    dolgu.style.setProperty('--oran', oncekiOran.get(kaynak.ad) ?? 0);
    oncekiOran.set(kaynak.ad, oran);
    requestAnimationFrame(() => requestAnimationFrame(() => dolgu.style.setProperty('--oran', oran)));
    cubuk.append(dolgu);
    satir.append(ad, cubuk, dugum('span', 'sira-deger', hataMetni(hata)));
    return satir;
  });
  el('siralama').replaceChildren(...dugumler);
  el('b-siralama').textContent = `Ortalama hata · ${sehirde ? sehir.sehir : hepsiAdi}`;
  // Önbellekten gelen eski bir index.html'de künye yoktur; sıralama ve tablo yine çizilir.
  const kunye = el('k-ozet');
  if (kunye) kunye.replaceChildren(...kunyeOgeleri(k, sehirde ? sehir : null));
}

// Künyenin bir kutusu: küçük başlık ve altında satırlar. Satır ya düz metindir ya da [ad, değer] çiftidir.
function kunyeOgesi(baslik, satirlar) {
  const oge = dugum('div', 'kunye-oge');
  oge.append(dugum('dt', '', baslik));
  for (const { icerik, sinif } of satirlar) {
    const satir = dugum('dd', sinif || '');
    if (Array.isArray(icerik)) satir.append(dugum('span', '', icerik[0]), dugum('span', '', icerik[1]));
    else satir.textContent = icerik;
    oge.append(satir);
  }
  return oge;
}

// Sıralamanın altındaki künye: neyin karşılaştırıldığı ve günlük uçlardaki hata.
function kunyeOgeleri(k, sehir) {
  if (sehir) {
    return [
      kunyeOgesi('Kapsam', [
        { icerik: `Yalnız ${sehir.sehir} · ${sehir.gunler.length} gün` },
        { icerik: 'Bir şehrin bir haftası küçük bir örnektir.', sinif: 'ikincil' },
      ]),
    ];
  }

  const gunSayisi = k.sehirler[0].gunler.length;
  // Binlik noktası yok: "1.008 saat", yanındaki "1,08°" gibi ondalıklı sayılarla karışıyor.
  const saat = String(k.saat[ongoru]);
  const ogeler = [
    kunyeOgesi('Kapsam', [
      { icerik: `${k.sehirler.length} şehir · ${gunSayisi} gün` },
      { icerik: `Toplam ${saat} saatlik ölçüm`, sinif: 'ikincil' },
    ]),
  ];

  const bizim = k.uclar[k.bizim];
  const ham = k.uclar[k.ham];
  if (!bizim || !ham || bizim.alt[ongoru] == null || ham.alt[ongoru] == null) return ogeler;
  const hamAdi = (k.kaynaklar.find((kaynak) => kaynak.ad === k.ham) || { etiket: k.ham }).etiket;
  for (const [baslik, uc] of [['Günün en düşüğünde hata', 'alt'], ['Günün en yükseğinde hata', 'ust']]) {
    ogeler.push(
      kunyeOgesi(baslik, [
        { icerik: ['Bizim', hataMetni(bizim[uc][ongoru])] },
        { icerik: [hamAdi, hataMetni(ham[uc][ongoru])], sinif: 'ikincil' },
      ]),
    );
  }
  return ogeler;
}

function uclarHucresi(cift, olcum, sinif) {
  const hucre = dugum('td', sinif);
  if (!cift) {
    hucre.textContent = '–';
    return hucre;
  }
  const ust = dugum('span', 'ust', derece(cift[1]));
  const dusuk = dugum('span', 'dusuk', derece(cift[0]));
  if (olcum) {
    const sapti = (deger, gercek) => Math.abs(Math.round(deger) - Math.round(gercek)) >= SAPMA_ESIGI;
    if (sapti(cift[1], olcum[1])) ust.classList.add('sapmis');
    if (sapti(cift[0], olcum[0])) dusuk.classList.add('sapmis');
  }
  hucre.setAttribute('aria-label', `en yüksek ${derece(cift[1])}, en düşük ${derece(cift[0])}`);
  hucre.append(ust, dusuk);
  return hucre;
}

function karneCiz() {
  const k = karsilastirma;
  const sehir = k.sehirler.find((kayit) => kayit.kod === aktif.kod);
  el('karne-karti').hidden = !sehir;
  if (!sehir) return;
  el('b-karne').textContent = `${sehir.sehir}: ölçüm ve tahmin`;
  const kaynaklar = k.gun_kaynaklari
    .map((ad) => k.kaynaklar.find((kaynak) => kaynak.ad === ad))
    .filter(Boolean);
  const sutunSinifi = (kaynak) => (kaynak.ad === k.bizim ? 'bizim-sutun' : '');
  const baslikHucresi = (metin, sinif, kapsam) => {
    const hucre = dugum('th', sinif, metin);
    hucre.scope = kapsam;
    return hucre;
  };

  const basSatiri = dugum('tr');
  basSatiri.append(baslikHucresi('Gün', '', 'col'), baslikHucresi('Ölçüm', 'olcum-sutun', 'col'));
  for (const kaynak of kaynaklar) basSatiri.append(baslikHucresi(kaynak.kisa, sutunSinifi(kaynak), 'col'));
  const bas = dugum('thead');
  bas.append(basSatiri);

  const govde = dugum('tbody');
  for (const gun of sehir.gunler) {
    const satir = dugum('tr');
    satir.append(
      baslikHucresi(gunBicimi.format(gunTarihi(gun.gun)), '', 'row'),
      uclarHucresi(gun.olcum, null, 'olcum-sutun'),
    );
    for (const kaynak of kaynaklar) {
      satir.append(uclarHucresi(gun.tahmin[kaynak.ad][ongoru], gun.olcum, sutunSinifi(kaynak)));
    }
    govde.append(satir);
  }

  const altSatir = dugum('tr');
  altSatir.append(baslikHucresi('Ort. hata', '', 'row'), dugum('td', 'olcum-sutun', '–'));
  for (const kaynak of kaynaklar) {
    altSatir.append(dugum('td', sutunSinifi(kaynak), hataMetni(sehir.hata[kaynak.ad][ongoru])));
  }
  const alt = dugum('tfoot');
  alt.append(altSatir);
  el('karne').replaceChildren(bas, govde, alt);
}

function karsilastirmaCiz() {
  el('k-donem').textContent = `${donemMetni()} · tahmin ${ongoru + 1} gün önceden yapıldı`;
  siralamaCiz();
  karneCiz();
}

function ongoruSeciciKur() {
  const kap = el('ongoru-secici');
  kap.replaceChildren();
  if (ongoru >= karsilastirma.saat.length) ongoru = 0;
  karsilastirma.saat.forEach((_, k) => {
    const dugme = dugum('button', 'ongoru', String(k + 1));
    dugme.type = 'button';
    dugme.setAttribute('aria-label', `${k + 1} gün önceden`);
    dugme.setAttribute('aria-pressed', String(k === ongoru));
    dugme.addEventListener('click', () => {
      ongoru = k;
      for (const diger of kap.children) diger.setAttribute('aria-pressed', String(diger === dugme));
      karsilastirmaCiz();
    });
    kap.append(dugme);
  });
}

async function karsilastirmaYukle(onbellegiAtla) {
  const bolum = el('karsilastirma');
  bolum.hidden = false;
  try {
    const yanit = await fetch(onbellegiAtla ? `${KARSILASTIRMA_YOLU}?t=${Date.now()}` : KARSILASTIRMA_YOLU, { cache: 'no-store' });
    if (!yanit.ok) throw new Error(`HTTP ${yanit.status}`);
    const kayit = await yanit.json();
    if (!kayit.kaynaklar || !kayit.sehirler || !kayit.saat || !kayit.saat.length) throw new Error('boş veri');
    karsilastirma = kayit;
  } catch (hata) {
    el('k-donem').replaceChildren(...yenilemeNotu('Karşılaştırma verisi yüklenemedi.'));
    return;
  }
  ongoruSeciciKur();
  kapsamSeciciKur();
  el('k-icerik').hidden = false;
  karsilastirmaCiz();
}

function ciz() {
  const gunler = gunOzetleri(aktif);
  ozetCiz(aktif, gunler);
  saatlerCiz(aktif);
  gunlerCiz(gunler);
  kutularCiz(aktif);
  grafikCiz(aktif);
  if (karsilastirma) karsilastirmaCiz();
}

function sec(kod, yumusak) {
  const sira = Math.max(0, veri.istasyonlar.findIndex((istasyon) => istasyon.kod === kod));
  aktif = veri.istasyonlar[sira];
  el('sehirler').style.setProperty('--sira', sira);
  for (const dugme of document.querySelectorAll('.sehir')) {
    dugme.setAttribute('aria-pressed', String(dugme.dataset.kod === aktif.kod));
  }
  ciz();
  try {
    localStorage.setItem('hava.sehir', aktif.kod);
  } catch (hata) {
    /* gizli sekmede depolama kapalı olabilir */
  }
  const hareketAz = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (yumusak && !hareketAz) {
    el('icerik').animate([{ opacity: 0.35 }, { opacity: 1 }], { duration: 240, easing: 'ease-out' });
  }
}

function sehirleriKur() {
  const kap = el('sehirler');
  kap.style.setProperty('--adet', veri.istasyonlar.length);
  for (const eski of kap.querySelectorAll('.sehir')) eski.remove();
  for (const istasyon of veri.istasyonlar) {
    const dugme = dugum('button', 'sehir', istasyon.sehir);
    dugme.type = 'button';
    dugme.dataset.kod = istasyon.kod;
    dugme.setAttribute('aria-pressed', 'false');
    dugme.addEventListener('click', () => sec(istasyon.kod, true));
    kap.append(dugme);
  }
}

function zamanlariCoz() {
  for (const istasyon of veri.istasyonlar) {
    istasyon.son_olcum.zaman = new Date(istasyon.son_olcum.t);
    for (const saat of istasyon.saatlik) saat.zaman = new Date(saat.t);
    for (const olcum of istasyon.gecmis) olcum.zaman = new Date(olcum.t);
  }
}

/** Tahmin verisini indirir. `onbellegiAtla`: benzersiz sorguyla GitHub Pages önbelleğini (10 dk) atlar. */
async function veriGetir(onbellegiAtla) {
  const yanit = await fetch(onbellegiAtla ? `${VERI_YOLU}?t=${Date.now()}` : VERI_YOLU, { cache: 'no-store' });
  if (!yanit.ok) throw new Error(`HTTP ${yanit.status}`);
  const belge = await yanit.json();
  if (!belge.istasyonlar || !belge.istasyonlar.length) throw new Error('boş veri');
  return belge;
}

/** Veriyi sayfaya yerleştirir. İlk yüklemede ve her yenilemeden sonra çalışır. */
function veriyiUygula(belge) {
  const ilkKez = veri === null;
  const oncekiKod = aktif ? aktif.kod : null;
  veri = belge;
  yenileme = 'yok';
  yoklamayiDurdur();
  zamanlariCoz();
  sehirleriKur();
  el('mesaj').hidden = true;
  el('icerik').hidden = false;

  let kayitli = null;
  try {
    kayitli = localStorage.getItem('hava.sehir');
  } catch (hata) {
    /* depolama kapalı */
  }
  sec(oncekiKod || kayitli || veri.istasyonlar[0].kod, false);
  karsilastirmaYukle(!ilkKez);
}

/** Yayındaki veriyi önbelleği atlayarak alır. Yeni bir üretim varsa sayfayı onunla çizer ve true döner. */
async function yeniVeriyiAl() {
  let belge;
  try {
    belge = await veriGetir(true);
  } catch (hata) {
    return false;
  }
  if (belge.uretildi === veri.uretildi) return false;
  veriyiUygula(belge);
  return true;
}

async function yukle() {
  let belge;
  try {
    belge = await veriGetir(false);
  } catch (hata) {
    el('mesaj').replaceChildren(...yenilemeNotu('Tahmin verisi yüklenemedi.'));
    return;
  }
  veriyiUygula(belge);

  let bekleyen = 0;
  new ResizeObserver(() => {
    cancelAnimationFrame(bekleyen);
    bekleyen = requestAnimationFrame(() => grafikCiz(aktif));
  }).observe(el('grafik'));

  yenilemeyiDenetle();
  // Sekme yeniden öne gelince: süren yenileme varsa hemen bak, yoksa verinin yaşını yeniden değerlendir.
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return;
    if (yenileme === 'suruyor') yeniVeriyiAl();
    else yenilemeyiDenetle();
  });
}

yukle();
