"""
Strateji, Süper Lider + Akıllı Çift Kalkan (XU100 & Hisse EMA50) ve Hibrit V/W Özel Mod Konfigürasyonu (V9.0)
- Giriş: Orijinal V8.0 (V/W soğuma + Net Hacim dönüşü) + Süper Lider Filtresi (RS60 >= %15, 52H Zirve >= -%15, Close > EMA200) + Endeks Kalkanı (XU100 > EMA50)
- Çıkış: Hisseye özel optimum Çıkış RSI (68-78) VEYA Akıllı Çift Kalkan (XU100 < EMA50 VE Hisse < EMA50 -> Nakit / PPF)
"""
import os
import json
import datetime
from dataclasses import dataclass
from typing import Dict, Any, Optional

STRATEGY_VERSION = "V9_SUPER_LEADER"
OPTIMAL_PARAMS_FILE = os.path.join(os.path.dirname(__file__), "optimal_params.json")

# Yedek (Fallback) 2020+ Hisse Bazlı En Kârlı Çıkış RSI Haritası
OPTIMAL_RSI_MAP = {
    # BIST 30 Şirketleri (30 Hisse — 2027 1. Çeyrek: ASTOR çıktı, HALKB girdi)
    "AEFES": 76, "AKBNK": 68, "ASELS": 76, "BIMAS": 69, "EKGYO": 78, "ENKAI": 70,
    "EREGL": 71, "FROTO": 78, "GARAN": 69, "GUBRF": 72, "HALKB": 76, "ISCTR": 77,
    "KCHOL": 78, "KRDMD": 77, "MGROS": 78, "PETKM": 69, "PGSUS": 77, "SAHOL": 78,
    "SASA": 78, "SISE": 74, "TAVHL": 78, "TCELL": 72, "THYAO": 73, "TOASO": 77,
    "TRALT": 74, "TRMET": 76, "TTKOM": 78, "TUPRS": 78, "VAKBN": 77, "YKBNK": 78,
    # BIST 30 - BIST 100 Arası Şirketler (70 Hisse)
    "AGHOL": 78, "AHGAZ": 78, "AKCNS": 71, "AKFYE": 68, "AKSA": 74, "AKSEN": 78,
    "ALARK": 78, "ALBRK": 72, "ALTNY": 77, "ANHYT": 78, "ANSGR": 74, "ARCLK": 74,
    "ASTOR": 78, "AYGAZ": 78, "BERA": 77, "BINHO": 68, "BRSAN": 74, "BRYAT": 71,
    "BTCIM": 74, "CANTE": 71, "CCOLA": 75, "CIMSA": 77, "CVKMD": 68, "CWENE": 68,
    "DOAS": 78, "DOHOL": 78, "ECILC": 78, "ECZYT": 68, "EGEEN": 78, "EGGUB": 73,
    "ENERY": 76, "ENJSA": 78, "ENTRA": 72, "EUREN": 76, "FENER": 76, "GLRMK": 74,
    "GLYHO": 71, "GRSEL": 71, "GWIND": 78, "HEKTS": 78, "ISDMR": 68, "ISMEN": 68,
    "KARSN": 76, "KATMR": 78, "KCAER": 78, "KORDS": 78, "LMKDC": 69, "MAVI": 74,
    "MPARK": 78, "OBAMS": 68, "ODAS": 78, "OTKAR": 78, "OYAKC": 74, "PAHOL": 68,
    "RGYAS": 78, "RYSAS": 77, "SNGYO": 68, "SOKM": 69, "TABGD": 68, "TCKRC": 78,
    "TKFEN": 74, "TRENJ": 74, "TRGYO": 74, "TSKB": 78, "TTRAK": 76, "TUKAS": 78,
    "TURSG": 77, "ULKER": 78, "VESTL": 75, "ZOREN": 78,
}

# BIST 30 Bilanço / Haber Akışı Negatif Olan Hisseler (Düzelene Kadar Uyarı Listesi)
BIST30_RISK_NOTES = {
    # 1. Derece Riskli (Net Zarar Açıklayan / Ağır Bilanço & Haber Baskısı)
    "PETKM": "🔴 ZARARDA (FAVÖK ve Net Zarar | Etilen-Nafta makası darlığı)",
    "SASA": "🔴 ZARARDA (Net Marj -%15,7 | Yüksek borç ve pay arz baskısı)",
    "EKGYO": "🔴 ZARARDA (Net Marj -%4,6, Kâr -%87 | Yüksek faiz & TMS-29)",
    "PGSUS": "🔴 ZARARDA (Net Marj -%0,8 | Artan personel/bakım maliyetleri)",
    # 2. Derece Dikkat (Zararda Olmayan Ama Kârı Sert Düşen / Sektörel Baskılı)
    "SISE": "🟡 ZAYIF BİLANÇO (Reel ciro -%12, ROE %3,2 | Cam/soda talebi zayıf)",
    "FROTO": "🟡 KÂR DARALMASI (Net kâr -%45, Ciro -%14 | Avrupa pazar daralması)",
    "MGROS": "🟡 KÂR DARALMASI (Net kâr -%56, Marj %1,5 | Maliyet & denetim haberleri)",
    "ENKAI": "🟡 KÂR DARALMASI (Net kâr -%70 | TMS-29 & değerleme etkisi)",
    "TRMET": "🟡 KÂR DARALMASI (Net kâr -%35 | TMS-29 parasal kayıp etkisi)",
    "TRALT": "🟡 KÂR DARALMASI (Net kâr -%26 | Üretim düşüşü & TMS-29 etkisi)",
    "GUBRF": "🟡 KÂR DARALMASI (Net kâr -%15 | Gübre marj baskısı)",
}


def get_stock_risk_note(symbol: Optional[str] = None) -> str:
    if not symbol:
        return ""
    clean = symbol.replace(".IS", "").strip().upper()
    return BIST30_RISK_NOTES.get(clean, "")



def load_optimal_params() -> Dict[str, Dict[str, Any]]:
    """
    Hisse bazlı hibrit giriş/soğuma/çıkış parametre tablosunu (optimal_params.json) okur.
    """
    if os.path.exists(OPTIMAL_PARAMS_FILE):
        try:
            with open(OPTIMAL_PARAMS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def save_optimal_params(params_map: Dict[str, Dict[str, Any]]) -> None:
    """
    Güncellenen hisse bazlı hibrit RSI parametrelerini optimal_params.json dosyasına kaydeder.
    """
    sorted_map = {k: params_map[k] for k in sorted(params_map.keys())}
    with open(OPTIMAL_PARAMS_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted_map, f, ensure_ascii=False, indent=2)


def get_stock_params(symbol: Optional[str] = None, default_exit: int = 72) -> Dict[str, Any]:
    """
    Belirtilen hissenin güncel hibrit özel parametrelerini döndürür:
    - exit_rsi: Özel satış hedefi (68-78)
    - reset_rsi: SAT sonrası yeni AL için RSI soğuma seviyesi (veya None)
    - strict_after_reset: True ise W-Tipi (önce RSI soğusun, kriterleri ondan sonra ara); False ise V-Tipi (eşzamanlı)
    - max_buy_rsi: Alım için izin verilen en yüksek RSI sınırı
    - cooldown_bars: SAT sonrası minimum bekleme bar sayısı
    - no_higher_bars: SAT fiyatından daha pahalıya almama süresi (bar)
    """
    if not symbol:
        return {
            "exit_rsi": int(default_exit),
            "reset_rsi": None,
            "strict_after_reset": False,
            "max_buy_rsi": 65.0,
            "cooldown_bars": 0,
            "no_higher_bars": 0,
            "calibrated_at": "",
        }

    clean = symbol.replace(".IS", "").strip().upper()
    all_params = load_optimal_params()
    if clean in all_params and isinstance(all_params[clean], dict):
        raw = all_params[clean]
        rst = raw.get("reset_rsi")
        return {
            "exit_rsi": int(raw.get("exit_rsi", OPTIMAL_RSI_MAP.get(clean, default_exit))),
            "reset_rsi": float(rst) if rst is not None else None,
            "strict_after_reset": bool(raw.get("strict_after_reset", False)) if rst is not None else False,
            "max_buy_rsi": float(raw.get("max_buy_rsi", 65.0)),
            "cooldown_bars": int(raw.get("cooldown_bars", 0)),
            "no_higher_bars": int(raw.get("no_higher_bars", 0)),
            "calibrated_at": str(raw.get("calibrated_at", "")),
        }

    return {
        "exit_rsi": int(OPTIMAL_RSI_MAP.get(clean, default_exit)),
        "reset_rsi": None,
        "strict_after_reset": False,
        "max_buy_rsi": 65.0,
        "cooldown_bars": 0,
        "no_higher_bars": 0,
        "calibrated_at": datetime.date.today().isoformat(),
    }


def format_stock_entry_rule(params: Dict[str, Any]) -> str:
    """
    Hissenin V-Tipi / W-Tipi hibrit giriş ve soğuma kuralını okunabilir Türkçe metne çevirir.
    """
    rst = params.get("reset_rsi")
    strict_w = bool(params.get("strict_after_reset", False))
    max_buy = float(params.get("max_buy_rsi", 65.0))
    cd = int(params.get("cooldown_bars", 0))
    nh = int(params.get("no_higher_bars", 0))

    parts = []
    if rst is not None:
        if strict_w:
            parts.append(f"W-Tipi (Önce RSI ≤ {int(rst)} ➔ Sonra Kriter)")
        else:
            parts.append(f"V-Tipi (RSI ≤ {int(rst)} Soğuma + İlk Dönüş)")

    parts.append(f"Alım RSI < {int(max_buy)}")
    if cd > 0:
        parts.append(f"{cd}g Bekle")
    if nh > 0:
        parts.append(f"{nh}g Pahalıdan Alma")

    if rst is None and max_buy >= 65.0 and cd == 0 and nh == 0:
        return "Güçlü Trend (Alım RSI < 65, Ek Bekleme Yok)"
    if rst is None:
        return "Trend Filtreli (" + " | ".join(parts) + ")"
    return " | ".join(parts)


def get_optimal_rsi(symbol: Optional[str] = None, default: int = 72) -> int:
    """
    Hissenin güncel özel RSI çıkış seviyesini döndürür.
    """
    if not symbol:
        return default
    return int(get_stock_params(symbol, default_exit=default)["exit_rsi"])


@dataclass
class StrategyConfig:
    # V9.0 Süper Lider + Akıllı Çift Kalkan (V8.0 Hibrit Motor Üzerine)
    nv_avg_length: int = 5                        # Net Hacim Ortalaması Periyodu (SMA 5)
    rsi_length: int = 14                          # Wilder RSI Periyodu
    rsi_max_buy: float = 65.0                     # Manuel mod seçilirse kullanılacak üst alım RSI sınırı
    use_per_stock_optimal_rsi: bool = True        # Hisse bazlı özel optimum Çıkış RSI aktif
    use_per_stock_entry_cooldown: bool = True     # Hibrit Mod: Hisse bazlı V-Tipi / W-Tipi Giriş & Soğuma aktif
    rsi_overbought: int = 72                      # Manuel mod seçilirse kullanılacak sabit çıkış RSI seviyesi
    use_fast_2bar_neg_flow: bool = True           # 2 ve 3 bar negatif akış dönüşlerini yakalar

    # V9.0 Süper Lider & Akıllı Çift Kalkan Parametreleri
    use_super_leader: bool = True                 # RS60 >= %15 + 52H Zirve >= -%15 + Close > EMA200 aktif
    min_rs60_pct: float = 15.0                    # 60 iş günlük Relatif Güç alt sınırı (Hisse - XU100 >= %15)
    max_dist_52h_pct: float = -15.0               # 52 haftalık zirveden izin verilen maksimum uzaklık (-%15)
    use_xu100_regime_filter: bool = True          # XU100 > EMA50 değilken yeni AL kapalı (PPF kalkanı)
    use_dual_ema50_shield: bool = True            # XU100 < EMA50 VE Hisse < EMA50 ise akıllı stop -> PPF
    index_symbol: str = "XU100.IS"

    # Portföy / Açık Sinyal Kuralları (Sadece BIST 30 | Sınırsız Takip — Önerilen: 3-4 Lider x %25-33 + PPF)
    max_open_positions: int = 30
    position_size_pct: float = 25.0

    # Tarih Filtresi (2020'den günümüze)
    use_date_filter: bool = True
    start_year: int = 2020
    start_month: int = 1
    start_day: int = 1

    @property
    def start_date_str(self) -> str:
        return f"{self.start_year:04d}-{self.start_month:02d}-{self.start_day:02d}"


PORTFOLIO_CONFIG = {
    "universe": "BIST30",
    "max_positions": 30,
    "allocation_pct": 25.0,
}

# Telegram Bot Ayarları
TELEGRAM_CONFIG = {
    "enabled": True,
    "token": "8382928514:AAHDsLNZ4hu1k0O0mxEo51ij7jez_3DmI94",
    "chat_id": "966017140",
}
