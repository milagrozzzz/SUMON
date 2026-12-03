"""
Resuelve los días del Excel y guarda las rutas en resultados/soluciones.json,
para que la aplicación las muestre al instante.

    python precalcular.py
"""
import json
from pathlib import Path
from sumon import motor

RAIZ = Path(__file__).resolve().parent
motor.iniciar(RAIZ / "datos" / "SUMON_BD_VNS-ILS.xlsx")
salida = {}
for fecha in motor.fechas:
    r = motor.resolver_dia(fecha)
    salida[r["fecha"]] = r
    print(r["fecha"], r.get("km_replicas"), r.get("segundos"), "s")
(RAIZ / "resultados").mkdir(exist_ok=True)
json.dump(salida, open(RAIZ / "resultados" / "soluciones.json", "w", encoding="utf-8"), ensure_ascii=False)
print("Guardado: resultados/soluciones.json")
