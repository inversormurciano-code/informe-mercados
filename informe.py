#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Informe diario de mercados · oro, Brent y bitcoin.

Se ejecuta cada mañana y manda por Telegram y por correo un resumen que se lee
en diez minutos en el móvil: contexto global, agenda del día, y por cada activo
el sesgo, los niveles cercanos, la volatilidad, el volumen y dos escenarios.

Nada aquí inventa probabilidades: las frecuencias que aparecen están contadas
sobre los últimos dos años y van siempre con su número de casos.
"""

from __future__ import annotations

import os
import sys
import smtplib
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import yfinance as yf

# ════════════════════════════════════════════════════════════════════════════
#  CONFIGURACIÓN
# ════════════════════════════════════════════════════════════════════════════

ZONA = ZoneInfo("Europe/Berlin")

# precio: de dónde salen los niveles. volumen: de dónde sale el volumen real,
# porque el spot de divisas no trae volumen y el futuro sí.
ACTIVOS = [
    {"nombre": "ORO",     "emoji": "🥇", "precio": "XAUUSD=X", "volumen": "GC=F",  "dec": 2},
    {"nombre": "BRENT",   "emoji": "🛢️", "precio": "BZ=F",     "volumen": "BZ=F",  "dec": 2},
    {"nombre": "BITCOIN", "emoji": "₿",  "precio": "BTC-USD",  "volumen": "BTC-USD", "dec": 0},
]

CONTEXTO = [
    {"nombre": "DXY",   "ticker": "DX-Y.NYB", "dec": 2},
    {"nombre": "US10Y", "ticker": "^TNX",     "dec": 2, "sufijo": "%"},
    {"nombre": "S&P",   "ticker": "ES=F",     "dec": 0},
    {"nombre": "VIX",   "ticker": "^VIX",     "dec": 2},
]

# Sesión asiática: lo que pasa mientras duermes, en hora local
ASIA_INICIO, ASIA_FIN = 0, 8

ATR_N = 14
EMAS = [8, 20, 50, 100, 200]
VOL_MEDIA = 20
NIVELES_MOSTRAR = 5          # por lado, arriba y abajo
HISTORICO = "2y"

CALENDARIO_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

# Divisas y palabras que importan a estos tres activos. Lo demás, fuera.
CAL_MONEDAS = {"USD", "EUR", "CNY", "ALL"}
CAL_CLAVES = [
    "crude", "oil", "petroleum", "opec", "inventor", "gasoline",
    "cpi", "inflation", "ppi", "payroll", "unemployment", "fomc", "fed",
    "interest rate", "gdp", "pce", "retail sales", "ism", "powell",
]

RSS = [
    "https://www.investing.com/rss/commodities.rss",
    "https://www.investing.com/rss/news_301.rss",   # economía
    "https://cointelegraph.com/rss",
]
NOTICIAS_MAX = 5


# ════════════════════════════════════════════════════════════════════════════
#  UTILIDADES
# ════════════════════════════════════════════════════════════════════════════

def fmt(x, dec=2, signo=False):
    """Número con separador de miles a la española."""
    if x is None or pd.isna(x):
        return "–"
    s = f"{x:,.{dec}f}".replace(",", "@").replace(".", ",").replace("@", ".")
    if signo and x > 0:
        s = "+" + s
    return s


def aviso(msg):
    print(f"[aviso] {msg}", file=sys.stderr)


def serie_diaria(ticker: str) -> pd.DataFrame:
    """Velas diarias. Columnas simples, nunca MultiIndex."""
    df = yf.Ticker(ticker).history(period=HISTORICO, interval="1d", auto_adjust=False)
    if df is None or df.empty:
        raise RuntimeError(f"sin datos diarios para {ticker}")
    return df.dropna(subset=["Close"])


def serie_horaria(ticker: str) -> pd.DataFrame | None:
    """Velas de una hora de los últimos días, para el rango asiático."""
    try:
        df = yf.Ticker(ticker).history(period="7d", interval="60m", auto_adjust=False)
        if df is None or df.empty:
            return None
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        return df.tz_convert(ZONA)
    except Exception as e:
        aviso(f"sin intradía para {ticker}: {e}")
        return None


def atr(df: pd.DataFrame, n: int = ATR_N) -> pd.Series:
    alto, bajo, cierre = df["High"], df["Low"], df["Close"].shift(1)
    tr = pd.concat([alto - bajo, (alto - cierre).abs(), (bajo - cierre).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


# ════════════════════════════════════════════════════════════════════════════
#  SESGO
#  La misma fórmula que el indicador de TradingView, para que el informe y el
#  gráfico no se contradigan: orden de las medias, pendiente medida en ATR,
#  separación del abanico frente a su propia media, y posición del precio.
# ════════════════════════════════════════════════════════════════════════════

def sesgo(df: pd.DataFrame) -> tuple[float, str]:
    cierre = df["Close"]
    medias = [cierre.ewm(span=n, adjust=False).mean() for n in EMAS]
    a = atr(df).iloc[-1]
    if not a or pd.isna(a) or a <= 0:
        return 0.0, "sin datos"

    v = [m.iloc[-1] for m in medias]
    precio = cierre.iloc[-1]

    pares = sum(1 for i in range(4) if v[i] > v[i + 1])
    orden = (pares * 2 - 4) / 4

    pend = []
    for m in medias:
        if len(m) > 10:
            p = (m.iloc[-1] - m.iloc[-11]) / (a * 0.5)
            pend.append(max(-1.0, min(1.0, p)))
    pendiente = sum(pend) / len(pend) if pend else 0.0

    encima = sum(1 for x in v if precio > x)
    posicion = (encima * 2 - 5) / 5

    abanico = (max(v) - min(v)) / a
    serie_ab = ((pd.concat(medias, axis=1).max(axis=1) - pd.concat(medias, axis=1).min(axis=1)) / atr(df))
    media_ab = serie_ab.tail(100).mean()
    razon = abanico / media_ab if media_ab and media_ab > 0 else 1.0
    magnitud = max(-1.0, min(1.0, razon - 1))
    direccion = orden + pendiente
    separacion = magnitud * (1 if direccion > 0 else -1 if direccion < 0 else 0)

    punt = 100 * (orden + pendiente + separacion + posicion) / 4
    punt = max(-100.0, min(100.0, punt))

    if punt >= 55:
        etiqueta = "ALCISTA FUERTE"
    elif punt >= 20:
        etiqueta = "ALCISTA"
    elif punt > -20:
        etiqueta = "NEUTRAL"
    elif punt > -55:
        etiqueta = "BAJISTA"
    else:
        etiqueta = "BAJISTA FUERTE"
    return punt, etiqueta


# ════════════════════════════════════════════════════════════════════════════
#  FRECUENCIAS HISTÓRICAS
#  Contadas, no estimadas, y siempre con el número de casos. Una frecuencia sin
#  su n no vale nada.
# ════════════════════════════════════════════════════════════════════════════

def frecuencias(df: pd.DataFrame) -> list[str]:
    out = []
    d = df.tail(260).copy()
    if len(d) < 60:
        return out

    rango = d["High"] - d["Low"]
    d["pos_cierre"] = (d["Close"] - d["Low"]) / rango.replace(0, pd.NA)
    d["alcista"] = d["Close"] > d["Open"]

    # Tras cerrar en el tercio alto del rango, ¿cómo fue el día siguiente?
    cond = d["pos_cierre"].shift(1) >= 0.66
    casos = d[cond.fillna(False)]
    if len(casos) >= 20:
        pct = 100 * casos["alcista"].mean()
        out.append(f"tras cerrar en el tercio alto, el día siguiente fue alcista {pct:.0f}% (n={len(casos)})")

    # ¿Con qué frecuencia el día recorre más que su ATR?
    a = atr(d)
    supera = (rango > a).tail(250)
    if len(supera) >= 60:
        out.append(f"el rango diario supera el ATR el {100 * supera.mean():.0f}% de los días (n={len(supera)})")

    # Continuación tras dos días seguidos en la misma dirección
    dos = d["alcista"] & d["alcista"].shift(1)
    casos2 = d[dos.fillna(False)]
    if len(casos2) >= 20:
        sig = d["alcista"].shift(-1)[dos.fillna(False)].dropna()
        if len(sig) >= 20:
            out.append(f"tras dos días alcistas seguidos, el tercero lo fue {100 * sig.mean():.0f}% (n={len(sig)})")
    return out


# ════════════════════════════════════════════════════════════════════════════
#  NIVELES
# ════════════════════════════════════════════════════════════════════════════

@dataclass
class Nivel:
    precio: float
    nombre: str


def fusionar(lst: list[Nivel], atr_d: float, tol: float = 0.05) -> list[Nivel]:
    """Dos niveles al mismo precio ocupan sitio y no aportan: se juntan en uno
    con los dos nombres. La tolerancia va en ATR, así vale para cualquier activo."""
    if not atr_d or atr_d <= 0:
        return lst
    salida: list[Nivel] = []
    for n in sorted(lst, key=lambda x: x.precio):
        if salida and abs(n.precio - salida[-1].precio) <= tol * atr_d:
            if n.nombre not in salida[-1].nombre:
                salida[-1].nombre += " / " + n.nombre
        else:
            salida.append(Nivel(n.precio, n.nombre))
    return salida


def niveles(df: pd.DataFrame, intradia: pd.DataFrame | None) -> tuple[list[Nivel], dict]:
    ayer = df.iloc[-2]
    pdh, pdl, pdc = float(ayer["High"]), float(ayer["Low"]), float(ayer["Close"])

    piv = (pdh + pdl + pdc) / 3
    r1, s1 = 2 * piv - pdl, 2 * piv - pdh
    r2, s2 = piv + (pdh - pdl), piv - (pdh - pdl)

    lst = [
        Nivel(pdh, "Máx ayer"), Nivel(pdl, "Mín ayer"), Nivel(pdc, "Cierre ayer"),
        Nivel(piv, "Pivote"), Nivel(r1, "R1"), Nivel(s1, "S1"),
        Nivel(r2, "R2"), Nivel(s2, "S2"),
    ]

    # Apertura semanal y mensual
    idx = df.index
    sem = df[idx >= (idx[-1] - timedelta(days=int(idx[-1].weekday())))]
    if len(sem):
        lst.append(Nivel(float(sem.iloc[0]["Open"]), "Apert. semana"))
    mes = df[(idx.year == idx[-1].year) & (idx.month == idx[-1].month)]
    if len(mes):
        lst.append(Nivel(float(mes.iloc[0]["Open"]), "Apert. mes"))

    # Rango asiático de esta madrugada
    asia = {}
    if intradia is not None and len(intradia):
        hoy = datetime.now(ZONA).date()
        tramo = intradia[(intradia.index.date == hoy) &
                         (intradia.index.hour >= ASIA_INICIO) &
                         (intradia.index.hour < ASIA_FIN)]
        if len(tramo) == 0:   # aún de madrugada o festivo: coge la última sesión disponible
            ayer_d = hoy - timedelta(days=1)
            tramo = intradia[(intradia.index.date == ayer_d) &
                             (intradia.index.hour >= ASIA_INICIO) &
                             (intradia.index.hour < ASIA_FIN)]
        if len(tramo):
            ah, al = float(tramo["High"].max()), float(tramo["Low"].min())
            lst += [Nivel(ah, "Máx Asia"), Nivel(al, "Mín Asia")]
            asia = {"alto": ah, "bajo": al, "rango": ah - al,
                    "rompio_max": ah > pdh, "rompio_min": al < pdl}

    return lst, {"pdh": pdh, "pdl": pdl, "pdc": pdc, "asia": asia}


# ════════════════════════════════════════════════════════════════════════════
#  ANÁLISIS DE UN ACTIVO
# ════════════════════════════════════════════════════════════════════════════

@dataclass
class Activo:
    nombre: str
    emoji: str
    dec: int
    precio: float = 0.0
    var_pct: float = 0.0
    punt: float = 0.0
    etiqueta: str = ""
    atr_d: float = 0.0
    rango_ayer: float = 0.0
    vol_z: float | None = None
    arriba: list = field(default_factory=list)
    abajo: list = field(default_factory=list)
    datos: dict = field(default_factory=dict)
    frases: list = field(default_factory=list)
    error: str = ""


def analizar(cfg: dict) -> Activo:
    act = Activo(nombre=cfg["nombre"], emoji=cfg["emoji"], dec=cfg["dec"])
    try:
        df = serie_diaria(cfg["precio"])
        intradia = serie_horaria(cfg["precio"])

        act.precio = float(df["Close"].iloc[-1])
        anterior = float(df["Close"].iloc[-2])
        act.var_pct = 100 * (act.precio / anterior - 1) if anterior else 0.0
        act.punt, act.etiqueta = sesgo(df)
        act.atr_d = float(atr(df).iloc[-1])
        act.rango_ayer = float(df["High"].iloc[-2] - df["Low"].iloc[-2])

        lst, datos = niveles(df, intradia)
        act.datos = datos

        lst = fusionar(lst, act.atr_d)
        arriba = sorted([n for n in lst if n.precio > act.precio], key=lambda n: n.precio)
        abajo = sorted([n for n in lst if n.precio <= act.precio], key=lambda n: -n.precio)
        act.arriba = arriba[:NIVELES_MOSTRAR]
        act.abajo = abajo[:NIVELES_MOSTRAR]

        # Volumen de ayer en desviaciones típicas sobre su media
        try:
            dv = df if cfg["volumen"] == cfg["precio"] else serie_diaria(cfg["volumen"])
            v = dv["Volume"].replace(0, pd.NA).dropna()
            if len(v) > VOL_MEDIA + 2:
                ult = float(v.iloc[-2])
                med = float(v.iloc[-(VOL_MEDIA + 2):-2].mean())
                sd = float(v.iloc[-(VOL_MEDIA + 2):-2].std())
                if sd > 0:
                    act.vol_z = (ult - med) / sd
        except Exception as e:
            aviso(f"volumen {cfg['nombre']}: {e}")

        act.frases = frecuencias(df)
    except Exception as e:
        act.error = str(e)
        aviso(f"{cfg['nombre']}: {e}\n{traceback.format_exc()}")
    return act


# ════════════════════════════════════════════════════════════════════════════
#  CONTEXTO, AGENDA Y NOTICIAS
# ════════════════════════════════════════════════════════════════════════════

def contexto() -> str:
    trozos = []
    for c in CONTEXTO:
        try:
            df = yf.Ticker(c["ticker"]).history(period="5d", interval="1d")
            if df is None or len(df) < 2:
                continue
            ult, prev = float(df["Close"].iloc[-1]), float(df["Close"].iloc[-2])
            var = 100 * (ult / prev - 1) if prev else 0
            trozos.append(f"{c['nombre']} {fmt(ult, c['dec'])}{c.get('sufijo', '')} ({fmt(var, 2, True)}%)")
        except Exception as e:
            aviso(f"contexto {c['nombre']}: {e}")
    return " · ".join(trozos) if trozos else "sin datos de contexto"


def agenda() -> list[str]:
    """Eventos de hoy que mueven estos activos. Si falla, el informe sigue."""
    try:
        r = requests.get(CALENDARIO_URL, timeout=20,
                         headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        eventos = r.json()
    except Exception as e:
        aviso(f"calendario: {e}")
        return []

    hoy = datetime.now(ZONA).date()
    salida = []
    for ev in eventos:
        try:
            titulo = ev.get("title", "")
            pais = ev.get("country", "")
            impacto = (ev.get("impact") or "").lower()
            cuando = ev.get("date")
            if not cuando:
                continue
            dt = datetime.fromisoformat(cuando.replace("Z", "+00:00")).astimezone(ZONA)
            if dt.date() != hoy:
                continue
            relevante = (impacto == "high" and pais in CAL_MONEDAS) or \
                        any(k in titulo.lower() for k in CAL_CLAVES)
            if not relevante:
                continue
            esp = ev.get("forecast") or "–"
            ant = ev.get("previous") or "–"
            marca = "🔴" if impacto == "high" else "🟠"
            salida.append(f"{marca} {dt:%H:%M} {pais} · {titulo} (esp. {esp} / ant. {ant})")
        except Exception:
            continue
    return sorted(set(salida))[:8]


def noticias() -> list[str]:
    try:
        import feedparser
    except ImportError:
        return []
    titulares = []
    for url in RSS:
        try:
            feed = feedparser.parse(url)
            for e in feed.entries[:4]:
                t = e.get("title", "").strip()
                if t:
                    titulares.append(t)
        except Exception as e:
            aviso(f"rss {url}: {e}")
    vistos, limpio = set(), []
    for t in titulares:
        if t.lower() not in vistos:
            vistos.add(t.lower())
            limpio.append(t)
    return limpio[:NOTICIAS_MAX]


# ════════════════════════════════════════════════════════════════════════════
#  REDACCIÓN
# ════════════════════════════════════════════════════════════════════════════

def bloque_activo(a: Activo) -> str:
    if a.error:
        return f"\n{a.emoji} <b>{a.nombre}</b>\n⚠️ sin datos ({a.error})\n"

    d, L = a.dec, []
    L.append(f"\n{a.emoji} <b>{a.nombre}</b> · {fmt(a.precio, d)} ({fmt(a.var_pct, 2, True)}%)")
    L.append(f"Sesgo <b>{a.etiqueta}</b> ({fmt(a.punt, 0, True)})")

    L.append("\n<b>Niveles</b>")
    for n in reversed(a.arriba):
        dist = abs(n.precio - a.precio) / a.atr_d if a.atr_d else 0
        L.append(f"▲ {fmt(n.precio, d)}  {n.nombre} ({fmt(dist, 2)} ATR)")
    L.append(f"— — {fmt(a.precio, d)} — —")
    for n in a.abajo:
        dist = abs(n.precio - a.precio) / a.atr_d if a.atr_d else 0
        L.append(f"▼ {fmt(n.precio, d)}  {n.nombre} ({fmt(dist, 2)} ATR)")

    pct = 100 * a.rango_ayer / a.atr_d if a.atr_d else 0
    L.append(f"\nATR {fmt(a.atr_d, d)} · ayer recorrió {fmt(a.rango_ayer, d)} ({pct:.0f}%)")

    asia = a.datos.get("asia") or {}
    if asia:
        rotos = []
        if asia.get("rompio_max"):
            rotos.append("se llevó el máx de ayer")
        if asia.get("rompio_min"):
            rotos.append("se llevó el mín de ayer")
        extra = " · " + " y ".join(rotos) if rotos else ""
        L.append(f"Asia {fmt(asia['bajo'], d)}–{fmt(asia['alto'], d)} "
                 f"(rango {fmt(asia['rango'], d)}){extra}")

    if a.vol_z is not None:
        alerta = "  ⚠️ inusual" if abs(a.vol_z) >= 2 else ""
        L.append(f"Volumen ayer {fmt(a.vol_z, 1, True)}σ{alerta}")

    # Escenarios: niveles y qué los invalida, no recomendaciones.
    # Si el precio está fuera de todo el rango de niveles por un lado, se usa
    # medio ATR como referencia en vez de dejar el bloque vacío.
    if a.arriba or a.abajo:
        arr = a.arriba[0].precio if a.arriba else a.precio + a.atr_d / 2
        abj = a.abajo[0].precio if a.abajo else a.precio - a.atr_d / 2
        obj_arr = a.arriba[1].precio if len(a.arriba) > 1 else arr + a.atr_d / 2
        obj_abj = a.abajo[1].precio if len(a.abajo) > 1 else abj - a.atr_d / 2
        L.append("\n<b>Escenarios</b>")
        L.append(f"· Sobre {fmt(arr, d)} → {fmt(obj_arr, d)} · inval. {fmt(abj, d)}")
        L.append(f"· Bajo {fmt(abj, d)} → {fmt(obj_abj, d)} · inval. {fmt(arr, d)}")
        if not a.arriba:
            L.append("<i>Sin niveles por encima: el precio está en zona despejada.</i>")
        if not a.abajo:
            L.append("<i>Sin niveles por debajo: el precio está en zona despejada.</i>")

    if a.frases:
        L.append("\n<i>Base histórica: " + "; ".join(a.frases) + "</i>")
    return "\n".join(L)


def redactar(activos: list[Activo], ctx: str, eventos: list[str], noticiario: list[str]) -> str:
    ahora = datetime.now(ZONA)
    dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
             "agosto", "septiembre", "octubre", "noviembre", "diciembre"]

    L = [f"📊 <b>INFORME · {dias[ahora.weekday()]} {ahora.day} {meses[ahora.month - 1]}</b>",
         f"\n🌍 <b>Contexto</b>\n{ctx}"]

    L.append("\n⏰ <b>Hoy</b>")
    L.extend(eventos if eventos else ["Sin eventos relevantes programados"])

    for a in activos:
        L.append("\n" + "━" * 18)
        L.append(bloque_activo(a))

    if noticiario:
        L.append("\n" + "━" * 18)
        L.append("\n📰 <b>Titulares</b>")
        L.extend(f"· {t}" for t in noticiario)

    L.append("\n<i>Niveles calculados sobre datos de Yahoo Finance. "
             "Pueden diferir unos puntos de tu bróker: contrasta con el gráfico "
             "antes de operar.</i>")
    return "\n".join(L)


# ════════════════════════════════════════════════════════════════════════════
#  ENVÍO
# ════════════════════════════════════════════════════════════════════════════

def enviar_telegram(texto: str):
    token, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        aviso("Telegram sin configurar, me lo salto")
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    # Telegram corta en 4096 caracteres: se trocea por saltos de línea
    trozos, actual = [], ""
    for linea in texto.split("\n"):
        if len(actual) + len(linea) + 1 > 3800:
            trozos.append(actual)
            actual = linea
        else:
            actual += ("\n" if actual else "") + linea
    if actual:
        trozos.append(actual)

    for t in trozos:
        try:
            r = requests.post(url, timeout=20, data={
                "chat_id": chat, "text": t,
                "parse_mode": "HTML", "disable_web_page_preview": True})
            if not r.ok:
                aviso(f"Telegram respondió {r.status_code}: {r.text[:200]}")
        except Exception as e:
            aviso(f"Telegram: {e}")


def enviar_correo(texto: str):
    serv = os.getenv("SMTP_SERVIDOR", "smtp.gmail.com")
    puerto = int(os.getenv("SMTP_PUERTO", "587"))
    usuario, clave = os.getenv("SMTP_USUARIO"), os.getenv("SMTP_CLAVE")
    destino = os.getenv("CORREO_DESTINO", usuario)
    if not usuario or not clave:
        aviso("correo sin configurar, me lo salto")
        return

    cuerpo = f"<html><body style='font-family:system-ui,sans-serif;font-size:15px'>" \
             f"{texto.replace(chr(10), '<br>')}</body></html>"
    msg = MIMEText(cuerpo, "html", "utf-8")
    msg["Subject"] = f"Informe de mercados · {datetime.now(ZONA):%d/%m}"
    msg["From"], msg["To"] = usuario, destino
    try:
        with smtplib.SMTP(serv, puerto, timeout=30) as s:
            s.starttls()
            s.login(usuario, clave)
            s.send_message(msg)
    except Exception as e:
        aviso(f"correo: {e}")


# ════════════════════════════════════════════════════════════════════════════
#  PRINCIPAL
# ════════════════════════════════════════════════════════════════════════════

def main():
    # El cron de GitHub va en UTC y no sabe de horario de verano. Se programan
    # dos horas y el script descarta la que no toca, salvo ejecución manual.
    hora_obj = int(os.getenv("HORA_LOCAL", "6"))
    if os.getenv("FORZAR", "").lower() not in ("1", "true", "si", "sí"):
        local = datetime.now(ZONA).hour
        if local != hora_obj:
            print(f"No toca: son las {local}h locales y el informe sale a las {hora_obj}h.")
            return

    print("Descargando datos…")
    activos = [analizar(c) for c in ACTIVOS]
    ctx = contexto()
    eventos = agenda()
    titulares = noticias()

    texto = redactar(activos, ctx, eventos, titulares)

    with open("informe.html", "w", encoding="utf-8") as f:
        f.write(texto.replace("\n", "<br>\n"))
    print(texto.replace("<b>", "").replace("</b>", "")
              .replace("<i>", "").replace("</i>", ""))

    enviar_telegram(texto)
    enviar_correo(texto)
    print("Listo.")


if __name__ == "__main__":
    main()
