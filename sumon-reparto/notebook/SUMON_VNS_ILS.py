# %% [markdown]
# # Asignación de pedidos y secuencia de reparto con VNS-ILS en SUMON SRL
# **Distribuidora de vinos y licores – Lima** · Curso: Heurísticas y Metaheurísticas (UNMSM) · Grupo 6
#
# **Objetivo:** minimizar la distancia total recorrida en la distribución diaria, mediante la asignación de pedidos a vehículos y la secuencia de reparto, cumpliendo la capacidad de los vehículos, el horario de recepción de los clientes y la jornada laboral.
#
# **Requisito:** el archivo `SUMON_BD_VNS-ILS.xlsx` debe estar en la misma carpeta que este notebook (en Google Colab: súbelo con el ícono de carpeta de la izquierda).

# %%
#ASIGNACIÓN DE PEDIDOS Y SECUENCIA DE REPARTO – SUMON SRL – VNS + ILS (ILS-VND)

import random
import math
import copy
import time

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

from functools import lru_cache
from scipy.optimize import linear_sum_assignment

pd.set_option("display.width", 200)
pd.set_option("display.max_columns", 30)

# %%
# ================================================================
# DATOS DEL PROBLEMA
# ================================================================

ARCHIVO_BD = "../datos/SUMON_BD_VNS-ILS.xlsx"

# Parámetros generales (hoja "Parametros")
tabla_parametros = pd.read_excel(ARCHIVO_BD, "Parametros", header=2, usecols="A:C", nrows=21)
P = dict(zip(tabla_parametros["Clave"], tabla_parametros["Valor"]))

HORA_SALIDA = int(P["H_INI"])        # 480  = 08:00 (salida del almacén, tras 30 min de carga)
HORA_FIN_JORNADA = int(P["H_FIN"])   # 1080 = 18:00 (fin de jornada, liquidación incluida)
F_TORTUOSIDAD = float(P["F_TORT"])   # distancia por calle / línea recta
R_TIERRA = float(P["R_TIERRA"])      # km

# Tiempos del proceso (hoja "Tiempos_Proceso")
tp = pd.read_excel(ARCHIVO_BD, "Tiempos_Proceso", header=None)
FRANJAS = [(int(tp.iat[f, 1]), int(tp.iat[f, 2]), float(tp.iat[f, 6]), tp.iat[f, 0]) for f in (5, 6, 7)]
#           (desde, hasta, ritmo en min/km, nombre)
T_CARGA = float(tp.iat[19, 3])       # 30 min en almacén antes de salir
T_REFRIG = float(tp.iat[34, 1])      # 45 min de refrigerio
H_REFRIG = float(tp.iat[35, 1])      # desde las 12:00
T_LIQ = float(tp.iat[36, 1])         # 15 min de liquidación al volver
LLEGADA_MAX = HORA_FIN_JORNADA - T_LIQ   # 17:45
# Jornada por tipo de día (lunes a viernes / sábado)
JORNADA = {
    "semana": {"fin": float(tp.iat[45, 3]), "refrigerio": bool(tp.iat[45, 5])},   # 18:00, con refrigerio
    "sabado": {"fin": float(tp.iat[46, 3]), "refrigerio": bool(tp.iat[46, 5])},   # 14:00, sin refrigerio
}
HORA_INGRESO = float(tp.iat[45, 1])      # 07:30
# Variación del tránsito entre días: factor de velocidad triangular(mín.; 1; máx.)
FACTOR_MIN, FACTOR_MAX = float(tp.iat[57, 1]), float(tp.iat[58, 1])   # 0,767 y 1,233
MARGEN = float(tp.iat[60, 1])            # 1,094: se planifica con el día del percentil 20 de velocidad
H_ORDINARIA = float(tp.iat[51, 1])       # 8 h diarias
H_SEMANAL = float(tp.iat[52, 1])         # 48 h semanales

# Flota (hoja "Flota")
# Cada vehículo: ID, tipo, modelo referencial, carga útil (kg), volumen útil (m³)
CATEGORIA = {"Van": 1, "Furgón": 2, "Camión": 3}
flota_df = pd.read_excel(ARCHIVO_BD, "Flota", header=2, nrows=4)
vehiculos = []
for _, v in flota_df.iterrows():
    vehiculos.append({
        "id": v["ID"],
        "tipo": v["Tipo"],
        "modelo": v["Modelo referencial"],
        "cap_kg": float(v["Carga útil (kg)"]),
        "cap_m3": float(v["Volumen útil (m³)"]),
        "categoria": CATEGORIA[v["Tipo"]],
    })
NUM_VEHICULOS = len(vehiculos)

# Clientes, pedidos y nodos
clientes_df = pd.read_excel(ARCHIVO_BD, "Clientes", header=2)
pedidos_df = pd.read_excel(ARCHIVO_BD, "Pedidos", header=2)
pedidos_df["Fecha entrega"] = pd.to_datetime(pedidos_df["Fecha entrega"]).dt.date
nodos_df = pd.read_excel(ARCHIVO_BD, "Nodos", header=2)

codigo_nodo = dict(zip(nodos_df["Nodo"], nodos_df["Código"]))       # 0 -> DEP, 1 -> C001, ...
distrito_nodo = dict(zip(nodos_df["Nodo"], nodos_df["Distrito"]))
tipo_cliente = dict(zip(clientes_df["Nodo"], clientes_df["Tipo"]))
tiempo_fijo = dict(zip(clientes_df["Nodo"], clientes_df["Tiempo servicio fijo (min)"]))   # 10 B2B / 5 B2C
fechas = sorted(pedidos_df["Fecha entrega"].unique())

print("=" * 75)
print("DATOS DEL PROBLEMA")
print("=" * 75)
print(f"Clientes en la cartera   : {len(clientes_df)} en {clientes_df['Distrito'].nunique()} distritos")
print(f"Días de reparto          : {len(fechas)} ({fechas[0]:%d/%m} al {fechas[-1]:%d/%m/%Y})")
print(f"Pedidos en total         : {len(pedidos_df)}")
print(f"Vehículos                : {NUM_VEHICULOS} (" + ", ".join(f"{v['id']} {v['tipo']} {v['cap_kg']:.0f} kg" for v in vehiculos) + ")")
print(f"Jornada                  : ingreso 07:30, carga {T_CARGA:.0f} min, salida {HORA_SALIDA//60:02d}:00, "
      f"llegada máx. {int(LLEGADA_MAX)//60:02d}:{int(LLEGADA_MAX)%60:02d}, liquidación {T_LIQ:.0f} min, fin {HORA_FIN_JORNADA//60:02d}:00")
print(f"Refrigerio               : {T_REFRIG:.0f} min desde las {int(H_REFRIG)//60:02d}:00 (lunes a viernes)")
print(f"Sábado                   : fin de jornada {int(JORNADA['sabado']['fin'])//60:02d}:00, sin refrigerio en ruta")
for desde, hasta, ritmo, nombre in FRANJAS:
    print(f"  {nombre:<30}: {ritmo:.3f} min/km  (≈ {60/ritmo:.1f} km/h)")
print(f"Margen de tránsito       : los tiempos de viaje se planifican × {MARGEN:.3f} (confiabilidad 80 %)")
print(f"Factor de tortuosidad    : {F_TORTUOSIDAD}")
print()
print("Objetivo: minimizar la distancia total recorrida (km)")

# %%
# TABLA DE LA FLOTA
flota_df[["ID", "Tipo", "Modelo referencial", "Carga útil (kg)", "Volumen útil (m³)"]]

# %%
# ================================================================
# MATRIZ DE DISTANCIAS Y DE TIEMPOS
# ================================================================
# d_ij = F · Haversine(i, j)      (km)
# t_ij(h) = d_ij · ritmo de la franja h   (minutos; ritmo en min/km)

lat = np.radians(nodos_df["Latitud"].to_numpy())
lon = np.radians(nodos_df["Longitud"].to_numpy())

dlat = lat[:, None] - lat[None, :]
dlon = lon[:, None] - lon[None, :]
h = np.sin(dlat / 2) ** 2 + np.cos(lat[:, None]) * np.cos(lat[None, :]) * np.sin(dlon / 2) ** 2

D = np.round(2 * R_TIERRA * np.arcsin(np.sqrt(h)) * F_TORTUOSIDAD, 3)   # km


def tiempo_viaje(i, j, hora, factor=1.0):
    """
    Minutos para ir de i a j saliendo a la hora 'hora'.
    Cada franja tiene su ritmo (min/km). Si el tramo cruza el cambio de franja,
    lo recorrido antes usa el ritmo anterior y el resto el nuevo (Ichoua et al., 2003).
    """
    km, t = D[i, j], hora
    for desde, hasta, ritmo, _ in FRANJAS:
        ritmo *= factor
        if t >= hasta:
            continue
        km_posibles = (hasta - t) / ritmo
        if km <= km_posibles:
            return t + km * ritmo - hora
        km -= km_posibles
        t = hasta
    return t + km * FRANJAS[-1][2] * factor - hora


# Comprobación con la matriz calculada en el Excel
D_excel = pd.read_excel(ARCHIVO_BD, "Matriz_Distancias", header=3).iloc[:len(D), 4:4 + len(D)].to_numpy(dtype=float)

print("=" * 75)
print("MATRIZ DE DISTANCIAS")
print("=" * 75)
print(f"Nodos                      : {len(D)} (almacén + {len(D) - 1} clientes)")
print(f"Distancia media entre nodos: {D[np.triu_indices(len(D), 1)].mean():.2f} km")
print(f"Distancia media al almacén : {D[0, 1:].mean():.2f} km (máx. {D[0, 1:].max():.2f} km)")
print(f"Diferencia con el Excel    : {np.abs(D - D_excel).max():.4f} km")
print()
print("Tiempo de viaje almacén → nodo más lejano según la hora de salida:")
lejos = int(D[0].argmax())
for h in (480, 720, 1020):
    print(f"  saliendo a las {h//60:02d}:00 : {tiempo_viaje(0, lejos, h):5.1f} min para {D[0, lejos]:.2f} km")

# %%
# ================================================================
# MODELO MATEMÁTICO - RESUMEN COMPUTACIONAL
# ================================================================

print("""
MODELO MATEMÁTICO  (VRP con flota heterogénea y ventanas de tiempo - HFVRPTW)

Conjuntos e índices:
    N        = clientes con pedido en el día;  V = N ∪ {0}  (0 = almacén)
    K        = vehículos (V1 camión, V2 y V3 furgones, V4 van)
    i, j     = nodos;  k = vehículo

Parámetros:
    d_ij, t_ij  = distancia (km) y tiempo de viaje (min)
    q_i, w_i    = peso (kg) y volumen (m³) del pedido
    s_i         = tiempo de servicio en el cliente (min)
    [a_i, b_i]  = horario de recepción del cliente
    Q_k, W_k    = capacidad del vehículo en kg y m³
    e_ik        = 1 si el cliente i admite el vehículo k
    H_0, H_f    = salida (08:00) y fin de la jornada (18:00)

Variables:
    x_ijk    = 1 si el vehículo k va directamente de i a j
    T_ik     = hora de inicio del servicio en i con el vehículo k

Función objetivo:

                    MINIMIZAR  Z = Σ_k Σ_i Σ_j d_ij · x_ijk

sujeto a:

    Cada cliente se visita una sola vez.
    Conservación de flujo: el vehículo que llega a un cliente sale de él.
    Cada vehículo hace como máximo un viaje (sale y vuelve al almacén).
    Σ q_i ≤ Q_k   y   Σ w_i ≤ W_k          (capacidad en peso y volumen)
    Solo se envía a i un vehículo que admite (e_ik = 1).
    T_jk ≥ T_ik + s_i + t_ij  si k va de i a j   (secuencia; elimina subtours)
    a_i ≤ T_ik ≤ b_i                         (horario de recepción; si llega antes, espera)
    T_ik + s_i + t_i0 + T_LIQ ≤ H_f         (jornada laboral: volver y liquidar antes de las 18:00)
    t_ij depende de la franja horaria; refrigerio de 45 min a partir de las 13:00

Para VNS/ILS se utiliza una representación por rutas:
    [[clientes del V1], [clientes del V2], [clientes del V3], [clientes del V4]]
Cada lista es el orden de visita; una lista vacía significa que el vehículo no sale.
""")

# %%
# ================================================================
# PEDIDOS DEL DÍA (una instancia por fecha)
# ================================================================

def cargar_dia(fecha):
    """Prepara los datos del día y limpia la memoria de rutas evaluadas."""
    global DIA
    ped = pedidos_df[pedidos_df["Fecha entrega"] == pd.Timestamp(fecha).date()]
    # Si un cliente tiene dos pedidos el mismo día, se entregan juntos en una sola parada:
    # se suman peso, volumen y descarga; el tiempo fijo de la parada se cuenta una vez.
    fijo = ped["Nodo"].map(tiempo_fijo)
    ped = (ped.assign(s_var=ped["Tiempo de servicio (min)"] - fijo, fijo=fijo)
              .groupby("Nodo", sort=False)
              .agg({"ID pedido": " + ".join, "Peso (kg)": "sum", "Volumen (m³)": "sum", "s_var": "sum", "fijo": "first",
                    "Ventana inicio (min)": "first", "Ventana fin (min)": "first", "Cat. vehículo máx.": "first"})
              .reset_index())
    ped["Tiempo de servicio (min)"] = ped["fijo"] + ped["s_var"]
    sabado = pd.Timestamp(fecha).dayofweek == 5
    jor = JORNADA["sabado" if sabado else "semana"]
    DIA = {
        "fecha": pd.Timestamp(fecha).date(),
        "llegada_max": jor["fin"] - T_LIQ,          # 17:45 (L–V) o 13:45 (sábado)
        "fin": jor["fin"],
        "refrigerio": jor["refrigerio"],
        "clientes": ped["Nodo"].tolist(),
        "pedido": dict(zip(ped["Nodo"], ped["ID pedido"])),
        "q": dict(zip(ped["Nodo"], ped["Peso (kg)"])),
        "w": dict(zip(ped["Nodo"], ped["Volumen (m³)"])),
        "s": dict(zip(ped["Nodo"], ped["Tiempo de servicio (min)"])),
        "a": dict(zip(ped["Nodo"], ped["Ventana inicio (min)"])),
        "b": dict(zip(ped["Nodo"], ped["Ventana fin (min)"])),
        "vmax": dict(zip(ped["Nodo"], ped["Cat. vehículo máx."])),
    }
    evaluar_ruta.cache_clear()
    programar.cache_clear()
    return DIA


def minutos_a_hora(m):
    m = int(round(m))
    return f"{m // 60:02d}:{m % 60:02d}"


FECHA = "2026-11-13"      # día a resolver (cambiar para ver otro día)

# %%
# ================================================================
# FUNCIÓN OBJETIVO
# ================================================================

@lru_cache(maxsize=500_000)
def programar(ruta, salida=None, factor=1.0):
    """
    Horario de una ruta (no depende del vehículo).
    Devuelve (paradas, llegada_almacen, factible); cada parada es
    (cliente, llegada, inicio, fin, refrigerio) en minutos.
      - Sale del almacén a las 08:00, después de 30 min de carga.
      - Si llega antes del horario de recepción, espera.
      - Refrigerio de 45 min (lunes a viernes) entre las 12:00 y las 15:00, en la parada que
        mejor acomode a la ruta (si hay que esperar al cliente, se almuerza mientras tanto),
        o al volver al almacén.
      - Debe llegar al almacén hasta las 17:45 para liquidar hasta las 18:00.
    """
    hora = HORA_SALIDA if salida is None else salida
    def recorrer(lugar_refrigerio):
        """Recorre la ruta tomando el refrigerio al llegar a la parada 'lugar_refrigerio' (o None)."""
        paradas, anterior, factible, t = [], 0, True, hora
        for pos, i in enumerate(ruta):
            llegada = t + tiempo_viaje(anterior, i, t, factor)
            refrigerio = pos == lugar_refrigerio
            # si hay que esperar al cliente, el refrigerio se toma durante la espera
            inicio = max((max(llegada, H_REFRIG) + T_REFRIG) if refrigerio else llegada, DIA["a"][i])
            if inicio > DIA["b"][i] + 1e-9:
                factible = False
            t = inicio + DIA["s"][i]
            paradas.append((i, llegada, inicio, t, refrigerio))
            anterior = i
        regreso = t + tiempo_viaje(anterior, 0, t, factor)
        pendiente = T_REFRIG if (DIA["refrigerio"] and lugar_refrigerio is None and regreso > H_REFRIG) else 0.0
        if regreso + pendiente > DIA["llegada_max"] + 1e-9:
            factible = False
        if pendiente and regreso > H_REFRIG + 180:           # nadie almuerza después de las 15:00
            factible = False
        return paradas, regreso, factible, regreso + pendiente

    base = recorrer(None)
    if not DIA["refrigerio"]:                                # sábado: jornada corrida, sin refrigerio en ruta
        return base[:3]
    # La tripulación almuerza en la parada (entre las 12:00 y las 15:00) que mejor le acomoda:
    # la que mantiene la ruta factible y la hace volver más temprano.
    # (en la parada se puede almorzar si la tripulación está ahí desde las 12:00, aunque haya llegado antes)
    candidatas = [base] + [recorrer(p) for p, parada in enumerate(base[0])
                           if parada[2] >= H_REFRIG and max(parada[1], H_REFRIG) <= H_REFRIG + 180]
    mejor = min(candidatas, key=lambda c: (not c[2], c[3]))
    paradas, regreso, factible = mejor[:3]
    return paradas, regreso, factible


def hora_salida(ruta):
    """
    Hora de salida más tardía que no cambia la factibilidad: en lugar de esperar
    en el primer cliente a que abra, el vehículo sale más tarde del almacén.
    (No cambia la distancia; solo ordena el horario de la tripulación.)
    """
    ruta = tuple(ruta)
    paradas, _, ok = programar(ruta, None, MARGEN)
    if not ok or not paradas:
        return HORA_SALIDA
    lo, hi = 0, int(paradas[0][2] - paradas[0][1])
    while lo < hi:                                   # búsqueda binaria del mayor retraso factible
        m = (lo + hi + 1) // 2
        if programar(ruta, HORA_SALIDA + m, MARGEN)[2]:
            lo = m
        else:
            hi = m - 1
    return HORA_SALIDA + lo


@lru_cache(maxsize=500_000)
def evaluar_ruta(k, ruta):
    """
    Distancia (km) de la ruta del vehículo k y si es factible.
    Revisa: capacidad (kg y m³), acceso del vehículo, horario de
    recepción de cada cliente y retorno antes del fin de la jornada.
    """
    if not ruta:
        return 0.0, True
    v = vehiculos[k]
    factible = (sum(DIA["q"][i] for i in ruta) <= v["cap_kg"] + 1e-9 and
                sum(DIA["w"][i] for i in ruta) <= v["cap_m3"] + 1e-9 and
                all(DIA["vmax"][i] >= v["categoria"] for i in ruta))
    km = D[0, ruta[0]] + sum(D[ruta[p], ruta[p + 1]] for p in range(len(ruta) - 1)) + D[ruta[-1], 0]
    factible = factible and programar(ruta, None, MARGEN)[2]   # horario y jornada, con margen de tránsito
    return km, factible


def costo(solucion):
    """
    Costo lexicográfico:
        1. menor distancia total (km)  -> función objetivo
        2. menor número de vehículos   -> desempate
    Devuelve (inf, inf) si alguna ruta no es factible.
    """
    km_total, usados = 0.0, 0
    for k, ruta in enumerate(solucion):
        km, ok = evaluar_ruta(k, tuple(ruta))
        if not ok:
            return (math.inf, math.inf)
        km_total += km
        usados += 1 if ruta else 0
    return (round(km_total, 6), usados)


def es_mejor(s1, s2):
    """Determina si s1 es mejor que s2."""
    return costo(s1) < costo(s2)


def verificar(solucion):
    """Cada cliente del día aparece exactamente una vez y todas las rutas son factibles."""
    visitados = [i for r in solucion for i in r]
    return sorted(visitados) == sorted(DIA["clientes"]) and costo(solucion)[0] < math.inf


def evaluar(solucion):
    """
    Devuelve:
        horario   (tabla con la hoja de ruta de cada vehículo)
        distancia total (km)
        vehículos usados
    """
    filas = []
    for k, ruta in enumerate(solucion):
        if not ruta:
            continue
        salida = hora_salida(ruta)
        paradas, regreso, _ = programar(tuple(ruta), salida)
        anterior, carga = 0, 0.0
        filas.append({"Vehículo": vehiculos[k]["id"], "Orden": 0, "Cliente": "Almacén", "Tipo": "",
                      "Distrito": "San Luis", "Pedido": "", "Llegada": "07:30", "Espera (min)": salida - HORA_SALIDA,
                      "Ventana": "carga", "Fin servicio": minutos_a_hora(salida), "Refrigerio": "",
                      "Kg": 0, "Km tramo": 0})
        for orden, (i, llegada, inicio, fin, refrigerio) in enumerate(paradas, start=1):
            carga += DIA["q"][i]
            filas.append({
                "Vehículo": vehiculos[k]["id"], "Orden": orden, "Cliente": codigo_nodo[i],
                "Tipo": tipo_cliente.get(i, ""), "Distrito": distrito_nodo[i], "Pedido": DIA["pedido"][i],
                "Llegada": minutos_a_hora(llegada), "Espera (min)": round(inicio - llegada, 1),
                "Ventana": f"{minutos_a_hora(DIA['a'][i])}-{minutos_a_hora(DIA['b'][i])}",
                "Fin servicio": minutos_a_hora(fin), "Refrigerio": "45 min" if refrigerio else "",
                "Kg": round(DIA["q"][i], 1), "Km tramo": round(D[anterior, i], 2),
            })
            anterior = i
        filas.append({"Vehículo": vehiculos[k]["id"], "Orden": len(ruta) + 1, "Cliente": "Almacén",
                      "Tipo": "", "Distrito": "San Luis", "Pedido": "",
                      "Llegada": minutos_a_hora(regreso), "Espera (min)": 0, "Ventana": "liquidación",
                      "Fin servicio": minutos_a_hora(regreso + T_LIQ + T_REFRIG * almuerzo_al_volver(paradas, regreso)),
                      "Refrigerio": "45 min" if almuerzo_al_volver(paradas, regreso) else "",
                      "Kg": round(carga, 1), "Km tramo": round(D[anterior, 0], 2)})
    km, usados = costo(solucion)
    return pd.DataFrame(filas), km, usados


def almuerzo_al_volver(paradas, regreso):
    """True si la tripulación no almorzó en ruta y vuelve después de las 12:00 (almuerza en el almacén)."""
    return DIA["refrigerio"] and not any(p[4] for p in paradas) and regreso > H_REFRIG


def horas_trabajo(ruta):
    """Horas de la tripulación: de 07:30 al fin de la liquidación, sin el refrigerio."""
    salida = hora_salida(ruta)
    paradas, regreso, _ = programar(tuple(ruta), salida)
    refrigerio = T_REFRIG if (any(p[4] for p in paradas) or (DIA["refrigerio"] and regreso > H_REFRIG)) else 0.0
    horas = (regreso + T_LIQ - HORA_INGRESO - refrigerio) / 60
    return horas, max(0.0, horas - H_ORDINARIA)


def resumen_rutas(solucion):
    """Una fila por vehículo: clientes, carga, distancia y hora de regreso."""
    filas = []
    for k, ruta in enumerate(solucion):
        if not ruta:
            continue
        v = vehiculos[k]
        km, _ = evaluar_ruta(k, tuple(ruta))
        salida = hora_salida(ruta)
        paradas, regreso, _ = programar(tuple(ruta), salida)
        carga = sum(DIA["q"][i] for i in ruta)
        filas.append({"Vehículo": f"{v['id']} {v['tipo']}", "Clientes": len(ruta),
                      "Carga (kg)": round(carga), "Uso capacidad": f"{carga / v['cap_kg']:.0%}",
                      "Distancia (km)": round(km, 2), "Salida": minutos_a_hora(salida), "Regreso": minutos_a_hora(regreso),
                      "Fin jornada": minutos_a_hora(regreso + T_LIQ + T_REFRIG * almuerzo_al_volver(paradas, regreso)),
                      "Horas": round(horas_trabajo(ruta)[0], 2), "Horas extra": round(horas_trabajo(ruta)[1], 2),
                      "Ruta": "0 → " + " → ".join(codigo_nodo[i] for i in ruta) + " → 0"})
    return pd.DataFrame(filas)

# %%
# ================================================================
# SOLUCIÓN INICIAL: CLARKE Y WRIGHT (ahorros)
# ================================================================
# Ahorro de atender i y j seguidos:  s_ij = d_i0 + d_0j − γ·d_ij
# γ = 1 es la versión clásica; se prueban γ = 0,1 ... 2,0 (Golden et al., 1977)

def vehiculos_posibles(ruta):
    """Vehículos que pueden hacer la ruta (sin mirar si ya están ocupados)."""
    return [k for k in range(NUM_VEHICULOS) if evaluar_ruta(k, tuple(ruta))[1]]


def asignables(rutas):
    """¿Se puede dar un vehículo distinto a cada ruta? (emparejamiento)"""
    if len(rutas) > NUM_VEHICULOS:
        return False
    opciones = [vehiculos_posibles(r) for r in rutas]
    if any(not o for o in opciones):
        return False
    asignado = {}
    def intentar(i, vistos):
        for k in opciones[i]:
            if k not in vistos:
                vistos.add(k)
                if k not in asignado or intentar(asignado[k], vistos):
                    asignado[k] = i
                    return True
        return False
    return all(intentar(i, set()) for i in range(len(rutas)))


def rutas_grandes(rutas):
    """Rutas que no caben en el vehículo más pequeño (compiten por los grandes)."""
    cap_min = min(v["cap_kg"] for v in vehiculos)
    vol_min = min(v["cap_m3"] for v in vehiculos)
    return [r for r in rutas if sum(DIA["q"][i] for i in r) > cap_min or sum(DIA["w"][i] for i in r) > vol_min]


def horario_ok(ruta):
    """El horario no depende del vehículo: se revisa con el más grande sin límite de acceso."""
    return programar(tuple(ruta), None, MARGEN)[2]


def km_ruta(ruta):
    return evaluar_ruta(0, tuple(ruta))[0]


def asignar_vehiculos(rutas):
    """Cada ruta recibe un vehículo distinto; los grandes van a las rutas más cargadas."""
    C = np.full((len(rutas), NUM_VEHICULOS), 1e6)
    for r, ruta in enumerate(rutas):
        for k in vehiculos_posibles(ruta):
            C[r, k] = vehiculos[k]["cap_kg"] - sum(DIA["q"][i] for i in ruta)
    fil, col = linear_sum_assignment(C)
    if any(C[r, k] >= 1e6 for r, k in zip(fil, col)):
        return None
    solucion = [[] for _ in range(NUM_VEHICULOS)]
    for r, k in zip(fil, col):
        solucion[k] = list(rutas[r])
    return solucion


def insertar_cliente(cliente, rutas):
    """Inserta un cliente en la posición factible más barata (manteniendo las rutas asignables)."""
    mejor = None
    for a, r in enumerate(rutas):
        base = km_ruta(r)
        for p in range(len(r) + 1):
            nueva = r[:p] + [cliente] + r[p:]
            if not vehiculos_posibles(nueva) or not horario_ok(nueva):
                continue
            aumento = km_ruta(nueva) - base
            if mejor is None or aumento < mejor[0]:
                prueba = rutas[:a] + [nueva] + rutas[a + 1:]
                if asignables(prueba):
                    mejor = (aumento, a, nueva)
    if mejor is None:
        return None
    return rutas[:mejor[1]] + [mejor[2]] + rutas[mejor[1] + 1:]


def reparar(rutas):
    """Si sobran rutas o no se les puede dar vehículo, deshace la ruta más barata y reinserta sus clientes."""
    while len(rutas) > NUM_VEHICULOS or not asignables(rutas):
        mejor = None
        for a in range(len(rutas)):
            resto = [list(r) for t, r in enumerate(rutas) if t != a]
            for c in sorted(rutas[a], key=lambda i: DIA["b"][i] - DIA["a"][i]):
                resto = insertar_cliente(c, resto)
                if resto is None:
                    break
            if resto is not None:
                z = sum(km_ruta(r) for r in resto)
                if mejor is None or z < mejor[0]:
                    mejor = (z, resto)
        if mejor is None:
            return None
        rutas = mejor[1]
    return rutas


def clarke_wright(gamma=1.0):
    """Algoritmo de ahorros en paralelo, adaptado a las restricciones de SUMON."""
    clientes = DIA["clientes"]
    rutas = {i: [i] for i in clientes}          # una ruta por cliente
    donde = {i: i for i in clientes}
    ahorros = sorted(((D[i, 0] + D[0, j] - gamma * D[i, j], i, j)
                      for a, i in enumerate(clientes) for j in clientes[a + 1:]), reverse=True)
    for s, i, j in ahorros:
        if s <= 0:
            break
        ri, rj = donde[i], donde[j]
        if ri == rj:
            continue
        A, B = rutas[ri], rutas[rj]
        opciones = []
        if A[-1] == i and B[0] == j: opciones.append(A + B)
        if B[-1] == j and A[0] == i: opciones.append(B + A)
        if A[0] == i and B[0] == j:  opciones.append(A[::-1] + B)
        if A[-1] == i and B[-1] == j: opciones.append(A + B[::-1])
        candidatas = []
        for nueva in opciones:
            if not vehiculos_posibles(nueva) or not horario_ok(nueva):
                continue
            otras = [r for key, r in rutas.items() if key not in (ri, rj)]
            if asignables(rutas_grandes(otras + [nueva])):
                candidatas.append((km_ruta(nueva), nueva))
        if candidatas:
            nueva = min(candidatas)[1]
            rutas[ri] = nueva
            del rutas[rj]
            for c in nueva:
                donde[c] = ri
    lista = list(rutas.values())
    if len(lista) > NUM_VEHICULOS or not asignables(lista):
        lista = reparar(lista)
    return asignar_vehiculos(lista) if lista is not None else None


def solucion_inicial():
    """Mejor solución de Clarke y Wright entre γ = 0,1; 0,2; ...; 2,0."""
    mejor, gamma_mejor = None, None
    for gamma in np.round(np.arange(0.1, 2.01, 0.1), 1):
        s = clarke_wright(gamma)
        if s is not None and verificar(s) and (mejor is None or es_mejor(s, mejor)):
            mejor, gamma_mejor = s, float(gamma)
    return mejor, gamma_mejor


cargar_dia(FECHA)
inicio_tiempo = time.time()
sol_inicial, gamma_inicial = solucion_inicial()
tiempo_inicial = time.time() - inicio_tiempo
km_inicial, veh_inicial = costo(sol_inicial)

print("=" * 75)
print(f"SOLUCIÓN INICIAL – CLARKE Y WRIGHT – {DIA['fecha']:%d/%m/%Y} ({len(DIA['clientes'])} clientes)")
print("=" * 75)
print(f"Mejor γ           : {gamma_inicial}")
print(f"Distancia total   : {km_inicial:.2f} km")
print(f"Vehículos usados  : {veh_inicial}")
print(f"Tiempo de cálculo : {tiempo_inicial:.2f} segundos")
print()
print(resumen_rutas(sol_inicial).to_string(index=False))

# %%
# ================================================================
# VECINDAD 1: REUBICAR (relocate)
# ================================================================
# Saca un cliente y lo inserta en otra posición, de su ruta o de otra.
# Solo genera vecinos factibles.

def vecindad_reubicar(solucion):

    for a, ruta_a in enumerate(solucion):

        for p, cliente in enumerate(ruta_a):

            sin_cliente = ruta_a[:p] + ruta_a[p + 1:]

            for b, ruta_b in enumerate(solucion):

                base = sin_cliente if a == b else ruta_b

                for pos in range(len(base) + 1):

                    if a == b and pos == p:
                        continue

                    nueva_b = base[:pos] + [cliente] + base[pos:]

                    if not evaluar_ruta(b, tuple(nueva_b))[1]:
                        continue

                    nueva = [list(r) for r in solucion]

                    if a == b:
                        nueva[a] = nueva_b
                    else:
                        nueva[a] = sin_cliente
                        nueva[b] = nueva_b

                    yield nueva

# %%
# ================================================================
# VECINDAD 2: INTERCAMBIAR (swap)
# ================================================================
# Intercambia dos clientes, de la misma ruta o de rutas distintas.

def vecindad_intercambiar(solucion):

    m = len(solucion)

    for a in range(m):

        for b in range(a, m):

            for p in range(len(solucion[a])):

                for q in range(len(solucion[b])):

                    if a == b and q <= p:
                        continue

                    nueva = [list(r) for r in solucion]

                    nueva[a][p], nueva[b][q] = nueva[b][q], nueva[a][p]

                    if (evaluar_ruta(a, tuple(nueva[a]))[1] and
                            evaluar_ruta(b, tuple(nueva[b]))[1]):
                        yield nueva

# %%
# ================================================================
# VECINDAD 3: 2-OPT / INVERSIÓN
# ================================================================
# Invierte un tramo dentro de una ruta (elimina cruces).

def vecindad_2opt(solucion):

    for a, ruta in enumerate(solucion):

        n = len(ruta)

        for i in range(n - 1):

            for j in range(i + 1, n):

                nueva_ruta = ruta[:i] + ruta[i:j + 1][::-1] + ruta[j + 1:]

                if not evaluar_ruta(a, tuple(nueva_ruta))[1]:
                    continue

                nueva = [list(r) for r in solucion]
                nueva[a] = nueva_ruta

                yield nueva

# %%
# ================================================================
# VECINDAD 4: 2-OPT* (intercambio de finales entre dos rutas)
# ================================================================
# A = A1|A2 y B = B1|B2  ->  A1 + B2  y  B1 + A2

def vecindad_2opt_estrella(solucion):

    m = len(solucion)

    for a in range(m):

        for b in range(a + 1, m):

            A, B = solucion[a], solucion[b]

            for p in range(len(A) + 1):

                for q in range(len(B) + 1):

                    nueva_a = A[:p] + B[q:]
                    nueva_b = B[:q] + A[p:]

                    if nueva_a == A:
                        continue

                    if (evaluar_ruta(a, tuple(nueva_a))[1] and
                            evaluar_ruta(b, tuple(nueva_b))[1]):

                        nueva = [list(r) for r in solucion]
                        nueva[a], nueva[b] = nueva_a, nueva_b

                        yield nueva

# %%
# ================================================================
# VECINDAD 5: OR-OPT (mover un tramo de 2 o 3 clientes)
# ================================================================
# El tramo se puede insertar en su ruta o en otra, y también invertido.

def vecindad_oropt(solucion):

    for a, ruta_a in enumerate(solucion):

        for largo in (2, 3):

            for p in range(len(ruta_a) - largo + 1):

                tramo = ruta_a[p:p + largo]
                sin_tramo = ruta_a[:p] + ruta_a[p + largo:]

                for b, ruta_b in enumerate(solucion):

                    base = sin_tramo if a == b else ruta_b

                    for pos in range(len(base) + 1):

                        if a == b and pos == p:
                            continue

                        for t in (tramo, tramo[::-1]):

                            nueva_b = base[:pos] + t + base[pos:]

                            if not evaluar_ruta(b, tuple(nueva_b))[1]:
                                continue

                            nueva = [list(r) for r in solucion]

                            if a == b:
                                nueva[a] = nueva_b
                            else:
                                nueva[a] = sin_tramo
                                nueva[b] = nueva_b

                            yield nueva

# %%
# ================================================================
# VND - VARIABLE NEIGHBORHOOD DESCENT
# ================================================================

VECINDADES = [
    ("Reubicar", vecindad_reubicar),
    ("Intercambiar", vecindad_intercambiar),
    ("2-Opt", vecindad_2opt),
    ("2-Opt*", vecindad_2opt_estrella),
    ("Or-Opt", vecindad_oropt),
]


def busqueda_vnd(solucion, guardar_historial=False):

    actual = [list(r) for r in solucion]

    mejor_costo = costo(actual)

    historial = [mejor_costo[0]]

    k = 0

    movimientos = []

    while k < len(VECINDADES):

        nombre, generador = VECINDADES[k]

        mejor_vecino = actual
        costo_mejor_vecino = mejor_costo

        for vecino in generador(actual):

            costo_vecino = costo(vecino)

            if costo_vecino < costo_mejor_vecino:

                mejor_vecino = vecino
                costo_mejor_vecino = costo_vecino

        # --------------------------------------------------------
        # Si encontramos una mejora
        # --------------------------------------------------------

        if costo_mejor_vecino < mejor_costo:

            actual = mejor_vecino

            mejor_costo = costo_mejor_vecino

            movimientos.append(nombre)

            if guardar_historial:
                historial.append(mejor_costo[0])

            # Volvemos a la primera vecindad
            k = 0

        else:

            # Pasamos a la siguiente vecindad
            k += 1

    if guardar_historial:
        return actual, mejor_costo, historial, movimientos

    return actual, mejor_costo

# %%
# ================================================================
# EJECUCIÓN DE VND
# ================================================================

inicio_tiempo = time.time()

sol_vnd, costo_vnd, historial_vnd, movimientos_vnd = busqueda_vnd(
    sol_inicial,
    guardar_historial=True
)

tiempo_vnd = time.time() - inicio_tiempo

print("=" * 75)
print("RESULTADO VND")
print("=" * 75)
print(f"Distancia inicial (C&W): {km_inicial:.2f} km")
print(f"Distancia con VND      : {costo_vnd[0]:.2f} km  ({100 * (km_inicial - costo_vnd[0]) / km_inicial:.1f} % menos)")
print(f"Vehículos usados       : {costo_vnd[1]}")
print(f"Tiempo ejecución       : {tiempo_vnd:.4f} segundos")
print()
print("Vecindades que generaron mejoras:")
for nombre, _ in VECINDADES:
    print(f" - {nombre:<13}: {movimientos_vnd.count(nombre)} movimientos")

# %%
# ================================================================
# AGITACIÓN (VNS) Y PERTURBACIÓN (ILS)
# ================================================================

def agitar(solucion, k, intentos=200):
    """
    VNS: aplica k movimientos ALEATORIOS factibles
    (reubicar, intercambiar u or-opt).
    """
    s = [list(r) for r in solucion]
    hechos = 0
    for _ in range(intentos):
        if hechos >= k:
            break
        tipo = random.choice(("reubicar", "intercambiar", "oropt"))
        a = random.choice([i for i, r in enumerate(s) if r])
        b = random.randrange(NUM_VEHICULOS)
        nueva = [list(r) for r in s]
        if tipo == "intercambiar":
            if a == b or not s[b]:
                continue
            p, q = random.randrange(len(s[a])), random.randrange(len(s[b]))
            nueva[a][p], nueva[b][q] = nueva[b][q], nueva[a][p]
        else:
            largo = 1 if tipo == "reubicar" else min(len(s[a]), random.choice((2, 3)))
            p = random.randrange(len(s[a]) - largo + 1)
            tramo = nueva[a][p:p + largo]
            del nueva[a][p:p + largo]
            pos = random.randrange(len(nueva[b]) + 1)
            nueva[b][pos:pos] = tramo
        if costo(nueva)[0] < math.inf:
            s = nueva
            hechos += 1
    return s


def perturbar(solucion, rho=0.25):
    """
    ILS (destruir y reconstruir): retira un grupo de ρ·n clientes
    cercanos entre sí y los reinserta en la posición factible más barata.
    """
    clientes = [i for r in solucion for i in r]
    q = max(2, round(rho * len(clientes)))
    semilla = random.choice(clientes)
    cercanos = sorted(clientes, key=lambda c: D[semilla, c] + random.random() * 2.0)
    retirar = set(cercanos[:q])
    s = [[i for i in r if i not in retirar] for r in solucion]
    orden = list(retirar)
    random.shuffle(orden)
    for c in orden:
        mejor = None
        for k, ruta in enumerate(s):
            base = evaluar_ruta(k, tuple(ruta))[0]
            for pos in range(len(ruta) + 1):
                nueva_ruta = ruta[:pos] + [c] + ruta[pos:]
                km, ok = evaluar_ruta(k, tuple(nueva_ruta))
                if ok and (mejor is None or km - base < mejor[0]):
                    mejor = (km - base, k, nueva_ruta)
        if mejor is None:
            return [list(r) for r in solucion]     # no se pudo reinsertar: se descarta
        s[mejor[1]] = mejor[2]
    return s

# %%
# ================================================================
# VNS-ILS INTEGRADO
# ================================================================

def ils_vns(
    solucion_inicial,
    max_iter=100,
    k_max=4,
    rho=0.25,
    epsilon=0.02,
    max_sin_mejora=15,
    tiempo_max=60,
    semilla=42
):

    random.seed(semilla)
    inicio = time.time()

    # ------------------------------------------------------------
    # 1. Búsqueda local inicial
    # ------------------------------------------------------------

    actual, costo_actual = busqueda_vnd(solucion_inicial)

    # ------------------------------------------------------------
    # 2. Mejor solución global
    # ------------------------------------------------------------

    mejor = [list(r) for r in actual]
    costo_mejor = costo_actual

    historial = [costo_mejor[0]]
    soluciones_aceptadas = 0
    mejoras_globales = 0
    sin_mejora = 0
    registro = []

    # ------------------------------------------------------------
    # 3. Iteraciones
    # ------------------------------------------------------------

    for iteracion in range(1, max_iter + 1):

        if sin_mejora >= max_sin_mejora or time.time() - inicio > tiempo_max:
            break

        # --------------------------------------------------------
        # VNS: agitación creciente + VND
        # --------------------------------------------------------

        k = 1
        while k <= k_max:
            vecino, costo_vecino = busqueda_vnd(agitar(actual, k))
            if costo_vecino < costo_actual:
                actual, costo_actual = vecino, costo_vecino
                k = 1
            else:
                k += 1

        # --------------------------------------------------------
        # ILS: perturbación + VND
        # --------------------------------------------------------

        nueva, costo_nueva = busqueda_vnd(perturbar(actual, rho))

        # --------------------------------------------------------
        # Actualización del récord global
        # --------------------------------------------------------

        mejora_global = False
        for candidata, c in ((actual, costo_actual), (nueva, costo_nueva)):
            if c < costo_mejor:
                mejor, costo_mejor = [list(r) for r in candidata], c
                mejora_global = True
        if mejora_global:
            mejoras_globales += 1
            sin_mejora = 0
        else:
            sin_mejora += 1

        # --------------------------------------------------------
        # Criterio de aceptación: hasta ε peor que la mejor
        # --------------------------------------------------------

        aceptada = costo_nueva[0] <= (1 + epsilon) * costo_mejor[0]
        if aceptada:
            actual, costo_actual = nueva, costo_nueva
            soluciones_aceptadas += 1
        else:
            actual, costo_actual = [list(r) for r in mejor], costo_mejor

        historial.append(costo_mejor[0])
        registro.append({
            "Iteración": iteracion,
            "Costo perturbada + VND": round(costo_nueva[0], 2),
            "Mejor distancia": round(costo_mejor[0], 2),
            "Aceptada": aceptada,
            "Nueva mejor": mejora_global,
            "Tiempo (s)": round(time.time() - inicio, 1),
        })

    return (
        mejor,
        costo_mejor,
        historial,
        pd.DataFrame(registro),
        soluciones_aceptadas,
        mejoras_globales
    )

# %%
# ================================================================
# EJECUCIÓN VNS-ILS
# ================================================================

PARAMETROS = dict(max_iter=100, k_max=4, rho=0.25, epsilon=0.02, max_sin_mejora=15, tiempo_max=60, semilla=42)

inicio_tiempo = time.time()

sol_ils, costo_ils, historial_ils, df_ils, aceptadas, mejoras = ils_vns(sol_inicial, **PARAMETROS)

tiempo_ils = time.time() - inicio_tiempo

print("=" * 75)
print(f"RESULTADO VNS-ILS – {DIA['fecha']:%d/%m/%Y}")
print("=" * 75)
print(f"Distancia C&W         : {km_inicial:.2f} km")
print(f"Distancia VND         : {costo_vnd[0]:.2f} km")
print(f"Distancia VNS-ILS     : {costo_ils[0]:.2f} km  ({100 * (km_inicial - costo_ils[0]) / km_inicial:.1f} % menos que C&W)")
print(f"Vehículos usados      : {costo_ils[1]}")
print(f"Factible              : {verificar(sol_ils)}")
print(f"Iteraciones           : {len(df_ils)}")
print(f"Soluciones aceptadas  : {aceptadas}")
print(f"Nuevos mejores        : {mejoras}")
print(f"Tiempo ejecución      : {tiempo_ils:.1f} segundos")
print()
print(resumen_rutas(sol_ils).to_string(index=False))

# %%
# HOJA DE RUTA DETALLADA (una fila por entrega)
horario_ils, _, _ = evaluar(sol_ils)
horario_ils

# %%
# ================================================================
# GRÁFICOS: CONVERGENCIA Y RUTAS
# ================================================================

colores = ["#C0392B", "#2E86C1", "#27AE60", "#8E44AD"]
fig, ax = plt.subplots(1, 2, figsize=(13, 5))

ax[0].plot(range(len(historial_ils)), historial_ils, marker="o", color="#E59A00")
ax[0].axhline(km_inicial, ls="--", color="gray", label=f"Clarke y Wright ({km_inicial:.1f} km)")
ax[0].set_title("Convergencia de la VNS-ILS")
ax[0].set_xlabel("Iteración")
ax[0].set_ylabel("Mejor distancia (km)")
ax[0].legend()
ax[0].grid(alpha=0.3)

lat_g, lon_g = nodos_df["Latitud"].to_numpy(), nodos_df["Longitud"].to_numpy()
for k, ruta in enumerate(sol_ils):
    if ruta:
        pts = [0] + ruta + [0]
        ax[1].plot(lon_g[pts], lat_g[pts], "-o", ms=4, color=colores[k],
                   label=f"{vehiculos[k]['id']} {vehiculos[k]['tipo']} ({len(ruta)} clientes)")
ax[1].plot(lon_g[0], lat_g[0], "*", ms=18, color="#F2A400", mec="black", label="Almacén")
ax[1].set_title(f"Rutas VNS-ILS – {DIA['fecha']:%d/%m/%Y} – {costo_ils[0]:.1f} km")
ax[1].set_xlabel("Longitud")
ax[1].set_ylabel("Latitud")
ax[1].legend(fontsize=8)
ax[1].grid(alpha=0.3)
plt.tight_layout()
plt.show()

# %%
# ================================================================
# LÍNEA BASE: PROGRAMACIÓN ACTUAL DE LA EMPRESA (POR ZONAS)
# ================================================================
# Así se trabaja hoy (levantamiento con la empresa):
#   1. Cada dirección pertenece a una zona según su distrito; cada zona tiene un vehículo fijo
#      (hoja Zonas_Reparto).
#   2. Si el cliente no admite ese vehículo, o el vehículo ya no tiene capacidad, el pedido pasa
#      al vehículo de la zona más cercana que sí puede llevarlo.
#   3. El conductor ordena sus visitas por experiencia: va primero al cliente donde puede empezar
#      a atender más temprano (hora de apertura) y, si empatan, al más cercano.
#   4. Todos los vehículos salen a las 08:00. No se optimiza nada.
# Si una entrega queda fuera del horario o la ruta pasa del fin de jornada, se registra:
# en la realidad no se deja de entregar, se llega tarde o se hacen horas extra.

zonas_df = pd.read_excel(ARCHIVO_BD, "Zonas_Reparto", header=3, usecols="A:C").dropna()
zona_vehiculo = dict(zip(zonas_df["Distrito"], zonas_df["Vehículo asignado"]))
distrito_cliente = dict(zip(clientes_df["Nodo"], clientes_df["Distrito"]))
indice_vehiculo = {v["id"]: k for k, v in enumerate(vehiculos)}
coord = nodos_df[["Latitud", "Longitud"]].to_numpy()
centro_zona = {}
for k in range(NUM_VEHICULOS):
    nod = [n for n, d in distrito_cliente.items() if indice_vehiculo[zona_vehiculo[d]] == k]
    centro_zona[k] = coord[nod].mean(axis=0)


def programacion_zonas():
    """Rutas como las arma hoy la empresa: zona fija por vehículo y orden por experiencia."""
    asignado = {k: [] for k in range(NUM_VEHICULOS)}
    kg = {k: 0.0 for k in range(NUM_VEHICULOS)}
    m3 = {k: 0.0 for k in range(NUM_VEHICULOS)}
    # los pedidos grandes se asignan primero (así lo hace el despachador al cargar)
    for i in sorted(DIA["clientes"], key=lambda i: -DIA["q"][i]):
        propio = indice_vehiculo[zona_vehiculo[distrito_cliente[i]]]
        cercania = sorted(range(NUM_VEHICULOS),
                          key=lambda k: (k != propio, np.linalg.norm(coord[i] - centro_zona[k])))
        for k in cercania:
            v = vehiculos[k]
            if (DIA["vmax"][i] >= v["categoria"] and kg[k] + DIA["q"][i] <= v["cap_kg"]
                    and m3[k] + DIA["w"][i] <= v["cap_m3"]):
                break
        asignado[k].append(i); kg[k] += DIA["q"][i]; m3[k] += DIA["w"][i]
    # secuencia del conductor: menor hora posible de inicio de atención; empate, el más cercano
    solucion = []
    for k in range(NUM_VEHICULOS):
        pendientes, ruta, hora, actual = set(asignado[k]), [], HORA_SALIDA, 0
        while pendientes:
            def inicio(j):
                return max(hora + tiempo_viaje(actual, j, hora), DIA["a"][j])
            j = min(pendientes, key=lambda j: (inicio(j), D[actual, j]))
            hora = inicio(j) + DIA["s"][j]
            ruta.append(j); pendientes.remove(j); actual = j
        solucion.append(ruta)
    return solucion


def indicadores(solucion, salida_flexible=True):
    """Indicadores de servicio y de trabajo de una solución, con los tiempos promedio."""
    km = entregas = tarde = min_tarde = fuera = 0
    horas, extra, kg_usado, cap_usada = [], 0.0, 0.0, 0.0
    for k, ruta in enumerate(solucion):
        if not ruta:
            continue
        salida = hora_salida(ruta) if salida_flexible else HORA_SALIDA
        paradas, regreso, _ = programar.__wrapped__(tuple(ruta), salida, 1.0)
        km += evaluar_ruta.__wrapped__(k, tuple(ruta))[0]
        for i, llegada, ini, fin, _ in paradas:
            entregas += 1
            if ini > DIA["b"][i] + 1e-9:
                tarde += 1; min_tarde += ini - DIA["b"][i]
        fin_jornada = regreso + T_LIQ + T_REFRIG * almuerzo_al_volver(paradas, regreso)
        fuera += fin_jornada > DIA["fin"] + 1e-9
        refr = T_REFRIG if (any(p[4] for p in paradas) or almuerzo_al_volver(paradas, regreso)) else 0.0
        h = (regreso + T_LIQ + (T_REFRIG if almuerzo_al_volver(paradas, regreso) else 0) - HORA_INGRESO - refr) / 60
        horas.append(h); extra += max(0.0, h - H_ORDINARIA)
        kg_usado += sum(DIA["q"][i] for i in ruta); cap_usada += vehiculos[k]["cap_kg"]
    return {"Km": km, "Vehículos": len(horas), "Entregas": entregas, "Entregas tarde": tarde,
            "Minutos de retraso": min_tarde, "Rutas fuera de jornada": fuera,
            "Horas de ruta": sum(horas), "Horas extra": extra, "Ruta más larga (h)": max(horas),
            "Uso de capacidad": kg_usado / cap_usada}


cargar_dia(FECHA)
s_zonas = programacion_zonas()
print(f"Programación actual del {FECHA}:")
for k, r in enumerate(s_zonas):
    print(f"  {vehiculos[k]['id']} ({vehiculos[k]['tipo']}): {len(r):>2} clientes, "
          f"{sum(DIA['q'][i] for i in r):6.0f} kg → {' → '.join(codigo_nodo[i] for i in r)}")
pd.Series(indicadores(s_zonas, salida_flexible=False)).round(2)

# %%
# ================================================================
# RESOLVER LOS 12 DÍAS
# ================================================================

# La VNS-ILS es aleatoria: cada día se resuelve con 5 réplicas (semillas 1 a 5) desde la
# misma solución inicial y se guarda la mejor. Se reporta también el promedio y la desviación.
REPLICAS = 5
resultados, todas_las_rutas, horas_dia, soluciones, comparacion = [], [], [], {}, []

for fecha in fechas:

    cargar_dia(fecha)

    s_zonas = programacion_zonas()                    # cómo se programa hoy
    t0 = time.time()
    s0, gamma = solucion_inicial()
    s1, c1 = busqueda_vnd(s0)
    corridas = []
    for semilla in range(1, REPLICAS + 1):
        sr, cr, *_ = ils_vns(s0, **{**PARAMETROS, "semilla": semilla})
        corridas.append((cr, sr))
    c2, s2 = min(corridas, key=lambda x: x[0])
    kms = np.array([c[0] for c, _ in corridas])
    segundos = time.time() - t0

    assert verificar(s2)
    km0 = costo(s0)[0]
    km_actual = indicadores(s_zonas, salida_flexible=False)["Km"]
    for metodo, sol, flex in [("Actual (zonas)", s_zonas, False), ("Clarke y Wright", s0, True),
                              ("C&W + VND", s1, True), ("VNS-ILS", s2, True)]:
        comparacion.append({"Fecha": fecha, "Método": metodo, **indicadores(sol, flex)})

    resultados.append({
        "Fecha": f"{fecha:%d/%m}", "Clientes": len(DIA["clientes"]),
        "Peso (kg)": round(sum(DIA["q"].values())),
        "Actual por zonas (km)": round(km_actual, 2),
        "C&W (km)": round(km0, 2), "γ": gamma,
        "C&W + VND (km)": round(c1[0], 2),
        "VNS-ILS (km)": round(c2[0], 2),
        "Promedio réplicas (km)": round(kms.mean(), 2), "Desv. réplicas (km)": round(kms.std(ddof=1), 2),
        "Mejora vs. actual": f"{(km_actual - c2[0]) / km_actual:.1%}",
        "Vehículos": c2[1], "Tiempo (s)": round(segundos, 1),
    })

    soluciones[fecha] = copy.deepcopy(s2)
    for k, ruta in enumerate(s2):
        if ruta:
            h, extra = horas_trabajo(ruta)
            horas_dia.append({"Fecha": fecha, "Semana": 1 if fecha.day <= 7 else 2, "Vehículo": vehiculos[k]["id"],
                              "Horas": round(h, 2), "Horas extra": round(extra, 2)})

    hoja, _, _ = evaluar(s2)
    hoja.insert(0, "Fecha", f"{fecha:%d/%m/%Y}")
    todas_las_rutas.append(hoja)

    print(f"{fecha:%d/%m}: {len(DIA['clientes']):>2} clientes | actual {km_actual:7.2f} km | C&W {km0:7.2f} | "
          f"VNS-ILS {c2[0]:7.2f} km | {c2[1]} vehículos | {segundos:5.1f} s")

df_resultados = pd.DataFrame(resultados)
df_horas = pd.DataFrame(horas_dia)
print()
print(f"Distancia total de los 12 días: C&W {df_resultados['C&W (km)'].sum():.1f} km → "
      f"VNS-ILS {df_resultados['VNS-ILS (km)'].sum():.1f} km "
      f"({1 - df_resultados['VNS-ILS (km)'].sum() / df_resultados['C&W (km)'].sum():.1%} menos)")
df_resultados

# %%
# ================================================================
# DISTRIBUCIÓN DEL TIEMPO DE SERVICIO
# ================================================================
# Tiempo de servicio = parte fija (estacionar, recepción, verificación, documentos y cobro:
# 10 min B2B, 5 min B2C) + descarga, que depende del tamaño del pedido.
# A la descarga de los 327 pedidos se le ajustan varias distribuciones (máxima verosimilitud);
# se elige la de menor AIC y se verifica con la prueba de Kolmogorov-Smirnov (α = 0,05).
from scipy import stats

ts = pedidos_df["Tiempo de servicio (min)"].to_numpy(float)
descarga = float(P["TS_CAJA"]) * pedidos_df["Cajas equivalentes"].to_numpy(float)   # 0,6 min por caja
candidatas = {"Gamma": stats.gamma, "Weibull": stats.weibull_min, "Lognormal": stats.lognorm,
              "Exponencial": stats.expon, "Normal": stats.norm}
ajustes = []
for nombre, dist in candidatas.items():
    con_cero = nombre in ("Gamma", "Weibull", "Lognormal")
    par = dist.fit(descarga, floc=0) if con_cero else dist.fit(descarga)
    k = len(par) - (1 if con_cero else 0)
    ks = stats.kstest(descarga, dist.cdf, args=par)
    ajustes.append({"Distribución": nombre, "Parámetros": tuple(round(float(p), 4) for p in par),
                    "AIC": round(2 * k - 2 * dist.logpdf(descarga, *par).sum(), 1),
                    "KS D": round(ks.statistic, 4), "KS p-valor": round(ks.pvalue, 4),
                    "¿Se acepta? (α = 0,05)": "Sí" if ks.pvalue > 0.05 else "No"})
df_ajuste = pd.DataFrame(ajustes).sort_values("AIC").reset_index(drop=True)
MEJOR_DIST, PAR_DIST = df_ajuste.loc[0, "Distribución"], df_ajuste.loc[0, "Parámetros"]

print("=" * 75)
print("TIEMPO DE SERVICIO POR ENTREGA")
print("=" * 75)
print(f"Tiempo total : media {ts.mean():.2f} min | desv. {ts.std(ddof=1):.2f} | mín. {ts.min():.1f} | máx. {ts.max():.1f}")
print(f"Descarga     : media {descarga.mean():.2f} min | desv. {descarga.std(ddof=1):.2f}")
print(f"Mejor ajuste de la descarga: {MEJOR_DIST} {PAR_DIST} | KS p-valor = {df_ajuste.loc[0, 'KS p-valor']}")

fig, ax = plt.subplots(figsize=(8, 4))
ax.hist(descarga, bins=20, density=True, color="#D8CEC5", edgecolor="white", label="Descarga registrada")
x = np.linspace(0.01, descarga.max() * 1.05, 300)
for nombre in df_ajuste["Distribución"][:3]:
    par = df_ajuste.set_index("Distribución").loc[nombre, "Parámetros"]
    ax.plot(x, candidatas[nombre].pdf(x, *par), lw=2, label=nombre)
ax.set_xlabel("Tiempo de descarga por pedido (min)"); ax.set_ylabel("Densidad"); ax.legend()
plt.show()
df_ajuste

# %%
# ================================================================
# COMPARACIÓN CON LA REALIDAD Y ENTRE MÉTODOS
# ================================================================
# Los cuatro métodos se evalúan con los mismos tiempos promedio (sin margen) y las mismas reglas.
df_comp = pd.DataFrame(comparacion)
df_comp["Fecha"] = df_comp["Fecha"].map(lambda f: f"{f:%d/%m}")
orden = ["Actual (zonas)", "Clarke y Wright", "C&W + VND", "VNS-ILS"]
df_comp_total = (df_comp.groupby("Método")
                 .agg({"Km": "sum", "Vehículos": "sum", "Entregas": "sum", "Entregas tarde": "sum",
                       "Minutos de retraso": "sum", "Rutas fuera de jornada": "sum", "Horas de ruta": "sum",
                       "Horas extra": "sum", "Ruta más larga (h)": "max", "Uso de capacidad": "mean"})
                 .loc[orden])
df_comp_total["Entregas a tiempo"] = 1 - df_comp_total["Entregas tarde"] / df_comp_total["Entregas"]
df_comp_total["Km por entrega"] = df_comp_total["Km"] / df_comp_total["Entregas"]
act, vns = df_comp_total.loc["Actual (zonas)"], df_comp_total.loc["VNS-ILS"]

print("=" * 75)
print("VNS-ILS FRENTE A LA PROGRAMACIÓN ACTUAL (12 días)")
print("=" * 75)
print(f"Distancia            : {act['Km']:8.1f} km → {vns['Km']:8.1f} km  ({(vns['Km'] - act['Km']) / act['Km']:+.1%})")
print(f"Vehículos-día        : {act['Vehículos']:8.0f}    → {vns['Vehículos']:8.0f}")
print(f"Entregas a tiempo    : {act['Entregas a tiempo']:8.1%}    → {vns['Entregas a tiempo']:8.1%}")
print(f"Entregas tarde       : {act['Entregas tarde']:8.0f}    → {vns['Entregas tarde']:8.0f}  ({act['Minutos de retraso']:.0f} min de retraso en total)")
print(f"Rutas fuera de jornada: {act['Rutas fuera de jornada']:7.0f}    → {vns['Rutas fuera de jornada']:8.0f}")
print(f"Horas de ruta        : {act['Horas de ruta']:8.1f} h  → {vns['Horas de ruta']:8.1f} h")
print(f"Horas extra          : {act['Horas extra']:8.1f} h  → {vns['Horas extra']:8.1f} h")
df_comp_total.round(3)

# %%
# ================================================================
# PRUEBA ESTADÍSTICA DE LA MEJORA (Wilcoxon de rangos con signo)
# ================================================================
# Cada día se resuelve con la programación actual y con cada método: son muestras PAREADAS.
# Con solo 12 días no se puede suponer normalidad, por eso se usa la prueba no paramétrica de
# rangos con signo de Wilcoxon (Wilcoxon, 1945; Conover, 1999), con p-valor exacto.
#   H0: la mediana de (km actual − km del método) es 0
#   H1: la mediana es mayor que 0 (el método recorre menos)
from scipy.stats import wilcoxon

km_dia = df_comp.pivot(index="Fecha", columns="Método", values="Km")
pruebas = []
for metodo in orden[1:]:
    dif = km_dia["Actual (zonas)"] - km_dia[metodo]
    prueba = wilcoxon(dif, alternative="greater", method="exact")
    pruebas.append({"Método": metodo, "Días con menos km": int((dif > 0).sum()),
                    "Ahorro mediano (km/día)": round(dif.median(), 2),
                    "Estadístico W": prueba.statistic, "p-valor": prueba.pvalue,
                    "¿Mejora significativa? (α = 0,05)": "Sí" if prueba.pvalue < 0.05 else "No"})
df_wilcoxon = pd.DataFrame(pruebas)
p_vns = df_wilcoxon.set_index("Método").loc["VNS-ILS", "p-valor"]
print(f"VNS-ILS frente a la programación actual: menos km en "
      f"{df_wilcoxon.set_index('Método').loc['VNS-ILS', 'Días con menos km']} de 12 días, p = {p_vns:.5f}")
print("Se rechaza H0: la reducción de distancia es estadísticamente significativa." if p_vns < 0.05
      else "No se rechaza H0.")
df_wilcoxon

# %%
fig, axes = plt.subplots(1, 3, figsize=(14, 4))
colores = ["#BDB3AA", "#D8CEC5", "#C9A38F", "#8C2F45"]
for ax, col, titulo in zip(axes, ["Km", "Entregas tarde", "Horas extra"],
                           ["Distancia total (km)", "Entregas fuera de horario", "Horas extra"]):
    ax.bar(orden, df_comp_total[col], color=colores)
    ax.set_title(titulo); ax.tick_params(axis="x", rotation=20)
plt.tight_layout(); plt.show()

# %%
# ================================================================
# CARGA DE TRABAJO DE LAS TRIPULACIONES (jornada justa)
# ================================================================
# Horas de cada tripulación por semana: de 07:30 al fin de la liquidación, sin refrigerio.
# Jornada ordinaria: 8 h diarias y 48 h semanales.

semanal = df_horas.pivot_table(index="Vehículo", columns="Semana", values="Horas", aggfunc="sum").round(1)
semanal.columns = [f"Semana {c} (h)" for c in semanal.columns]
dias = df_horas.pivot_table(index="Vehículo", columns="Semana", values="Horas", aggfunc="count")
for c in dias.columns:
    semanal[f"Días con ruta S{c}"] = dias[c]
semanal["Horas extra en 12 días"] = df_horas.groupby("Vehículo")["Horas extra"].sum().round(1)

print("=" * 75)
print("HORAS DE TRABAJO POR TRIPULACIÓN")
print("=" * 75)
print(f"Rutas con horas extra: {(df_horas['Horas extra'] > 0).sum()} de {len(df_horas)} "
      f"| promedio por ruta: {df_horas['Horas'].mean():.2f} h | máximo: {df_horas['Horas'].max():.2f} h")
print(f"Semanas por encima de {H_SEMANAL:.0f} h: {(semanal.filter(like='(h)') > H_SEMANAL).sum().sum()}")
semanal

# %%
# ================================================================
# ROTACIÓN DE TRIPULACIONES (reparto justo de las horas)
# ================================================================
# El vehículo no tiene por qué ir siempre con la misma tripulación. Cada día, la ruta más larga
# se asigna a la tripulación con menos horas acumuladas en la semana. Sin contratar a nadie,
# las horas extra se reparten entre las cuatro tripulaciones. Un día sin ruta, la tripulación
# cumple su jornada ordinaria en el almacén (8 h; 6,5 h el sábado).

def horas_semana(asignacion):
    """asignacion: {(fecha, tripulación): horas de ruta}. Devuelve horas por tripulación y semana."""
    filas = []
    for fecha in fechas:
        base = 6.5 if pd.Timestamp(fecha).dayofweek == 5 else H_ORDINARIA
        for t in range(NUM_VEHICULOS):
            filas.append({"Semana": 1 if fecha.day <= 7 else 2, "Tripulación": f"T{t + 1}",
                          "Horas": max(asignacion.get((fecha, t), 0.0), base)})
    return pd.DataFrame(filas).pivot_table(index="Tripulación", columns="Semana", values="Horas", aggfunc="sum").round(1)

fija = {(r.Fecha, int(r.Vehículo[1]) - 1): r.Horas for r in df_horas.itertuples()}
rotada, acumulado = {}, {}
for fecha in fechas:
    semana = 1 if fecha.day <= 7 else 2
    rutas_dia = df_horas[df_horas["Fecha"] == fecha].sort_values("Horas", ascending=False)
    libres = list(range(NUM_VEHICULOS))
    for r in rutas_dia.itertuples():
        t = min(libres, key=lambda x: acumulado.get((semana, x), 0.0))
        libres.remove(t)
        rotada[(fecha, t)] = r.Horas
    base = 6.5 if pd.Timestamp(fecha).dayofweek == 5 else H_ORDINARIA
    for t in range(NUM_VEHICULOS):
        acumulado[(semana, t)] = acumulado.get((semana, t), 0.0) + max(rotada.get((fecha, t), 0.0), base)

df_rotacion = pd.concat([horas_semana(fija).add_prefix("Fija S"), horas_semana(rotada).add_prefix("Rotada S")], axis=1)
print("Horas por semana de cada tripulación (máximo legal: 48 h)")
print(f"Tripulación fija al vehículo : máximo {horas_semana(fija).max().max():.1f} h")
print(f"Tripulaciones rotadas        : máximo {horas_semana(rotada).max().max():.1f} h")
df_rotacion

# %%
# ================================================================
# EXPORTAR RESULTADOS (para el informe y la aplicación)
# ================================================================

with pd.ExcelWriter("../resultados/resultados_SUMON_VNS-ILS.xlsx") as archivo:
    df_resultados.to_excel(archivo, sheet_name="Resumen", index=False)
    pd.concat(todas_las_rutas).to_excel(archivo, sheet_name="Hojas de ruta", index=False)
    df_horas.assign(Fecha=df_horas["Fecha"].map(lambda f: f"{f:%d/%m}")).to_excel(archivo, sheet_name="Horas por tripulación", index=False)
    df_ajuste.to_excel(archivo, sheet_name="Ajuste tiempo servicio", index=False)
    df_comp.to_excel(archivo, sheet_name="Comparación por día", index=False)
    df_comp_total.reset_index().to_excel(archivo, sheet_name="Comparación total", index=False)
    df_wilcoxon.to_excel(archivo, sheet_name="Prueba de Wilcoxon", index=False)
    df_rotacion.reset_index().to_excel(archivo, sheet_name="Rotación tripulaciones", index=False)

print("Archivo guardado: ../resultados/resultados_SUMON_VNS-ILS.xlsx")
