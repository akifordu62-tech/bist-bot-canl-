"""
Bağımsız, Hafif TradingView WebSocket Veri Çekici (Sıfır borsapy / Sıfır tradingview-screener)
- Yalnızca `websocket-client` ve `pandas` kullanır (~50 KB bağımlılık).
- BIST 100 (XU100) ve tüm BIST hisseleri için TradingView'dan resmi Borsa İstanbul günlük OHLCV
  verisini ~2 saniyede çeker (Yahoo Finance'in 12 saatlik kapanış gecikmesine takılmaz).
- `eod_only=True` modunda hafta içi 18:10 TSİ seans kapanışı tamamlanmadan oluşan canlı/eksik
  gün içi mumu otomatik eler; sadece kesinleşmiş resmi kapanış barlarını döndürür.
"""
import datetime
import json
import random
import re
import string
import threading
from typing import Optional
import pandas as pd

_IST_TZ = datetime.timezone(datetime.timedelta(hours=3))
_WS_URL = "wss://data.tradingview.com/socket.io/websocket?type=chart"
_ORIGIN = "https://www.tradingview.com"

_TIMEFRAMES = {
    "1m": "1",
    "5m": "5",
    "15m": "15",
    "30m": "30",
    "1h": "60",
    "4h": "240",
    "1d": "1D",
    "1wk": "1W",
    "1w": "1W",
    "1mo": "1M",
}

_PERIOD_BARS = {
    "1d": 5,
    "5d": 10,
    "1mo": 30,
    "3mo": 75,
    "6mo": 140,
    "1y": 265,
    "2y": 530,
    "3y": 790,
    "5y": 1320,
    "10y": 2650,
    "ytd": 265,
    "max": 2600,
}


def ist_now() -> datetime.datetime:
    return datetime.datetime.now(_IST_TZ)


def _calc_bars(period: str, start: Optional[str]) -> int:
    if start:
        try:
            start_dt = pd.Timestamp(start).date()
            days = max(30, (ist_now().date() - start_dt).days)
            # İş günü sayısı (~days * 0.72) + güvenli tampon
            return min(5000, max(100, int(days * 0.78) + 60))
        except Exception:
            return 2000
    return int(_PERIOD_BARS.get(str(period or "max").lower(), 2000))


def _make_tv_msg(func: str, params: list) -> str:
    payload = json.dumps({"m": func, "p": params}, separators=(",", ":"))
    return f"~m~{len(payload)}~m~{payload}"


def fetch_tv_history(
    symbol: str,
    start: Optional[str] = None,
    period: str = "max",
    interval: str = "1d",
    exchange: str = "BIST",
    timeout: float = 12.0,
    eod_only: bool = False,
) -> pd.DataFrame:
    """
    TradingView WebSocket üzerinden doğrudan OHLCV geçmiş verisini çeker.
    """
    import websocket

    clean = str(symbol or "").strip().upper().replace(".IS", "").replace(".E", "")
    if not clean:
        return pd.DataFrame()

    tv_symbol = f"{exchange}:{clean}"
    tf = _TIMEFRAMES.get(interval, "1D")
    bars = _calc_bars(period, start)
    rand_id = "".join(random.choices(string.ascii_lowercase + string.digits, k=12))
    chart_session = f"cs_{rand_id}"

    periods = {}
    done_evt = threading.Event()
    err_box = [None]

    def on_message(ws, message):
        if not message:
            return
        # Heartbeat paketlerini yanıtla
        for hb in re.findall(r"~m~\d+~m~(~h~\d+)", message):
            try:
                ws.send(f"~m~{len(hb)}~m~{hb}")
            except Exception:
                pass

        for chunk in re.split(r"~m~\d+~m~", message):
            if not chunk or not chunk.startswith("{"):
                continue
            try:
                pkt = json.loads(chunk)
            except Exception:
                continue
            method = pkt.get("m")
            params = pkt.get("p", [])
            if method == "timescale_update" and len(params) >= 2 and isinstance(params[1], dict):
                series = params[1].get("$prices", {}).get("s", [])
                for candle in series:
                    v = candle.get("v", [])
                    if len(v) >= 5:
                        ts = int(v[0])
                        periods[ts] = (
                            ts,
                            float(v[1]),
                            float(v[2]),
                            float(v[3]),
                            float(v[4]),
                            float(v[5]) if len(v) >= 6 and v[5] is not None else 0.0,
                        )
                if periods:
                    done_evt.set()
            elif method == "series_completed":
                done_evt.set()
            elif method in ("critical_error", "symbol_error"):
                err_box[0] = str(params)
                done_evt.set()

    def on_open(ws):
        try:
            ws.send(_make_tv_msg("set_auth_token", ["unauthorized_user_token"]))
            ws.send(_make_tv_msg("chart_create_session", [chart_session, ""]))
            sym_cfg = json.dumps(
                {"symbol": tv_symbol, "adjustment": "splits", "session": "regular"},
                separators=(",", ":"),
            )
            ws.send(_make_tv_msg("resolve_symbol", [chart_session, "ser_1", f"={sym_cfg}"]))
            ws.send(_make_tv_msg("create_series", [chart_session, "$prices", "s1", "ser_1", tf, bars, ""]))
        except Exception as exc:
            err_box[0] = str(exc)
            done_evt.set()

    def on_error(ws, error):
        err_box[0] = str(error)
        done_evt.set()

    ws = websocket.WebSocketApp(
        _WS_URL,
        on_open=on_open,
        on_message=on_message,
        on_error=on_error,
        header={"Origin": _ORIGIN, "User-Agent": "Mozilla/5.0"},
    )
    ws_thread = threading.Thread(target=ws.run_forever, daemon=True)
    ws_thread.start()
    done_evt.wait(timeout=timeout)
    try:
        ws.close()
    except Exception:
        pass
    ws_thread.join(timeout=1.0)

    if not periods:
        return pd.DataFrame()

    df = pd.DataFrame(
        list(periods.values()),
        columns=["_ts", "Open", "High", "Low", "Close", "Volume"],
    )
    dt_idx = pd.to_datetime(df["_ts"], unit="s", utc=True)
    try:
        dt_idx = dt_idx.dt.tz_convert("Europe/Istanbul").dt.tz_localize(None)
    except Exception:
        dt_idx = dt_idx.dt.tz_convert(_IST_TZ).dt.tz_localize(None)

    if interval == "1d":
        dt_idx = dt_idx.dt.normalize()

    df.index = dt_idx
    df.index.name = "Date"
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"])
    df = df[~df.index.duplicated(keep="last")].sort_index()

    if start:
        try:
            start_ts = pd.Timestamp(start).normalize()
            df = df[df.index >= start_ts]
        except Exception:
            pass

    # Kesinleşmemiş gün içi barı (hafta içi 18:10 TSİ öncesi bugünkü bar) EOD taramada ele
    if eod_only and interval == "1d" and not df.empty:
        now_ist = ist_now()
        if now_ist.weekday() < 5 and (now_ist.hour, now_ist.minute) < (18, 10):
            today_ts = pd.Timestamp(now_ist.date())
            df = df[df.index < today_ts]

    df.attrs["data_source"] = "TradingView"
    return df
