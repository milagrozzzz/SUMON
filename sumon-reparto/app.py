"""
SUMON SRL · Planificador de reparto
Aplicación para el encargado de rutas: carga el Excel, calcula las rutas con VNS-ILS
y muestra el mapa, las hojas de ruta y el ahorro frente a la programación por zonas.

    streamlit run app.py
"""
import hashlib
import io
import json
import tempfile
from pathlib import Path

import folium
import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
from plotly.subplots import make_subplots
from streamlit_folium import st_folium

from sumon import motor
from sumon.pdf import hoja_ruta_pdf

RAIZ = Path(__file__).resolve().parent
BD_EJEMPLO = RAIZ / "datos" / "SUMON_BD_VNS-ILS.xlsx"
SOLUCIONES = RAIZ / "resultados" / "soluciones.json"

VINO, OSCURO, TINTA, CREMA, LINEA, GRIS = "#8C2F45", "#2B1520", "#3D2A31", "#FBF8F3", "#E4D8CD", "#6B5960"
COLOR = {"V1": "#8C2F45", "V2": "#2E6FA7", "V3": "#2F7D52", "V4": "#B86E00"}
PAGINAS = ["Resumen del día", "Mapa de rutas", "Hojas de ruta", "Todos los días",
           "Datos del día", "Ahorro logrado", "Cómo se calcula"]
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

st.set_page_config(page_title="SUMON · Planificador de reparto", page_icon="🚚", layout="wide")
st.html("""<style>
.block-container{padding-top:1.6rem;max-width:1400px}
h1,h2,h3{font-family:'Space Grotesk',Inter,sans-serif;color:#2B1520}
[data-testid="stMetric"]{background:#fff;border:1px solid #E4D8CD;border-radius:14px;padding:14px 18px}
[data-testid="stMetricValue"]{font-family:'Space Grotesk',sans-serif;color:#2B1520}
.tarjeta{background:#fff;border:1px solid #E4D8CD;border-radius:14px;padding:16px 18px;margin-bottom:12px}
.aviso{display:flex;gap:10px;padding:9px 0;border-bottom:1px solid #F0E7DE}
.punto{flex:0 0 9px;height:9px;border-radius:50%;margin-top:7px}
.chico{color:#6B5960;font-size:.88rem}
</style>""")


# ----------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------
def num(x, d=0):
    return f"{x:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", " ")


def nombre_dia(fecha):
    f = pd.Timestamp(fecha)
    return f"{DIAS[f.dayofweek].capitalize()} {f:%d/%m/%Y}"


def icono(tipo, color, tam=40):
    cuerpo = {
        "Camión": '<rect x="3" y="12" width="26" height="20" rx="2"/><path d="M29 18h8l6 7v7H29z"/><circle cx="12" cy="35" r="4"/><circle cx="36" cy="35" r="4"/>',
        "Furgón": '<path d="M4 14h24v18H4z"/><path d="M28 19h7l7 6v7H28z"/><circle cx="12" cy="35" r="3.5"/><circle cx="35" cy="35" r="3.5"/>',
        "Van": '<path d="M5 30V20c0-3 2-6 6-6h18l9 7h4c2 0 3 1 3 3v6z"/><path d="M14 14v8h24"/><circle cx="13" cy="32" r="3.5"/><circle cx="35" cy="32" r="3.5"/>',
    }[tipo]
    return (f'<svg width="{tam}" height="{tam}" viewBox="0 0 48 48" fill="none" stroke="{color}" stroke-width="2.4" '
            f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{cuerpo}</svg>')


# ----------------------------------------------------------------------
# Base de datos y soluciones
# ----------------------------------------------------------------------
def preparar_base(contenido, nombre):
    """Inicia el motor con el Excel (una sola vez por archivo)."""
    clave = hashlib.md5(contenido).hexdigest()
    if st.session_state.get("base") != clave:
        ruta = BD_EJEMPLO
        if contenido != BD_EJEMPLO.read_bytes():
            tmp = Path(tempfile.gettempdir()) / f"sumon_{clave}.xlsx"
            tmp.write_bytes(contenido)
            ruta = tmp
        motor.iniciar(ruta)
        st.session_state["base"] = clave
        st.session_state["archivo"] = nombre
        st.session_state["detalles"] = {}
        guardadas = {}
        if ruta == BD_EJEMPLO and SOLUCIONES.exists():
            guardadas = json.loads(SOLUCIONES.read_text(encoding="utf-8"))
        st.session_state["soluciones"] = guardadas
    return st.session_state["soluciones"]


def calcular(fecha, replicas):
    barra = st.progress(0.0, text=f"Calculando rutas del {nombre_dia(fecha)}…")
    r = motor.resolver_dia(fecha, replicas=replicas, progreso=lambda x: barra.progress(x, text="Buscando mejores rutas…"))
    barra.empty()
    st.session_state["soluciones"][r["fecha"]] = r
    st.session_state["detalles"] = {k: v for k, v in st.session_state["detalles"].items() if k[0] != r["fecha"]}
    return r


def detalle(fecha, metodo="vns"):
    """Paradas y resumen por vehículo de un método en un día (se guarda en memoria)."""
    clave = (fecha, metodo)
    if clave not in st.session_state["detalles"]:
        sol = st.session_state["soluciones"][fecha]
        motor.cargar_dia(fecha)
        rutas = motor.de_codigos(sol["rutas"][metodo])
        st.session_state["detalles"][clave] = motor.detalle(rutas, salida_flexible=(metodo != "zonas"))
    return st.session_state["detalles"][clave]


def resuelto(fecha):
    s = st.session_state["soluciones"].get(fecha)
    return bool(s and s.get("factible"))


# ----------------------------------------------------------------------
# Mapa
# ----------------------------------------------------------------------
@st.cache_data(show_spinner=False, ttl=7 * 24 * 3600)
def geometria(puntos):
    """Trazo por calles entre puntos (lon, lat) con OSRM/OpenStreetMap; si no responde, líneas rectas."""
    try:
        coords = ";".join(f"{lon:.5f},{lat:.5f}" for lon, lat in puntos)
        r = requests.get(f"https://router.project-osrm.org/route/v1/driving/{coords}",
                         params={"overview": "full", "geometries": "geojson"}, timeout=10)
        r.raise_for_status()
        linea = r.json()["routes"][0]["geometry"]["coordinates"]
        return [(lat, lon) for lon, lat in linea], True
    except Exception:
        return [(lat, lon) for lon, lat in puntos], False


def deposito():
    n = motor.nodos_df.set_index("Nodo").loc[0]
    return float(n["Latitud"]), float(n["Longitud"])


def mapa(paradas, vehiculos_ver, alto=560, satelite=False, por_calles=True, numeros=True):
    lat0, lon0 = deposito()
    m = folium.Map(location=[lat0, lon0], zoom_start=12, tiles=None, control_scale=True)
    folium.TileLayer("OpenStreetMap", name="Calles").add_to(m)
    folium.TileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
                     attr="Esri World Imagery", name="Satélite", show=satelite).add_to(m)
    limites = [[lat0, lon0]]
    sin_calles = False
    for v in vehiculos_ver:
        g = paradas[paradas["Vehículo"] == v].sort_values("Orden")
        if g.empty:
            continue
        puntos = [(lon0, lat0)] + list(zip(g["Longitud"], g["Latitud"])) + [(lon0, lat0)]
        trazo, ok = geometria(tuple(puntos)) if por_calles else ([(la, lo) for lo, la in puntos], True)
        sin_calles |= not ok
        capa = folium.FeatureGroup(name=f"{v}")
        folium.PolyLine(trazo, color=COLOR[v], weight=5, opacity=.85, tooltip=f"{v}").add_to(capa)
        for _, p in g.iterrows():
            nota = "<br><b>Refrigerio aquí</b>" if p["Refrigerio"] else ""
            if p["Espera (min)"] >= 10 and not p["Refrigerio"]:
                nota += f"<br>Espera {p['Espera (min)']} min a que abra"
            html = (f"<div style='font-family:Inter,sans-serif;font-size:13px;min-width:220px'>"
                    f"<div style='color:{COLOR[v]};font-weight:600'>{v} · parada {p['Orden']}</div>"
                    f"<div style='font-size:15px;font-weight:600;margin:2px 0'>{p['Cliente']} · {p['Tipo']}</div>"
                    f"{p['Dirección']}, {p['Distrito']}<br>Pedido {p['Pedido']} · {num(p['Kg'])} kg · {num(p['Cajas'])} cajas"
                    f"<br>Recibe {p['Recibe']}<br>Llega <b>{p['Llega']}</b> · atiende {p['Atiende']}–{p['Termina']}"
                    f"<br>Pago: {p['Pago']}{nota}</div>")
            etiqueta = str(p["Orden"]) if numeros else ""
            folium.Marker(
                [p["Latitud"], p["Longitud"]], popup=folium.Popup(html, max_width=300), tooltip=f"{v}-{p['Orden']} {p['Cliente']}",
                icon=folium.DivIcon(html=f"<div style='background:{COLOR[v]};color:#fff;border:2px solid #fff;border-radius:50%;"
                                         f"width:24px;height:24px;font:700 12px Inter,sans-serif;display:flex;align-items:center;"
                                         f"justify-content:center;box-shadow:0 1px 4px #0005'>{etiqueta}</div>",
                                    icon_size=(24, 24), icon_anchor=(12, 12))).add_to(capa)
            limites.append([p["Latitud"], p["Longitud"]])
        capa.add_to(m)
    folium.Marker([lat0, lon0], tooltip="Almacén SUMON (San Luis)",
                  icon=folium.DivIcon(html=f"<div style='background:{OSCURO};color:#fff;border-radius:6px;padding:3px 7px;"
                                           f"font:700 12px Inter,sans-serif;white-space:nowrap'>Almacén</div>",
                                      icon_size=(70, 22), icon_anchor=(35, 11))).add_to(m)
    folium.LayerControl(collapsed=True).add_to(m)
    m.fit_bounds(limites, padding=(20, 20))
    st_folium(m, height=alto, use_container_width=True, returned_objects=[], key=f"mapa_{alto}_{'-'.join(vehiculos_ver)}_{len(paradas)}")
    if sin_calles:
        st.caption("Sin conexión con el servicio de calles: algunas rutas se muestran en línea recta.")


def enlaces_google(g):
    """Enlaces de navegación de Google Maps (hasta 9 paradas intermedias por enlace)."""
    lat0, lon0 = deposito()
    pts = [(lat0, lon0)] + list(zip(g["Latitud"], g["Longitud"])) + [(lat0, lon0)]
    enlaces, i, tramo = [], 0, 10
    while i < len(pts) - 1:
        parte = pts[i:i + tramo + 1]
        o, d, w = parte[0], parte[-1], parte[1:-1]
        url = (f"https://www.google.com/maps/dir/?api=1&travelmode=driving&origin={o[0]:.6f},{o[1]:.6f}"
               f"&destination={d[0]:.6f},{d[1]:.6f}")
        if w:
            url += "&waypoints=" + "%7C".join(f"{a:.6f},{b:.6f}" for a, b in w)
        desde, hasta = i, min(i + tramo, len(pts) - 1)
        texto = f"paradas {max(desde, 1)} a {min(hasta, len(pts) - 2)}" + (" y regreso" if hasta == len(pts) - 1 else "")
        enlaces.append((texto, url))
        i += tramo
    return enlaces


# ----------------------------------------------------------------------
# Barra lateral
# ----------------------------------------------------------------------
with st.sidebar:
    st.markdown(f"<div style='font:700 12px Inter;letter-spacing:.14em;color:#B86E00'>SUMON SRL</div>"
                f"<div style='font:600 22px Space Grotesk,Inter;color:{OSCURO};margin-bottom:8px'>Planificador de reparto</div>",
                unsafe_allow_html=True)
    pagina = st.radio("Sección", PAGINAS, label_visibility="collapsed")

subido = st.session_state.get("excel_subido")
contenido, nombre = (subido if subido else (BD_EJEMPLO.read_bytes(), BD_EJEMPLO.name))
try:
    soluciones = preparar_base(contenido, nombre)
except Exception as e:
    st.error(f"No se pudo leer el Excel: {e}. Vuelve a cargar el archivo de ejemplo en «Datos del día».")
    st.session_state.pop("excel_subido", None)
    st.stop()

fechas = [str(f) for f in motor.fechas]
with st.sidebar:
    st.divider()
    fecha = st.selectbox("Día de reparto", fechas, index=fechas.index("2026-11-13") if "2026-11-13" in fechas else 0,
                         format_func=nombre_dia)
    rapido = st.toggle("Cálculo rápido (1 intento)", help="Por defecto se hacen 5 intentos y se guarda el mejor.")
    if st.button("Recalcular rutas", type="primary", use_container_width=True):
        calcular(fecha, 1 if rapido else 5)
    st.caption(f"Archivo: {st.session_state['archivo']}")
    st.caption("Almacén San Luis · jornada 07:30–18:00 · sábado hasta 14:00")

if not resuelto(fecha) and pagina not in ("Datos del día", "Cómo se calcula", "Todos los días", "Ahorro logrado"):
    st.title(pagina)
    st.info(f"Todavía no hay rutas para el {nombre_dia(fecha)}. Presiona «Recalcular rutas» en la barra lateral.")
    st.stop()


# ----------------------------------------------------------------------
# Páginas
# ----------------------------------------------------------------------
def pagina_resumen():
    paradas, res = detalle(fecha)
    _, res_z = detalle(fecha, "zonas")
    usados = res[res["Clientes"] > 0]
    motor.cargar_dia(fecha)
    st.title("Resumen del día")
    st.caption(f"{nombre_dia(fecha)} · plan listo para despachar")
    a, b, c = st.columns(3)
    a.metric("Entregas del día", f"{len(paradas)}", f"{motor.pedidos_df['Fecha entrega'].astype(str).eq(fecha).sum()} pedidos", delta_color="off")
    b.metric("Vehículos en ruta", f"{len(usados)} de {len(res)}")
    ahorro = res_z["Km"].sum() - res["Km"].sum()
    c.metric("Recorrido total", f"{num(res['Km'].sum())} km", f"{num(ahorro)} km menos que por zonas", delta_color="off")
    a, b, c = st.columns(3)
    a_tiempo = len(paradas) - int(res["Entregas tarde"].sum())
    a.metric("Entregas a tiempo", f"{a_tiempo} de {len(paradas)}")
    ult = usados.sort_values("regreso_min").iloc[-1]
    b.metric("Último regreso", ult["Regreso"], f"{ult['Vehículo']} · límite {motor.minutos_a_hora(motor.DIA['llegada_max'])}", delta_color="off")
    cap = sum(v["cap_kg"] for v in motor.vehiculos)
    c.metric("Carga del día", f"{num(res['Kg'].sum())} kg", f"{res['Kg'].sum() / cap:.0%} de la flota", delta_color="off")

    izq, der = st.columns([3, 2])
    with izq:
        st.subheader("Rutas del día")
        mapa(paradas, list(usados["Vehículo"]), alto=420, numeros=False)
    with der:
        st.subheader("Para tener en cuenta hoy")
        avisos = []
        for _, r in usados.iterrows():
            margen = motor.DIA["llegada_max"] - r["regreso_min"]
            if margen < 30:
                avisos.append(("#B86E00", "Poco margen", f"{r['Vehículo']} vuelve a las {r['Regreso']}: debe salir puntual a las {r['Salida']}."))
        tarde = paradas[paradas["inicio_min"] >= 14 * 60 - 1]
        if len(tarde):
            vs = ", ".join(sorted(tarde["Vehículo"].unique()))
            avisos.append((VINO, "Clientes que reciben por la tarde", f"{len(tarde)} entregas desde las 14:00 ({vs}); la tripulación almuerza mientras espera."))
        for _, r in usados.iterrows():
            if r["regreso_min"] < 14 * 60:
                avisos.append(("#2F7D52", "Vehículo libre en la tarde", f"{r['Vehículo']} termina a las {r['Fin jornada']}: puede apoyar en almacén o llevar un pedido urgente."))
        for _, r in res[res["Clientes"] == 0].iterrows():
            avisos.append(("#2F7D52", "Vehículo disponible", f"{r['Vehículo']} ({r['Tipo']}) no sale hoy: queda libre para urgencias."))
        juntos = paradas[paradas["Pedido"].str.contains(r"\+")]
        for _, p in juntos.iterrows():
            avisos.append(("#2E6FA7", "Pedidos juntos", f"{p['Cliente']} ({p['Distrito']}) tiene varios pedidos: se entregan en una sola parada."))
        if res["Entregas tarde"].sum():
            avisos.append(("#B3261E", "Entregas fuera de horario", "Hay entregas que no llegan a tiempo: revisa la hoja de ruta."))
        if not avisos:
            avisos.append(("#2F7D52", "Todo en orden", "Ninguna alerta para este día."))
        st.html("".join(f"<div class='aviso'><span class='punto' style='background:{c}'></span><div><b>{t}</b><br>{x}</div></div>" for c, t, x in avisos))

    st.subheader("Vehículos")
    cols = st.columns(len(res))
    for col, (_, r) in zip(cols, res.iterrows()):
        v = r["Vehículo"]
        placa = motor.flota_df.set_index("ID").loc[v, "Placa"]
        if r["Clientes"]:
            cuerpo = (f"<b>{r['Clientes']}</b> clientes · <b>{num(r['Km'], 1)}</b> km<br>Sale <b>{r['Salida']}</b> · vuelve <b>{r['Regreso']}</b>"
                      f"<div class='chico' style='margin-top:8px'>Carga {num(r['Kg'])} kg · {r['Uso']:.0%}</div>"
                      f"<div style='height:8px;border-radius:4px;background:#F0E7DE;margin-top:4px'><div style='width:{min(r['Uso'], 1) * 100:.0f}%;height:8px;border-radius:4px;background:{COLOR[v]}'></div></div>")
        else:
            cuerpo = "<span class='chico'>No sale hoy</span>"
        col.html(f"<div class='tarjeta' style='border-top:5px solid {COLOR[v]}'><div style='display:flex;gap:10px;align-items:center'>"
                 f"{icono(r['Tipo'], COLOR[v], 42)}<div><b style='font-size:1.05rem'>{v} · {r['Tipo']}</b><br><span class='chico'>Placa {placa} · {num(r['Capacidad (kg)'])} kg</span></div></div>"
                 f"<div style='margin-top:10px'>{cuerpo}</div></div>")


def pagina_mapa():
    st.title("Mapa de rutas")
    st.caption(f"{nombre_dia(fecha)} · toca una parada para ver el detalle. Cada color es un vehículo.")
    a, b, c = st.columns([3, 2, 1])
    plan = b.segmented_control("Plan", ["Plan propuesto", "Cómo se haría hoy (por zonas)"], default="Plan propuesto")
    metodo = "zonas" if plan and plan.startswith("Cómo") else "vns"
    paradas, res = detalle(fecha, metodo)
    usados = list(res[res["Clientes"] > 0]["Vehículo"])
    ver = a.pills("Vehículos", usados, selection_mode="multi", default=usados, format_func=lambda v: f"{v} · {res.set_index('Vehículo').loc[v, 'Tipo']}")
    sat = c.toggle("Satélite")
    km = res[res["Vehículo"].isin(ver)]["Km"].sum()
    st.caption(f"Recorrido mostrado: **{num(km, 1)} km**" + ("" if metodo == "vns" else " · así se repartiría hoy con zonas fijas"))
    izq, der = st.columns([3, 1.3])
    with izq:
        mapa(paradas, ver or usados, alto=640, satelite=sat)
    with der:
        v = st.selectbox("Detalle del vehículo", ver or usados)
        r = res.set_index("Vehículo").loc[v]
        g = paradas[paradas["Vehículo"] == v].sort_values("Orden")
        st.html(f"<div style='display:flex;gap:10px;align-items:center'>{icono(r['Tipo'], COLOR[v], 34)}<div><b>{v} · {r['Tipo']}</b><br>"
                f"<span class='chico'>{r['Clientes']} clientes · {num(r['Km'], 1)} km · sale {r['Salida']} · vuelve {r['Regreso']}</span></div></div>")
        st.dataframe(g[["Orden", "Llega", "Cliente", "Distrito"]], hide_index=True, use_container_width=True, height=min(38 + 35 * len(g), 420))
        st.markdown("**Navegación para el conductor**")
        for texto, url in enlaces_google(g):
            st.link_button(f"Abrir en Google Maps · {texto}", url, use_container_width=True)


def jornada_figura(g, r):
    """Barra de la jornada: carga, manejo, espera, entrega, refrigerio y liquidación."""
    seg = []
    def add(a, b, tipo):
        if b - a > 0.3:
            seg.append((a, b, tipo))
    add(motor.HORA_INGRESO, motor.HORA_SALIDA, "Carga")
    hora = r["salida_min"]
    add(motor.HORA_SALIDA, hora, "Espera")
    for _, p in g.iterrows():
        add(hora, p["llegada_min"], "Manejo")
        if p["Refrigerio"]:
            a0 = max(p["llegada_min"], motor.H_REFRIG)
            add(p["llegada_min"], a0, "Espera"); add(a0, a0 + motor.T_REFRIG, "Refrigerio"); add(a0 + motor.T_REFRIG, p["inicio_min"], "Espera")
        else:
            add(p["llegada_min"], p["inicio_min"], "Espera")
        add(p["inicio_min"], p["fin_min"], "Entrega")
        hora = p["fin_min"]
    add(hora, r["regreso_min"], "Manejo")
    fin = r["regreso_min"]
    if r.get("almuerzo_al_volver"):
        add(fin, fin + motor.T_REFRIG, "Refrigerio"); fin += motor.T_REFRIG
    add(fin, fin + motor.T_LIQ, "Liquidación")
    colores = {"Carga": "#6B5960", "Manejo": "#BDB3AA", "Entrega": VINO, "Espera": "#E8DDD2", "Refrigerio": "#E59A00", "Liquidación": OSCURO}
    fig = go.Figure()
    for tipo, c in colores.items():
        s = [x for x in seg if x[2] == tipo]
        if s:
            fig.add_bar(y=[""] * len(s), x=[b - a for a, b, _ in s], base=[a for a, _, _ in s], orientation="h", marker_color=c, name=tipo,
                        hovertemplate=[f"{tipo}: {motor.minutos_a_hora(a)}–{motor.minutos_a_hora(b)}<extra></extra>" for a, b, _ in s])
    t = list(range(480, int(motor.DIA["fin"]) + 1, 60))
    fig.update_layout(barmode="overlay", height=150, margin=dict(l=0, r=0, t=10, b=0), plot_bgcolor="#F7F1EB", paper_bgcolor="rgba(0,0,0,0)",
                      legend=dict(orientation="h", y=1.35, x=0), xaxis=dict(tickvals=t, ticktext=[f"{x // 60:02d}:00" for x in t], range=[450, motor.DIA["fin"] + 5]))
    fig.add_vline(x=motor.DIA["fin"], line_dash="dash", line_color=VINO)
    return fig


def pagina_hojas():
    st.title("Hojas de ruta")
    st.caption(f"{nombre_dia(fecha)} · una hoja por vehículo, lista para imprimir o enviar al conductor.")
    paradas, res = detalle(fecha)
    usados = res[res["Clientes"] > 0]
    tabs = st.tabs([f"{r['Vehículo']} · {r['Tipo']}" for _, r in usados.iterrows()])
    for tab, (_, r) in zip(tabs, usados.iterrows()):
        with tab:
            v = r["Vehículo"]
            g = paradas[paradas["Vehículo"] == v].sort_values("Orden")
            f = motor.flota_df.set_index("ID").loc[v]
            tripulacion = "conductor y 1 ayudante" if int(f["Tripulación (ayudantes)"]) else "solo conductor"
            st.html(f"<div style='display:flex;gap:14px;align-items:center'>{icono(r['Tipo'], COLOR[v], 50)}<div><div style='font:600 22px Space Grotesk,Inter'>{v} · {r['Tipo']} · Placa {f['Placa']}</div>"
                    f"<span class='chico'>{tripulacion} · capacidad {num(r['Capacidad (kg)'])} kg</span></div></div>")
            c = st.columns(5)
            c[0].metric("Clientes", r["Clientes"]); c[1].metric("Carga", f"{num(r['Kg'])} kg"); c[2].metric("Recorrido", f"{num(r['Km'], 1)} km")
            c[3].metric("Sale", r["Salida"]); c[4].metric("Vuelve", r["Regreso"])
            motor.cargar_dia(fecha)
            st.markdown("**Jornada del vehículo**")
            st.plotly_chart(jornada_figura(g, r), use_container_width=True, config={"displayModeBar": False}, key=f"j{v}")
            izq, der = st.columns([3, 1.2])
            with izq:
                tabla = g.assign(Nota=g.apply(lambda p: "; ".join(x for x in [
                    "Refrigerio aquí" if p["Refrigerio"] else "",
                    f"Espera {p['Espera (min)']} min" if p["Espera (min)"] >= 10 and not p["Refrigerio"] else "",
                    "Varios pedidos" if "+" in p["Pedido"] else ""] if x), axis=1))
                tabla = tabla[["Orden", "Llega", "Cliente", "Tipo", "Dirección", "Distrito", "Recibe", "Pedido", "Cajas", "Kg", "Pago", "Nota"]]
                st.dataframe(tabla, hide_index=True, use_container_width=True, column_config={"Orden": "#", "Cajas": st.column_config.NumberColumn(format="%d")})
            with der:
                st.markdown("**Orden de carga en el almacén**")
                st.caption("De arriba hacia abajo: la última entrega va al fondo y la primera queda junto a la puerta.")
                carga = g.sort_values("Orden", ascending=False)[["Orden", "Cliente", "Cajas"]]
                st.dataframe(carga, hide_index=True, use_container_width=True, column_config={"Orden": "Entrega #", "Cajas": st.column_config.NumberColumn(format="%d")})
            b1, b2, b3 = st.columns(3)
            b1.download_button("Imprimir hoja (PDF)", hoja_ruta_pdf(fecha, r, g, f), f"hoja_{v}_{fecha}.pdf", "application/pdf", use_container_width=True, key=f"p{v}")
            xls = io.BytesIO()
            with pd.ExcelWriter(xls) as w:
                tabla.to_excel(w, sheet_name=f"Hoja {v}", index=False)
                carga.to_excel(w, sheet_name="Orden de carga", index=False)
            b2.download_button("Descargar Excel", xls.getvalue(), f"hoja_{v}_{fecha}.xlsx", use_container_width=True, key=f"x{v}")
            url = enlaces_google(g)[0][1]
            b3.link_button("Abrir en Google Maps", url, use_container_width=True)


def pagina_todos():
    st.title("Todos los días")
    faltan = [f for f in fechas if not resuelto(f)]
    if faltan:
        st.warning(f"Faltan {len(faltan)} días por calcular.")
        if st.button("Calcular los días que faltan", type="primary"):
            for f in faltan:
                calcular(f, 1 if rapido else 5)
            st.rerun()
    listos = [f for f in fechas if resuelto(f)]
    if not listos:
        return
    filas = []
    for f in listos:
        paradas, res = detalle(f)
        u = res[res["Clientes"] > 0]
        for _, r in u.iterrows():
            filas.append({"Fecha": pd.Timestamp(f).strftime("%d/%m"), "Vehículo": r["Vehículo"], "Km": r["Km"], "Clientes": r["Clientes"],
                          "Kg": r["Kg"], "Regreso": r["Regreso"], "Horas": r["Horas"]})
    df = pd.DataFrame(filas)
    a, b, c, d = st.columns(4)
    a.metric("Días", len(listos)); b.metric("Entregas", int(df["Clientes"].sum())); c.metric("Recorrido total", f"{num(df['Km'].sum())} km")
    d.metric("Salidas de vehículos", len(df))

    st.subheader("Recorrido de cada vehículo por día")
    fig = go.Figure()
    for v in COLOR:
        s = df[df["Vehículo"] == v]
        fig.add_bar(x=s["Fecha"], y=s["Km"], name=v, marker_color=COLOR[v], hovertemplate=f"{v}: %{{y:.1f}} km<extra></extra>")
    fig.update_layout(barmode="stack", height=340, margin=dict(l=0, r=0, t=10, b=0), yaxis_title="km", legend=dict(orientation="h", y=1.12),
                      plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

    st.subheader("Rutas de todos los días")
    ver = st.pills("Vehículos", list(COLOR), selection_mode="multi", default=list(COLOR), key="todos_v")
    columnas = 4
    filas_g = (len(listos) + columnas - 1) // columnas
    fig = make_subplots(rows=filas_g, cols=columnas, subplot_titles=[nombre_dia(f) for f in listos], horizontal_spacing=.02, vertical_spacing=.06)
    lat0, lon0 = deposito()
    for n, f in enumerate(listos):
        paradas, _ = detalle(f)
        fila, col = n // columnas + 1, n % columnas + 1
        for v in ver:
            g = paradas[paradas["Vehículo"] == v].sort_values("Orden")
            if g.empty:
                continue
            fig.add_scatter(x=[lon0, *g["Longitud"], lon0], y=[lat0, *g["Latitud"], lat0], mode="lines+markers", line=dict(color=COLOR[v], width=2),
                            marker=dict(size=5), name=v, showlegend=False, row=fila, col=col,
                            hovertext=["Almacén", *g["Cliente"], "Almacén"], hoverinfo="text")
        fig.add_scatter(x=[lon0], y=[lat0], mode="markers", marker=dict(symbol="square", size=9, color=OSCURO), showlegend=False, row=fila, col=col, hoverinfo="skip")
    fig.update_xaxes(visible=False); fig.update_yaxes(visible=False, scaleanchor="x", scaleratio=1.02)
    fig.update_layout(height=290 * filas_g, margin=dict(l=0, r=0, t=30, b=0), plot_bgcolor="#F4EFE8", paper_bgcolor="rgba(0,0,0,0)")
    for a in fig.layout.annotations:
        a.font = dict(size=12)
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

    st.subheader("Resumen por día")
    tabla = df.groupby("Fecha").agg(Vehículos=("Vehículo", "count"), Entregas=("Clientes", "sum"), Km=("Km", "sum"),
                                    Kg=("Kg", "sum"), **{"Último regreso": ("Regreso", "max")}).reset_index()
    st.dataframe(tabla, hide_index=True, use_container_width=True, column_config={"Km": st.column_config.NumberColumn(format="%.1f"), "Kg": st.column_config.NumberColumn(format="%.0f")})


def pagina_datos():
    st.title("Datos del día")
    st.caption("Lo que entra al plan: pedidos, clientes, flota y tiempos.")
    izq, der = st.columns([1, 2])
    with izq:
        st.subheader("Archivo de datos")
        f = st.file_uploader("Excel con el formato de SUMON", type=["xlsx"])
        if f is not None and st.session_state.get("excel_subido", (None,))[0] != f.getvalue():
            st.session_state["excel_subido"] = (f.getvalue(), f.name)
            st.rerun()
        if st.session_state.get("excel_subido") and st.button("Volver al archivo de ejemplo"):
            st.session_state.pop("excel_subido"); st.rerun()
        st.caption(f"En uso: {st.session_state['archivo']}")
    motor.cargar_dia(fecha)
    ped = motor.pedidos_df[motor.pedidos_df["Fecha entrega"].astype(str) == fecha]
    cli = motor.clientes_df
    no_camion = int((cli["Cat. vehículo máx. (1=Van,2=Furgón,3=Camión)"] < 3).sum()) if "Cat. vehículo máx. (1=Van,2=Furgón,3=Camión)" in cli else 0
    juntos = ped["ID cliente"].duplicated(keep=False)
    revis = [("ok", f"{len(cli)} clientes con ubicación y horario de recepción"),
             ("ok", f"{len(ped)} pedidos para el {pd.Timestamp(fecha):%d/%m} con peso, volumen y cajas"),
             ("ok", f"{len(motor.vehiculos)} vehículos disponibles"),
             ("ok", "Tiempos de atención y tránsito por hora cargados")]
    if juntos.any():
        revis.append(("aviso", f"{ped[juntos]['ID cliente'].nunique()} cliente(s) con más de un pedido ese día: se entregan juntos"))
    if no_camion:
        revis.append(("aviso", f"{no_camion} clientes no reciben camión: se asignan a furgón o van"))
    sin_coord = ped[~ped["Nodo"].isin(motor.nodos_df["Nodo"])]
    if len(sin_coord):
        revis.append(("error", f"{len(sin_coord)} pedidos sin ubicación"))
    with der:
        st.subheader("Revisión del archivo")
        st.html("".join(f"<div class='aviso'><span class='punto' style='background:{'#2F7D52' if k == 'ok' else '#B86E00' if k == 'aviso' else '#B3261E'}'></span><div>{t}</div></div>" for k, t in revis))

    t1, t2, t3, t4 = st.tabs(["Pedidos del día", "Flota", "Tiempos que usa el plan", "Clientes"])
    with t1:
        dist = st.selectbox("Distrito", ["Todos"] + sorted(ped["Distrito"].unique()))
        vista = ped if dist == "Todos" else ped[ped["Distrito"] == dist]
        tabla = vista[["ID pedido", "ID cliente", "Tipo cliente", "Distrito", "Cajas equivalentes", "Peso (kg)", "Volumen (m³)"]].copy()
        tabla["Recibe"] = [f"{motor.minutos_a_hora(a)} – {motor.minutos_a_hora(b)}" for a, b in zip(vista["Ventana inicio (min)"], vista["Ventana fin (min)"])]
        st.dataframe(tabla, hide_index=True, use_container_width=True)
        st.download_button("Descargar pedidos", tabla.to_csv(index=False).encode("utf-8-sig"), f"pedidos_{fecha}.csv", "text/csv")
    with t2:
        cols = st.columns(len(motor.vehiculos))
        cat_col = "Cat. vehículo máx. (1=Van,2=Furgón,3=Camión)"
        for col, v in zip(cols, motor.vehiculos):
            f = motor.flota_df.set_index("ID").loc[v["id"]]
            no = int((cli[cat_col] < v["categoria"]).sum()) if cat_col in cli else 0
            texto = "Entra a todos los clientes" if no == 0 else f"{no} clientes no lo reciben"
            col.html(f"<div class='tarjeta' style='border-top:5px solid {COLOR.get(v['id'], VINO)}'>{icono(v['tipo'], COLOR.get(v['id'], VINO), 46)}"
                     f"<div style='font:600 17px Space Grotesk,Inter;margin-top:6px'>{v['id']} · {v['tipo']} · {f['Placa']}</div>"
                     f"{num(v['cap_kg'])} kg · {num(v['cap_m3'], 1)} m³<br>{'conductor y ayudante' if int(f['Tripulación (ayudantes)']) else 'solo conductor'}"
                     f"<div class='chico'>{texto}</div></div>")
    with t3:
        r = [(fr[3], f"{fr[2]:.2f} min por km".replace(".", ","), f"{60 / fr[2]:.1f} km/h".replace(".", ",")) for fr in motor.FRANJAS]
        st.markdown("**Tránsito en Lima según la hora** (velocidades promedio de TomTom)")
        st.dataframe(pd.DataFrame(r, columns=["Franja", "Tiempo de manejo", "Velocidad"]), hide_index=True, use_container_width=True)
        p = motor.P
        st.markdown("**Tiempos del proceso**")
        st.dataframe(pd.DataFrame([
            ("Antes de salir (validación, revisión y carga)", f"{motor.T_CARGA:.0f} min"),
            ("Atención a empresas", f"{float(p['TS_B2B']):.0f} min + {float(p['TS_CAJA']):.1f} min por caja".replace(".", ",")),
            ("Atención a delivery", f"{float(p['TS_B2C']):.0f} min + {float(p['TS_CAJA']):.1f} min por caja".replace(".", ",")),
            ("Refrigerio (lunes a viernes)", f"{motor.T_REFRIG:.0f} min entre 12:00 y 15:00"),
            ("Liquidación al volver", f"{motor.T_LIQ:.0f} min"),
            ("Margen para días de más tráfico", f"{(motor.MARGEN - 1) * 100:.0f} %"),
        ], columns=["Etapa", "Tiempo"]), hide_index=True, use_container_width=True)
    with t4:
        st.dataframe(cli[["ID cliente", "Tipo", "Segmento", "Distrito", "Dirección referencial", "Condición de pago"]], hide_index=True, use_container_width=True)


def pagina_ahorro():
    st.title("Ahorro logrado")
    listos = [f for f in fechas if resuelto(f)]
    if not listos:
        st.info("Calcula al menos un día para ver la comparación.")
        return
    filas, horas = [], []
    for f in listos:
        motor.cargar_dia(f)
        sol = st.session_state["soluciones"][f]["rutas"]
        z = motor.indicadores(motor.de_codigos(sol["zonas"]), salida_flexible=False)
        p = motor.indicadores(motor.de_codigos(sol["vns"]), salida_flexible=True)
        filas.append({"Fecha": pd.Timestamp(f).strftime("%d/%m"), "Por zonas (km)": z["Km"], "Plan propuesto (km)": p["Km"],
                      "z": z, "p": p})
        _, res = detalle(f)
        for _, r in res[res["Clientes"] > 0].iterrows():
            horas.append((f, r["Horas"]))
    df = pd.DataFrame(filas)
    Z = {k: sum(x["z"][k] for x in filas) for k in filas[0]["z"]}
    Pp = {k: sum(x["p"][k] for x in filas) for k in filas[0]["p"]}
    ahorro = Z["Km"] - Pp["Km"]
    periodo = f"del {pd.Timestamp(listos[0]):%d/%m} al {pd.Timestamp(listos[-1]):%d/%m}"
    st.caption(f"{len(listos)} días, {periodo}: el plan propuesto frente a repartir por zonas fijas.")
    st.html(f"<div style='background:{OSCURO};border-radius:18px;padding:26px 30px;color:#fff;margin-bottom:14px'>"
            f"<div style='font:600 28px Space Grotesk,Inter;line-height:1.2'>Se recorren {num(ahorro)} km menos"
            f"{' y todas las entregas llegan a tiempo' if Pp['Entregas tarde'] == 0 else ''}</div>"
            f"<div style='color:#E9D9DE;margin-top:8px'>Con los mismos vehículos y el mismo personal: unos {num(ahorro / len(listos) * 26)} km menos al mes.</div></div>")
    a, b, c, d = st.columns(4)
    a.metric("Kilómetros", f"{num(Pp['Km'])} km", f"{(Pp['Km'] - Z['Km']) / Z['Km']:.0%} frente a zonas", delta_color="inverse")
    b.metric("Salidas de vehículos", f"{Pp['Vehículos']:.0f}", f"{Pp['Vehículos'] - Z['Vehículos']:+.0f}", delta_color="inverse")
    c.metric("Entregas a tiempo", f"{1 - Pp['Entregas tarde'] / Pp['Entregas']:.0%}", f"hoy {1 - Z['Entregas tarde'] / Z['Entregas']:.1%}", delta_color="off")
    d.metric("Horas en ruta", f"{num(Pp['Horas de ruta'])} h", f"{num(Pp['Horas de ruta'] - Z['Horas de ruta'])} h", delta_color="inverse")

    st.subheader("Kilómetros por día")
    fig = go.Figure()
    fig.add_bar(x=df["Fecha"], y=df["Por zonas (km)"], name="Por zonas (como hoy)", marker_color="#BDB3AA")
    fig.add_bar(x=df["Fecha"], y=df["Plan propuesto (km)"], name="Plan propuesto", marker_color=VINO,
                text=[f"−{(a - b) / a:.0%}" for a, b in zip(df["Por zonas (km)"], df["Plan propuesto (km)"])], textposition="outside")
    fig.update_layout(barmode="group", height=360, margin=dict(l=0, r=0, t=10, b=0), yaxis_title="km", legend=dict(orientation="h", y=1.1),
                      plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

    izq, der = st.columns([3, 2])
    with izq:
        st.subheader("Antes y después")
        st.dataframe(pd.DataFrame([
            ("Kilómetros recorridos", f"{num(Z['Km'])} km", f"{num(Pp['Km'])} km"),
            ("Salidas de vehículos", f"{Z['Vehículos']:.0f}", f"{Pp['Vehículos']:.0f}"),
            ("Entregas fuera de horario", f"{Z['Entregas tarde']:.0f}", f"{Pp['Entregas tarde']:.0f}"),
            ("Rutas que terminan después de la hora", f"{Z['Rutas fuera de jornada']:.0f}", f"{Pp['Rutas fuera de jornada']:.0f}"),
            ("Horas en ruta", f"{num(Z['Horas de ruta'])} h", f"{num(Pp['Horas de ruta'])} h"),
        ], columns=["En el periodo", "Por zonas", "Plan propuesto"]), hide_index=True, use_container_width=True)
    with der:
        st.subheader("Horas por tripulación")
        st.caption("Rotando vehículos: cada día la ruta más larga va a quien tiene menos horas en la semana.")
        acum, tabla = {}, {}
        for f in listos:
            sem = pd.Timestamp(f).isocalendar().week
            base = 6.5 if pd.Timestamp(f).dayofweek == 5 else motor.H_ORDINARIA
            rutas = sorted([h for ff, h in horas if ff == f], reverse=True)
            libres = list(range(motor.NUM_VEHICULOS))
            asign = {}
            for h in rutas:
                t = min(libres, key=lambda x: acum.get((sem, x), 0.0)); libres.remove(t); asign[t] = h
            for t in range(motor.NUM_VEHICULOS):
                acum[(sem, t)] = acum.get((sem, t), 0.0) + max(asign.get(t, 0.0), base)
        semanas = sorted({s for s, _ in acum})
        st.dataframe(pd.DataFrame([[f"Tripulación {t + 1}"] + [f"{acum[(s, t)]:.1f} h".replace(".", ",") for s in semanas] for t in range(motor.NUM_VEHICULOS)],
                                  columns=["Equipo"] + [f"Semana {i + 1}" for i in range(len(semanas))]), hide_index=True, use_container_width=True)


def pagina_como():
    st.title("Cómo se calcula")
    st.caption("Lo que hace el planificador al presionar «Recalcular rutas», en tres pasos y en segundos.")
    c = st.columns(3)
    for col, (n, t, x) in zip(c, [
        ("1", "Arma una primera ruta", "Junta en un mismo viaje a los clientes que quedan cerca entre sí, siempre que la carga quepa y se llegue a tiempo."),
        ("2", "La mejora", "Prueba cambiar paradas de orden o pasarlas a otro vehículo. Se queda con cada cambio que acorta el recorrido sin romper ninguna regla."),
        ("3", "Busca una ruta todavía mejor", "Mueve varias paradas a la vez para salir de una ruta que ya no mejora con cambios pequeños, y vuelve a mejorarla. Lo repite 5 veces y se queda con la mejor.")]):
        col.html(f"<div class='tarjeta'><div style='width:38px;height:38px;border-radius:50%;background:{VINO};color:#fff;display:flex;align-items:center;justify-content:center;font:600 19px Space Grotesk'>{n}</div>"
                 f"<div style='font:600 18px Space Grotesk,Inter;margin:10px 0 6px'>{t}</div>{x}</div>")
    izq, der = st.columns(2)
    with izq:
        st.subheader("Lo que siempre respeta")
        st.markdown("\n".join(f"- {x}" for x in [
            "No pasa la capacidad de cada vehículo, en kilos ni en volumen.",
            "No manda un vehículo a un cliente donde no entra (calles angostas o sin estacionamiento).",
            "Llega a cada cliente dentro de su horario de recepción.",
            "La tripulación vuelve y liquida hasta las 18:00 (sábado 14:00).",
            "Incluye el refrigerio de 45 minutos entre las 12:00 y las 15:00.",
            "Cada vehículo hace un solo viaje al día."]))
        st.markdown("Entre todas las rutas que cumplen estas reglas, elige la que recorre **menos kilómetros**.")
    with der:
        st.subheader("El tráfico de Lima según la hora")
        r = [(fr[3], f"{fr[2]:.1f} min por km".replace(".", ","), f"{60 / fr[2]:.1f} km/h".replace(".", ",")) for fr in motor.FRANJAS]
        st.dataframe(pd.DataFrame(r, columns=["Hora", "Tiempo de manejo", "Velocidad"]), hide_index=True, use_container_width=True)
        st.markdown(f"Velocidades promedio medidas en Lima por TomTom. Al planificar se suma un **margen de {(motor.MARGEN - 1) * 100:.0f} %** "
                    "para los días de más tráfico: así las rutas se cumplen al menos 8 de cada 10 días.")
    st.subheader("¿Cambió algo?")
    st.markdown("Si llega un pedido nuevo, un vehículo no está disponible o cambia el horario de un cliente, actualiza el Excel, "
                "súbelo en **Datos del día** y presiona **Recalcular rutas**. Los tiempos y velocidades se ajustan en la hoja **Tiempos_Proceso**.")


{"Resumen del día": pagina_resumen, "Mapa de rutas": pagina_mapa, "Hojas de ruta": pagina_hojas, "Todos los días": pagina_todos,
 "Datos del día": pagina_datos, "Ahorro logrado": pagina_ahorro, "Cómo se calcula": pagina_como}[pagina]()
