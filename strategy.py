"""
Net Hacim Akışı & Süper Lider + Akıllı Çift Kalkan (XU100 & Hisse EMA50) Strateji Motoru (V9.0)
- Temel Motor (V8.0): Her hissenin kendi tahta karakterine göre V-Tipi / W-Tipi soğuma ve Özel Çıkış RSI hedefini uygular.
- Süper Lider Filtresi: Close > EMA200, RS60 >= %15 (60g hisse getirisi - XU100), 52H Zirve >= -%15 ve XU100 > EMA50 onayı.
- Akıllı Çift Kalkan: Hem XU100 < EMA50 hem de Hisse < EMA50 olduğunda pozisyonu koruma amaçlı kapatır (Nakit / PPF).
"""
import datetime
import time
from typing import Dict, Any, Optional
import numpy as np
import pandas as pd
from config import (
    StrategyConfig,
    load_optimal_params,
    save_optimal_params,
    get_stock_params,
    format_stock_entry_rule,
)

_XU100_CACHE: Dict[str, Any] = {"df": None, "fetched_at": 0.0, "source": ""}
_IST_TZ = datetime.timezone(datetime.timedelta(hours=3))


def expected_latest_bist_date() -> datetime.date:
    """
    İstanbul saatine (UTC+3) göre Borsa İstanbul'un kapanışı kesinleşmiş en son işlem gününü döndürür.
    Hafta içi 18:10 TSİ sonrasında bugünün, öncesinde bir önceki iş gününün tarihi beklenir.
    """
    now_ist = datetime.datetime.now(_IST_TZ)
    d = now_ist.date()
    if d.weekday() == 5:  # Cumartesi -> Cuma
        return d - datetime.timedelta(days=1)
    if d.weekday() == 6:  # Pazar -> Cuma
        return d - datetime.timedelta(days=2)
    # Hafta içi seans kapanışı (18:10 TSİ) öncesi bir önceki iş günü
    if (now_ist.hour, now_ist.minute) < (18, 10):
        d -= datetime.timedelta(days=1)
        while d.weekday() >= 5:
            d -= datetime.timedelta(days=1)
    return d


def _normalize_ohlcv_df(df: pd.DataFrame) -> pd.DataFrame:
    """
    OHLCV DataFrame'ini tz-naive İstanbul gün bazlı (normalize) standart biçime çevirir.
    """
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        out.columns = out.columns.get_level_values(0)
    col_map = {c.lower(): c for c in out.columns}
    for req in ["Open", "High", "Low", "Close", "Volume"]:
        if req not in out.columns and req.lower() in col_map:
            out[req] = out[col_map[req.lower()]]
    if not all(c in out.columns for c in ["Open", "High", "Low", "Close"]):
        return pd.DataFrame()
    if "Volume" not in out.columns:
        out["Volume"] = 0.0
    out = out[["Open", "High", "Low", "Close", "Volume"]].copy()
    out["Volume"] = out["Volume"].fillna(0.0)
    out = out.dropna(subset=["Open", "High", "Low", "Close"])
    if out.empty:
        return pd.DataFrame()
    idx = pd.to_datetime(out.index)
    if idx.tz is not None:
        try:
            idx = idx.tz_convert("Europe/Istanbul").tz_localize(None)
        except Exception:
            idx = idx.tz_convert(_IST_TZ).tz_localize(None)
    out.index = idx.normalize()
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return out


def _enrich_xu100(df_xu: pd.DataFrame, source: str) -> pd.DataFrame:
    df_xu = df_xu.copy()
    df_xu["EMA50"] = df_xu["Close"].ewm(span=50, adjust=False).mean()
    df_xu["EMA200"] = df_xu["Close"].ewm(span=200, adjust=False).mean()
    df_xu["RET60"] = df_xu["Close"].pct_change(60)
    df_xu["RET120"] = df_xu["Close"].pct_change(120)
    df_xu.attrs["data_source"] = source
    return df_xu


def get_xu100_df(force_refresh: bool = False, start: str = "2019-10-01", eod_only: bool = False) -> pd.DataFrame:
    """
    BIST 100 (XU100) endeks verisini çeker ve 15 dakika bellek içi önbellekte tutar.
    - Birincil kaynak: Bağımsız TradingView WebSocket (tv_data.py — borsapy gerektirmez, 18:10 TSİ sonrası anında güncel).
    - Yedek kaynak: Yahoo Finance (yfinance). İki kaynak arasında en güncel kapanış barı olan seçilir.
    """
    now = time.time()
    if (
        not force_refresh
        and _XU100_CACHE["df"] is not None
        and (now - float(_XU100_CACHE["fetched_at"])) < 900.0
    ):
        return _XU100_CACHE["df"]

    exp_date = expected_latest_bist_date()
    df_tv = pd.DataFrame()
    df_yf = pd.DataFrame()

    # 1. Birincil Kaynak: Bağımsız TradingView WebSocket (tv_data.py)
    for _ in range(2):
        try:
            from tv_data import fetch_tv_history

            raw_tv = fetch_tv_history("XU100", start=start, interval="1d", exchange="BIST", eod_only=eod_only)
            cand = _normalize_ohlcv_df(raw_tv)
            if not cand.empty and len(cand) >= 60:
                df_tv = cand
                break
        except Exception:
            time.sleep(0.5)

    tv_fresh = (not df_tv.empty) and (df_tv.index[-1].date() >= exp_date)

    # 2. Yedek Kaynak: yfinance (yalnızca TradingView başarısızsa veya bar tarihi geride kaldıysa)
    if not tv_fresh:
        try:
            import yfinance as yf

            raw_yf = yf.download("XU100.IS", start=start, interval="1d", progress=False, auto_adjust=True)
            cand_yf = _normalize_ohlcv_df(raw_yf)
            if eod_only and not cand_yf.empty:
                now_ist = datetime.datetime.now(_IST_TZ)
                if now_ist.weekday() < 5 and (now_ist.hour, now_ist.minute) < (18, 10):
                    cand_yf = cand_yf[cand_yf.index < pd.Timestamp(now_ist.date())]
            if not cand_yf.empty and len(cand_yf) >= 60:
                df_yf = cand_yf
        except Exception:
            pass

    chosen = pd.DataFrame()
    source = ""
    if not df_tv.empty and not df_yf.empty:
        if df_tv.index[-1] >= df_yf.index[-1]:
            chosen, source = df_tv, "TradingView"
        else:
            chosen, source = df_yf, "Yahoo Finance"
    elif not df_tv.empty:
        chosen, source = df_tv, "TradingView"
    elif not df_yf.empty:
        chosen, source = df_yf, "Yahoo Finance"

    if not chosen.empty:
        enriched = _enrich_xu100(chosen, source)
        _XU100_CACHE["df"] = enriched
        _XU100_CACHE["fetched_at"] = now
        _XU100_CACHE["source"] = source
        return enriched

    return _XU100_CACHE["df"] if _XU100_CACHE["df"] is not None else pd.DataFrame()


def calculate_net_volume(df: pd.DataFrame) -> pd.Series:
    """
    Fiyat artış günlerinde pozitif hacim, düşüş günlerinde negatif hacim üretir.
    """
    close_diff = df["Close"].diff()
    net_vol = np.where(
        close_diff > 0,
        df["Volume"],
        np.where(close_diff < 0, -df["Volume"], 0.0),
    )
    return pd.Series(net_vol, index=df.index, name="Net_Volume")


def calculate_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    """
    Wilder's RSI (RMA smoothing ile TradingView ta.rsi 1:1 uyumlu).
    """
    delta = series.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)

    avg_gain = gain.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()

    rs = avg_gain / avg_loss
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return pd.Series(rsi, index=series.index, name="RSI")


def _compute_best_exit_rsi(
    close_arr: np.ndarray,
    rsi_arr: np.ndarray,
    base_trig_arr: np.ndarray,
    in_range_arr: np.ndarray,
) -> int:
    """
    2020'den son kapanışa kadar gerçekleşen tüm kapanmış işlemleri tarayarak
    68-78 aralığındaki en kârlı Çıkış RSI seviyesini bulur.
    """
    best_lvl = 72
    best_cap = -1.0
    fee = 0.001
    n = len(close_arr)

    for lvl in range(68, 79):
        cap = 1.0
        in_pos = False
        ep = 0.0
        t_cnt = 0
        for i in range(1, n):
            if not in_range_arr[i]:
                continue
            if not in_pos:
                if base_trig_arr[i] and rsi_arr[i] < 65.0:
                    in_pos = True
                    ep = close_arr[i] * (1.0 + fee)
            else:
                if rsi_arr[i] < lvl and rsi_arr[i - 1] >= lvl:
                    xp = close_arr[i] * (1.0 - fee)
                    cap *= xp / ep
                    in_pos = False
                    t_cnt += 1
        if t_cnt >= 1 and cap > best_cap:
            best_cap = cap
            best_lvl = lvl
    return int(best_lvl)


def calibrate_stock_parameters(
    df: pd.DataFrame,
    fixed_exit_rsi: Optional[int] = None,
    start_date_str: str = "2020-01-01",
) -> Dict[str, Any]:
    """
    Hibrit Özel Mod (V8.0) Kalibrasyon Motoru:
    2020'den bugüne (yeni kapanan işlemler dahil) tüm geçmişi milisaniyeler içinde tarayarak
    hissenin V-Tipi (Eşzamanlı) mi yoksa W-Tipi (Soğuma Sonrası Sıfırdan Kriter) mi döndüğünü,
    en kârlı soğuma/alım/bekleme ve çıkış RSI seviyelerini ödül-ceza formülüyle belirler.
    """
    clean_df = df.copy()
    for col in ["Open", "High", "Low", "Close", "Volume"]:
        if col not in clean_df.columns and col.lower() in clean_df.columns:
            clean_df[col] = clean_df[col.lower()]
    clean_df = clean_df[["Open", "High", "Low", "Close", "Volume"]].dropna()

    if len(clean_df) < 50:
        return {
            "exit_rsi": int(fixed_exit_rsi or 72),
            "reset_rsi": 48.0,
            "strict_after_reset": False,
            "max_buy_rsi": 60.0,
            "cooldown_bars": 8,
            "no_higher_bars": 0,
            "calibrated_at": datetime.date.today().isoformat(),
        }

    net_vol = calculate_net_volume(clean_df)
    nv_avg = net_vol.rolling(5).mean()
    rsi_ser = calculate_rsi(clean_df["Close"], 14)

    is_neg = (net_vol < 0).astype(int)
    neg2_arr = (is_neg.rolling(2).sum().shift(1) == 2).fillna(False).to_numpy(dtype=bool)
    neg3_arr = (is_neg.rolling(3).sum().shift(2) == 3).fillna(False).to_numpy(dtype=bool)
    cross_arr = ((net_vol > nv_avg) & (net_vol.shift(1) <= nv_avg.shift(1))).fillna(False).to_numpy(dtype=bool)
    strong_arr = (
        (clean_df["Close"] > clean_df["Open"])
        & (clean_df["Close"] > (clean_df["High"] + clean_df["Low"]) / 2.0)
    ).fillna(False).to_numpy(dtype=bool)
    base_trig = (neg2_arr | neg3_arr) & cross_arr & strong_arr

    start_ts = pd.Timestamp(start_date_str)
    if clean_df.index.tz is not None:
        start_ts = start_ts.tz_localize(clean_df.index.tz)
    in_range = np.asarray(clean_df.index >= start_ts, dtype=bool)
    in_range_loop = in_range.copy()
    in_range_loop[0] = False

    close_arr = clean_df["Close"].to_numpy(dtype=float)
    rsi_arr = rsi_ser.to_numpy(dtype=float)
    n = len(clean_df)
    fee = 0.001

    # 1. Aşama: Kapanan tüm işlemlerle en kârlı Çıkış RSI hedefini güncelle (68..78)
    if fixed_exit_rsi is not None:
        exit_lvl = int(fixed_exit_rsi)
    else:
        exit_lvl = _compute_best_exit_rsi(close_arr, rsi_arr, base_trig, in_range_loop)

    # 2. Aşama: Hibrit (V-Tipi Eşzamanlı vs W-Tipi Sonra Kriter) Giriş & Soğuma Yarışması
    trig_indices = np.where(base_trig & in_range_loop)[0]
    first_valid_idx = int(np.argmax(in_range_loop)) if np.any(in_range_loop) else 1

    raw_exit = np.zeros(n, dtype=bool)
    raw_exit[1:] = in_range_loop[1:] & (rsi_arr[1:] < exit_lvl) & (rsi_arr[:-1] >= exit_lvl)
    exit_indices = np.where(raw_exit)[0]

    reset_opts = [None, 58.0, 55.0, 52.0, 50.0, 48.0, 45.0, 42.0]
    buy_opts = [65.0, 60.0, 58.0, 55.0, 52.0]
    cd_opts = [(0, 0), (8, 0), (10, 0), (10, 35)]

    le_cache = {
        rst: np.where(rsi_arr <= rst)[0]
        for rst in reset_opts
        if rst is not None
    }

    def _search_with_min_trades(min_req: int) -> Optional[Dict[str, Any]]:
        best_score = -1e18
        chosen = None

        for strict_w in (False, True):
            for reset_lvl in reset_opts:
                if strict_w and reset_lvl is None:
                    continue
                le_indices = le_cache.get(reset_lvl) if reset_lvl is not None else None

                for max_buy in buy_opts:
                    valid_trigs = trig_indices[rsi_arr[trig_indices] < max_buy]
                    if len(valid_trigs) == 0:
                        continue

                    for cd, nh in cd_opts:
                        trades_ret = []
                        trades_hold = []
                        trade_spans = []
                        last_exit_idx = -9999
                        last_exit_price = 0.0
                        cap = 1.0
                        open_entry_idx = -1
                        open_entry_price = 0.0

                        t_ptr = 0
                        n_trigs = len(valid_trigs)
                        while t_ptr < n_trigs:
                            b_idx = int(valid_trigs[t_ptr])
                            if b_idx <= last_exit_idx:
                                t_ptr += 1
                                continue

                            if cd > 0 and last_exit_idx > 0 and (b_idx - last_exit_idx) <= cd:
                                t_ptr += 1
                                continue

                            if nh > 0 and last_exit_idx > 0 and (b_idx - last_exit_idx) <= nh:
                                if close_arr[b_idx] > last_exit_price:
                                    t_ptr += 1
                                    continue

                            if reset_lvl is not None and last_exit_idx > 0:
                                if not strict_w:
                                    # V-Tipi: last_exit_idx..b_idx arasında RSI <= reset_lvl görüldü mü?
                                    pos_le = int(np.searchsorted(le_indices, last_exit_idx))
                                    if pos_le >= len(le_indices) or int(le_indices[pos_le]) > b_idx:
                                        t_ptr += 1
                                        continue
                                else:
                                    # W-Tipi: Önce SAT sonrası RSI <= reset_lvl görülür (cool_idx),
                                    # ardından 2-3 negatif hacim mumu cool_idx gününden SONRA sıfırdan oluşmalıdır!
                                    pos_le = int(np.searchsorted(le_indices, last_exit_idx + 1))
                                    if pos_le >= len(le_indices):
                                        t_ptr += 1
                                        continue
                                    cool_idx = int(le_indices[pos_le])
                                    s_neg2 = bool(neg2_arr[b_idx]) and ((b_idx - 2) > cool_idx)
                                    s_neg3 = bool(neg3_arr[b_idx]) and ((b_idx - 4) > cool_idx)
                                    if not (s_neg2 or s_neg3):
                                        t_ptr += 1
                                        continue

                            ep = close_arr[b_idx] * (1.0 + fee)
                            ex_pos = int(np.searchsorted(exit_indices, b_idx + 1))
                            if ex_pos < len(exit_indices):
                                e_idx = int(exit_indices[ex_pos])
                                xp = close_arr[e_idx] * (1.0 - fee)
                                ret = (xp - ep) / ep * 100.0
                                cap *= 1.0 + ret / 100.0
                                trades_ret.append(ret)
                                trades_hold.append(e_idx - b_idx)
                                trade_spans.append((b_idx, e_idx, ep, cap))
                                last_exit_idx = e_idx
                                last_exit_price = close_arr[e_idx]
                                t_ptr += 1
                            else:
                                open_entry_idx = b_idx
                                open_entry_price = ep
                                break

                        if len(trades_ret) < min_req:
                            continue

                        realized_ret = (cap - 1.0) * 100.0
                        if open_entry_idx >= 0:
                            final_eq = cap * (close_arr[-1] / (open_entry_price / (1.0 + fee)))
                            cur_open_ret = (close_arr[-1] - open_entry_price) / open_entry_price * 100.0
                            open_hold = (n - 1) - open_entry_idx
                        else:
                            final_eq = cap
                            cur_open_ret = 0.0
                            open_hold = 0
                        mtm_ret = (final_eq - 1.0) * 100.0

                        eq_len = max(1, n - first_valid_idx)
                        eq_arr = np.full(eq_len, 1.0, dtype=float)
                        cur_c = 1.0
                        last_end = 0
                        for b_i, e_i, ep_val, cap_after in trade_spans:
                            s_rel = b_i - first_valid_idx
                            e_rel = e_i - first_valid_idx
                            if s_rel > last_end:
                                eq_arr[last_end:s_rel] = cur_c
                            raw_ep = ep_val / (1.0 + fee)
                            eq_arr[s_rel : e_rel + 1] = cur_c * (close_arr[b_i : e_i + 1] / raw_ep)
                            eq_arr[e_rel] = cap_after
                            cur_c = cap_after
                            last_end = e_rel + 1
                        if open_entry_idx >= 0:
                            s_rel = open_entry_idx - first_valid_idx
                            if s_rel > last_end:
                                eq_arr[last_end:s_rel] = cur_c
                            raw_ep = open_entry_price / (1.0 + fee)
                            eq_arr[s_rel:] = cur_c * (close_arr[open_entry_idx:] / raw_ep)
                        elif last_end < eq_len:
                            eq_arr[last_end:] = cur_c

                        cummax = np.maximum.accumulate(eq_arr)
                        mdd = float(((eq_arr - cummax) / cummax).min() * 100.0) if eq_len else 0.0

                        losses = sum(1 for r in trades_ret if r <= 0)
                        stuck = sum(1 for r, h in zip(trades_ret, trades_hold) if h > 65 and r < 5.0)
                        open_bad = 1 if (open_entry_idx >= 0 and open_hold > 50 and cur_open_ret < -10.0) else 0

                        penalty = (losses * 45.0) + (stuck * 60.0) + (open_bad * 120.0) + (abs(mdd) * 3.0)
                        score = (0.60 * mtm_ret + 0.40 * realized_ret) - penalty

                        if score > best_score:
                            best_score = score
                            chosen = {
                                "exit_rsi": int(exit_lvl),
                                "reset_rsi": float(reset_lvl) if reset_lvl is not None else None,
                                "strict_after_reset": bool(strict_w) if reset_lvl is not None else False,
                                "max_buy_rsi": float(max_buy),
                                "cooldown_bars": int(cd),
                                "no_higher_bars": int(nh),
                                "calibrated_at": datetime.date.today().isoformat(),
                            }
        return chosen

    primary_min = 4 if (n - first_valid_idx) > 400 else 2
    best_params = _search_with_min_trades(primary_min)
    if best_params is None:
        best_params = _search_with_min_trades(1)
    if best_params is None:
        best_params = {
            "exit_rsi": int(exit_lvl),
            "reset_rsi": None,
            "strict_after_reset": False,
            "max_buy_rsi": 65.0,
            "cooldown_bars": 0,
            "no_higher_bars": 0,
            "calibrated_at": datetime.date.today().isoformat(),
        }
    return best_params


def recalibrate_and_save_stock(symbol: str, df: pd.DataFrame) -> Dict[str, Any]:
    """
    Bir işlem kapandığında (SAT) veya aylık periyodik bakımda çağrılır:
    Hissenin tüm geçmişini + yeni kapanan işlemini değerlendirip V/W tipini,
    Giriş/Soğuma ve Çıkış RSI seviyelerini yeniden hesaplar ve optimal_params.json dosyasına yazar.
    """
    clean = symbol.replace(".IS", "").strip().upper()
    new_params = calibrate_stock_parameters(df, fixed_exit_rsi=None)
    all_params = load_optimal_params()
    all_params[clean] = new_params
    save_optimal_params(all_params)
    return {
        **new_params,
        "rule_summary": format_stock_entry_rule(new_params),
    }


def run_strategy(
    df: pd.DataFrame,
    config: StrategyConfig = None,
    symbol: str = None,
    xu_df: pd.DataFrame = None,
) -> pd.DataFrame:
    """
    V9.0 Süper Lider + Akıllı Çift Kalkan (XU100 & Hisse EMA50) stratejisini çalıştırır:
    - Temel Motor (V8.0): Hisseye özel V-Tipi / W-Tipi soğuma + Net Hacim dönüşü + Özel Çıkış RSI.
    - Süper Lider Filtresi: Close > EMA200, RS60 >= %15, 52H Zirve >= -%15 ve XU100 > EMA50.
    - Akıllı Çift Kalkan: Hem XU100 < EMA50 hem de Hisse < EMA50 olduğunda pozisyonu koruma amaçlı kapatır.
    """
    if config is None:
        config = StrategyConfig()

    df = df.copy()

    for col in ["Open", "High", "Low", "Close", "Volume"]:
        if col not in df.columns and col.lower() in df.columns:
            df[col] = df[col.lower()]

    # 1. Göstergeler (Temel + Süper Lider + Akıllı Çift Kalkan)
    df["Net_Volume"] = calculate_net_volume(df)
    df["NV_Avg"] = df["Net_Volume"].rolling(window=config.nv_avg_length).mean()
    df["RSI"] = calculate_rsi(df["Close"], period=config.rsi_length)
    df["EMA50"] = df["Close"].ewm(span=50, adjust=False).mean()
    df["EMA200"] = df["Close"].ewm(span=200, adjust=False).mean()
    df["High_250"] = df["High"].rolling(window=250, min_periods=20).max()
    df["Dist_52H_Pct"] = ((df["Close"] / df["High_250"]) - 1.0) * 100.0
    df["Ret_60"] = df["Close"].pct_change(60)
    df["Ret_120"] = df["Close"].pct_change(120)

    # BIST 100 (XU100) Endeks Hizalaması
    use_sl = bool(getattr(config, "use_super_leader", True))
    use_xu = bool(getattr(config, "use_xu100_regime_filter", True))
    use_dual_shield = bool(getattr(config, "use_dual_ema50_shield", True))
    min_rs60 = float(getattr(config, "min_rs60_pct", 15.0))
    max_dist_52h = float(getattr(config, "max_dist_52h_pct", -15.0))

    if xu_df is None and (use_sl or use_xu or use_dual_shield):
        xu_df = get_xu100_df()

    if xu_df is not None and not xu_df.empty:
        xu_local = xu_df.copy()
        if "EMA50" not in xu_local.columns:
            xu_local["EMA50"] = xu_local["Close"].ewm(span=50, adjust=False).mean()
        if "RET60" not in xu_local.columns:
            xu_local["RET60"] = xu_local["Close"].pct_change(60)
        if "RET120" not in xu_local.columns:
            xu_local["RET120"] = xu_local["Close"].pct_change(120)

        # Zaman dilimi (tz) uyumluluğu
        xu_idx = xu_local.index
        if df.index.tz is not None and xu_idx.tz is None:
            xu_local.index = xu_idx.tz_localize(df.index.tz)
        elif df.index.tz is None and xu_idx.tz is not None:
            xu_local.index = xu_idx.tz_localize(None)

        xu_close_s = xu_local["Close"].reindex(df.index).ffill()
        xu_ema50_s = xu_local["EMA50"].reindex(df.index).ffill()
        xu_r60_s = xu_local["RET60"].reindex(df.index).ffill()
        xu_r120_s = xu_local["RET120"].reindex(df.index).ffill()

        df["XU100_Close"] = xu_close_s
        df["XU100_EMA50"] = xu_ema50_s
        df["XU100_Above_EMA50"] = (xu_close_s > xu_ema50_s).fillna(True)
        df["RS60_Pct"] = ((df["Ret_60"] - xu_r60_s) * 100.0).fillna(-999.0)
        df["RS120_Pct"] = ((df["Ret_120"] - xu_r120_s) * 100.0).fillna(-999.0)
        df["RS_Score"] = 0.5 * df["RS60_Pct"] + 0.5 * df["RS120_Pct"]
    else:
        df["XU100_Close"] = np.nan
        df["XU100_EMA50"] = np.nan
        df["XU100_Above_EMA50"] = True
        df["RS60_Pct"] = (df["Ret_60"] * 100.0).fillna(-999.0)
        df["RS120_Pct"] = (df["Ret_120"] * 100.0).fillna(-999.0)
        df["RS_Score"] = 0.5 * df["RS60_Pct"] + 0.5 * df["RS120_Pct"]

    df["Above_EMA50"] = (df["Close"] > df["EMA50"]).fillna(False)
    df["Above_EMA200"] = (df["Close"] > df["EMA200"]).fillna(False)
    df["Super_Leader_OK"] = (
        df["Above_EMA200"]
        & (df["RS60_Pct"] >= min_rs60)
        & (df["Dist_52H_Pct"] >= max_dist_52h)
    ).fillna(False)
    df["Dual_EMA50_Stop"] = ((~df["XU100_Above_EMA50"]) & (~df["Above_EMA50"])).fillna(False)

    # 2. Tarih Filtresi
    if config.use_date_filter:
        start_ts = pd.Timestamp(config.start_date_str)
        if df.index.tz is not None:
            start_ts = start_ts.tz_localize(df.index.tz)
        in_date_range = pd.Series(df.index >= start_ts, index=df.index)
    else:
        in_date_range = pd.Series(True, index=df.index)
    df["In_Date_Range"] = in_date_range

    # 3. Baz Hacim Akışı Dönüş Koşulları
    is_neg = (df["Net_Volume"] < 0).astype(int)
    neg3_prev = is_neg.rolling(window=3).sum().shift(2) == 3
    w_dir = 2 if config.use_fast_2bar_neg_flow else 3
    neg_direct = is_neg.rolling(window=w_dir).sum().shift(1) == w_dir

    crossover = (df["Net_Volume"] > df["NV_Avg"]) & (
        df["Net_Volume"].shift(1) <= df["NV_Avg"].shift(1)
    )
    strong_close = (df["Close"] > df["Open"]) & (
        df["Close"] > (df["High"] + df["Low"]) / 2.0
    )
    base_trigger = (neg_direct | neg3_prev) & crossover & strong_close

    # 4. Hisseye Özel Hibrit Parametreleri Çözümle (Çıkış RSI + V/W Giriş-Soğuma Kuralları)
    if symbol:
        clean_sym = symbol.replace(".IS", "").strip().upper()
        all_p = load_optimal_params()
        if clean_sym in all_p:
            stock_params = get_stock_params(clean_sym)
        else:
            stock_params = calibrate_stock_parameters(df)
    else:
        stock_params = get_stock_params(None, default_exit=config.rsi_overbought)

    if config.use_per_stock_optimal_rsi:
        exit_rsi_level = int(stock_params["exit_rsi"])
    else:
        exit_rsi_level = int(config.rsi_overbought)

    if config.use_per_stock_entry_cooldown:
        reset_rsi = stock_params.get("reset_rsi")
        strict_after_reset = bool(stock_params.get("strict_after_reset", False)) if reset_rsi is not None else False
        max_buy_rsi = float(stock_params.get("max_buy_rsi", config.rsi_max_buy))
        cooldown_bars = int(stock_params.get("cooldown_bars", 0))
        no_higher_bars = int(stock_params.get("no_higher_bars", 0))
    else:
        reset_rsi = None
        strict_after_reset = False
        max_buy_rsi = float(config.rsi_max_buy)
        cooldown_bars = 0
        no_higher_bars = 0

    df["Optimal_RSI_Exit"] = exit_rsi_level
    df["Optimal_Reset_RSI"] = float(reset_rsi) if reset_rsi is not None else np.nan
    df["Optimal_Strict_Reset"] = bool(strict_after_reset)
    df["Optimal_Max_Buy_RSI"] = max_buy_rsi
    df["Optimal_Cooldown_Bars"] = cooldown_bars
    df["Optimal_No_Higher_Bars"] = no_higher_bars

    date_ok_arr = np.asarray(in_date_range, dtype=bool)
    neg_dir_arr = neg_direct.fillna(False).to_numpy(dtype=bool)
    neg3_prev_arr = neg3_prev.fillna(False).to_numpy(dtype=bool)
    base_trig_arr = base_trigger.fillna(False).to_numpy(dtype=bool)
    close_arr = df["Close"].to_numpy(dtype=float)
    rsi_arr = df["RSI"].to_numpy(dtype=float)
    sl_ok_arr = df["Super_Leader_OK"].to_numpy(dtype=bool)
    xu_ok_arr = df["XU100_Above_EMA50"].to_numpy(dtype=bool)
    dual_stop_arr = df["Dual_EMA50_Stop"].to_numpy(dtype=bool)

    rsi_exit = (df["RSI"] < exit_rsi_level) & (df["RSI"].shift(1) >= exit_rsi_level)
    rsi_exit_arr = rsi_exit.fillna(False).to_numpy(dtype=bool)
    df["Raw_Exit_Condition"] = rsi_exit & in_date_range

    # 5. Tekil Hisse V9.0 Süper Lider + Çift Kalkan Durum Makinesi
    n = len(df)
    positions = np.zeros(n, dtype=int)
    long_entries = np.zeros(n, dtype=bool)
    exit_signals = np.zeros(n, dtype=bool)
    exit_reasons = np.full(n, "", dtype=object)
    v8_long_cond = np.zeros(n, dtype=bool)
    super_long_cond = np.zeros(n, dtype=bool)

    current_position = 0
    peak_exit_idx = -9999
    peak_exit_price = 0.0
    peak_reset_ok = True
    peak_cool_idx = 0

    for i in range(n):
        if i == 0 or not bool(date_ok_arr[i]):
            positions[i] = current_position
            continue

        # Soğuma durumu güncellemeleri (Sadece tepe RSI SAT sonrası soğuma takibi)
        if reset_rsi is not None:
            if not strict_after_reset:
                if rsi_arr[i] <= reset_rsi or rsi_arr[i - 1] <= reset_rsi:
                    peak_reset_ok = True
            else:
                if peak_cool_idx < 0 and rsi_arr[i] <= reset_rsi:
                    peak_cool_idx = i

        # A) Baz V8.0 Aday Sinyali (Tepe Korumalı V/W Soğuma)
        if bool(rsi_exit_arr[i]):
            peak_exit_idx = i
            peak_exit_price = float(close_arr[i])
            if reset_rsi is not None:
                peak_reset_ok = False
                peak_cool_idx = -1
        else:
            p_cond = bool(base_trig_arr[i]) and (rsi_arr[i] < max_buy_rsi)
            if p_cond and cooldown_bars > 0 and (i - peak_exit_idx) <= cooldown_bars:
                p_cond = False
            if (
                p_cond
                and no_higher_bars > 0
                and (i - peak_exit_idx) <= no_higher_bars
                and peak_exit_price > 0
                and close_arr[i] > peak_exit_price
            ):
                p_cond = False
            if p_cond and (reset_rsi is not None):
                if not strict_after_reset:
                    if not peak_reset_ok:
                        p_cond = False
                else:
                    if peak_cool_idx < 0:
                        p_cond = False
                    elif peak_exit_idx > 0:
                        p_neg_d = bool(neg_dir_arr[i]) and ((i - w_dir) > peak_cool_idx)
                        p_neg_3 = bool(neg3_prev_arr[i]) and ((i - 4) > peak_cool_idx)
                        if not (p_neg_d or p_neg_3):
                            p_cond = False
            v8_long_cond[i] = p_cond

            sl_pass = p_cond
            if sl_pass and use_sl and (not bool(sl_ok_arr[i])):
                sl_pass = False
            if sl_pass and use_xu and (not bool(xu_ok_arr[i])):
                sl_pass = False
            super_long_cond[i] = sl_pass

        # B) Gerçek AL / SAT / Çift EMA50 Stop Durum Makinesi
        if current_position == 0:
            if super_long_cond[i]:
                current_position = 1
                long_entries[i] = True
        else:
            if bool(rsi_exit_arr[i]):
                current_position = 0
                exit_signals[i] = True
                exit_reasons[i] = "Hedef RSI"
            elif use_dual_shield and bool(dual_stop_arr[i]):
                current_position = 0
                exit_signals[i] = True
                exit_reasons[i] = "Çift EMA50 Stop"

        positions[i] = current_position

    df["Raw_V8_Long_Condition"] = v8_long_cond
    df["Raw_Long_Condition"] = super_long_cond
    df["Position"] = positions
    df["Trade_Entry"] = long_entries
    df["Long_Signal"] = long_entries
    df["Exit_Signal"] = exit_signals
    df["Exit_Reason"] = exit_reasons
    df["RSI_Warning"] = False

    return df
