"""
Motor de planificación de SUMON SRL: modelo HFVRPTW y metaheurística VNS-ILS.

Es el mismo código del notebook SUMON_VNS_ILS.ipynb, sin las celdas de ejemplo,
para que lo use la aplicación. Uso:

    from sumon import motor
    motor.iniciar("datos/SUMON_BD_VNS-ILS.xlsx")
    resultado = motor.resolver_dia("2026-11-13")
"""
import random
import math
import copy
import time
from functools import lru_cache

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment

DIA = {}


def iniciar(archivo):
    """Lee la base de datos (Excel) y prepara parámetros, flota, clientes, pedidos y distancias."""
    global ARCHIVO_BD, CATEGORIA, D, FACTOR_MAX, FACTOR_MIN, FRANJAS, F_TORTUOSIDAD, HORA_FIN_JORNADA, HORA_INGRESO, HORA_SALIDA, H_ORDINARIA, H_REFRIG, H_SEMANAL, JORNADA, LLEGADA_MAX, MARGEN, NUM_VEHICULOS, P, R_TIERRA, T_CARGA, T_LIQ, T_REFRIG, centro_zona, clientes_df, codigo_nodo, coord, d, distrito_cliente, distrito_nodo, dlat, dlon, fechas, flota_df, h, indice_vehiculo, lat, lon, n, nodos_df, pedidos_df, tabla_parametros, tiempo_fijo, tipo_cliente, tp, vehiculos, zona_vehiculo, zonas_df
    ARCHIVO_BD = archivo
    tabla_parametros = pd.read_excel(ARCHIVO_BD, "Parametros", header=2, usecols="A:C", nrows=21)
    P = dict(zip(tabla_parametros["Clave"], tabla_parametros["Valor"]))
    HORA_SALIDA = int(P["H_INI"])
    HORA_FIN_JORNADA = int(P["H_FIN"])
    F_TORTUOSIDAD = float(P["F_TORT"])
    R_TIERRA = float(P["R_TIERRA"])
    tp = pd.read_excel(ARCHIVO_BD, "Tiempos_Proceso", header=None)
    FRANJAS = [(int(tp.iat[f, 1]), int(tp.iat[f, 2]), float(tp.iat[f, 6]), tp.iat[f, 0]) for f in (5, 6, 7)]
    T_CARGA = float(tp.iat[19, 3])
    T_REFRIG = float(tp.iat[34, 1])
    H_REFRIG = float(tp.iat[35, 1])
    T_LIQ = float(tp.iat[36, 1])
    LLEGADA_MAX = HORA_FIN_JORNADA - T_LIQ
    JORNADA = {
        "semana": {"fin": float(tp.iat[45, 3]), "refrigerio": bool(tp.iat[45, 5])},   # 18:00, con refrigerio
        "sabado": {"fin": float(tp.iat[46, 3]), "refrigerio": bool(tp.iat[46, 5])},   # 14:00, sin refrigerio
    }
    HORA_INGRESO = float(tp.iat[45, 1])
    FACTOR_MIN, FACTOR_MAX = float(tp.iat[57, 1]), float(tp.iat[58, 1])
    MARGEN = float(tp.iat[60, 1])
    H_ORDINARIA = float(tp.iat[51, 1])
    H_SEMANAL = float(tp.iat[52, 1])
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
    clientes_df = pd.read_excel(ARCHIVO_BD, "Clientes", header=2)
    pedidos_df = pd.read_excel(ARCHIVO_BD, "Pedidos", header=2)
    pedidos_df["Fecha entrega"] = pd.to_datetime(pedidos_df["Fecha entrega"]).dt.date
    nodos_df = pd.read_excel(ARCHIVO_BD, "Nodos", header=2)
    codigo_nodo = dict(zip(nodos_df["Nodo"], nodos_df["Código"]))
    distrito_nodo = dict(zip(nodos_df["Nodo"], nodos_df["Distrito"]))
    tipo_cliente = dict(zip(clientes_df["Nodo"], clientes_df["Tipo"]))
    tiempo_fijo = dict(zip(clientes_df["Nodo"], clientes_df["Tiempo servicio fijo (min)"]))
    fechas = sorted(pedidos_df["Fecha entrega"].unique())
    lat = np.radians(nodos_df["Latitud"].to_numpy())
    lon = np.radians(nodos_df["Longitud"].to_numpy())
    dlat = lat[:, None] - lat[None, :]
    dlon = lon[:, None] - lon[None, :]
    h = np.sin(dlat / 2) ** 2 + np.cos(lat[:, None]) * np.cos(lat[None, :]) * np.sin(dlon / 2) ** 2
    D = np.round(2 * R_TIERRA * np.arcsin(np.sqrt(h)) * F_TORTUOSIDAD, 3)
    zonas_df = pd.read_excel(ARCHIVO_BD, "Zonas_Reparto", header=3, usecols="A:C").dropna()
    zona_vehiculo = dict(zip(zonas_df["Distrito"], zonas_df["Vehículo asignado"]))
    distrito_cliente = dict(zip(clientes_df["Nodo"], clientes_df["Distrito"]))
    indice_vehiculo = {v["id"]: k for k, v in enumerate(vehiculos)}
    coord = nodos_df[["Latitud", "Longitud"]].to_numpy()
    centro_zona = {}
    for k in range(NUM_VEHICULOS):
        nod = [n for n, d in distrito_cliente.items() if indice_vehiculo[zona_vehiculo[d]] == k]
        centro_zona[k] = coord[nod].mean(axis=0)
    evaluar_ruta.cache_clear()
    programar.cache_clear()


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

PARAMETROS = dict(max_iter=100, k_max=4, rho=0.25, epsilon=0.02, max_sin_mejora=15, tiempo_max=60, semilla=42)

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


# ======================================================================
# FUNCIONES PARA LA APLICACIÓN
# ======================================================================
METODOS = {"zonas": "Programación actual (zonas)", "cw": "Clarke y Wright",
           "vnd": "Clarke y Wright + VND", "vns": "VNS-ILS"}


def a_codigos(solucion):
    return [[codigo_nodo[i] for i in ruta] for ruta in solucion]


def de_codigos(rutas):
    nodo = {c: n for n, c in codigo_nodo.items()}
    return [[nodo[c] for c in ruta] for ruta in rutas]


def resolver_dia(fecha, replicas=5, parametros=None, progreso=None):
    """
    Resuelve un día completo: programación actual por zonas, Clarke y Wright,
    VND y VNS-ILS (mejor de 'replicas' corridas con semillas 1, 2, ...).
    'progreso' es una función opcional que recibe un número entre 0 y 1.
    """
    cargar_dia(fecha)
    t0 = time.time()
    s_zonas = programacion_zonas()
    s0, gamma = solucion_inicial()
    if s0 is None:
        return {"fecha": str(pd.Timestamp(fecha).date()), "factible": False}
    s1, _ = busqueda_vnd(s0)
    corridas = []
    for semilla in range(1, replicas + 1):
        sr, cr, *_ = ils_vns(s0, **{**PARAMETROS, **(parametros or {}), "semilla": semilla})
        corridas.append((cr, sr))
        if progreso:
            progreso(semilla / replicas)
    c2, s2 = min(corridas, key=lambda x: x[0])
    return {"fecha": str(pd.Timestamp(fecha).date()), "factible": True,
            "rutas": {"zonas": a_codigos(s_zonas), "cw": a_codigos(s0), "vnd": a_codigos(s1), "vns": a_codigos(s2)},
            "km_replicas": [round(c[0], 2) for c, _ in corridas], "segundos": round(time.time() - t0, 1)}


def detalle(solucion, salida_flexible=True):
    """
    Paradas y resumen por vehículo de una solución del día cargado (con tiempos promedio).
    Devuelve (paradas, vehiculos) como DataFrames.
    """
    cli = clientes_df.set_index("Nodo")
    ped = pedidos_df[pedidos_df["Fecha entrega"] == DIA["fecha"]]
    cajas = ped.groupby("Nodo")["Cajas equivalentes"].sum()
    filas, resumen = [], []
    for k, ruta in enumerate(solucion):
        v = vehiculos[k]
        if not ruta:
            resumen.append({"Vehículo": v["id"], "Tipo": v["tipo"], "Clientes": 0, "Km": 0.0, "Kg": 0.0,
                            "Capacidad (kg)": v["cap_kg"], "Uso": 0.0, "Salida": "", "Regreso": "", "Fin jornada": "",
                            "Horas": 0.0, "Entregas tarde": 0, "Termina tarde": False})
            continue
        salida = hora_salida(ruta) if salida_flexible else HORA_SALIDA
        paradas, regreso, _ = programar.__wrapped__(tuple(ruta), salida, 1.0)
        anterior, tarde, kg = 0, 0, 0.0
        for orden, (i, llegada, inicio, fin, refrigerio) in enumerate(paradas, start=1):
            c = cli.loc[i]
            atraso = max(0.0, inicio - DIA["b"][i])
            tarde += atraso > 1e-9
            kg += DIA["q"][i]
            filas.append({"Vehículo": v["id"], "Orden": orden, "Nodo": i, "Cliente": codigo_nodo[i],
                          "Tipo": c["Tipo"], "Distrito": c["Distrito"], "Dirección": c["Dirección referencial"],
                          "Pago": c["Condición de pago"], "Pedido": DIA["pedido"][i],
                          "Cajas": float(cajas.get(i, 0)), "Kg": round(DIA["q"][i], 1),
                          "Recibe": f"{minutos_a_hora(DIA['a'][i])} – {minutos_a_hora(DIA['b'][i])}",
                          "Llega": minutos_a_hora(llegada), "Atiende": minutos_a_hora(inicio), "Termina": minutos_a_hora(fin),
                          "Espera (min)": round(inicio - llegada), "Refrigerio": bool(refrigerio),
                          "Atraso (min)": round(atraso), "Km tramo": round(D[anterior, i], 2),
                          "llegada_min": llegada, "inicio_min": inicio, "fin_min": fin,
                          "Latitud": float(nodos_df.loc[i, "Latitud"]), "Longitud": float(nodos_df.loc[i, "Longitud"])})
            anterior = i
        fin_jornada = regreso + T_LIQ + T_REFRIG * almuerzo_al_volver(paradas, regreso)
        km = evaluar_ruta.__wrapped__(k, tuple(ruta))[0]
        h, _ = horas_trabajo(ruta) if salida_flexible else (None, None)
        if h is None:
            refr = T_REFRIG if (any(p[4] for p in paradas) or almuerzo_al_volver(paradas, regreso)) else 0.0
            h = (fin_jornada - HORA_INGRESO - refr) / 60
        resumen.append({"Vehículo": v["id"], "Tipo": v["tipo"], "Clientes": len(ruta), "Km": round(km, 2),
                        "Kg": round(kg, 1), "Capacidad (kg)": v["cap_kg"], "Uso": kg / v["cap_kg"],
                        "Salida": minutos_a_hora(salida), "Regreso": minutos_a_hora(regreso),
                        "Fin jornada": minutos_a_hora(fin_jornada), "Horas": round(h, 2), "Entregas tarde": tarde,
                        "Termina tarde": fin_jornada > DIA["fin"] + 1e-9, "salida_min": salida, "regreso_min": regreso,
                        "almuerzo_al_volver": bool(almuerzo_al_volver(paradas, regreso))})
    return pd.DataFrame(filas), pd.DataFrame(resumen)
