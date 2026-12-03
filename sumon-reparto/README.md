# SUMON · Planificador de reparto (VNS-ILS)

Asignación de pedidos y secuencia de reparto con la metaheurística **VNS-ILS** para SUMON SRL, distribuidora de vinos y licores en Lima.
Trabajo final del curso Heurísticas y Metaheurísticas (UNMSM, Facultad de Ciencias Matemáticas) · Grupo 6.

El modelo es un problema de ruteo con **flota heterogénea y ventanas de tiempo (HFVRPTW)** que minimiza la distancia total recorrida y respeta la capacidad de los vehículos (kg y m³), el acceso de cada vehículo, el horario de recepción de los clientes, la jornada laboral (con refrigerio y liquidación) y el tránsito de Lima por franja horaria.

## Contenido

| Carpeta / archivo | Qué es |
|---|---|
| `notebook/SUMON_VNS_ILS.ipynb` | Código del trabajo: datos, modelo, Clarke y Wright, vecindades, VND, VNS-ILS, comparación con la programación actual y pruebas. Es el que se explica en el informe. |
| `app.py` | Aplicación para el encargado de rutas (Streamlit). |
| `sumon/motor.py` | El mismo motor del notebook, como módulo para la aplicación. |
| `sumon/pdf.py` | Hoja de ruta imprimible para el conductor. |
| `datos/SUMON_BD_VNS-ILS.xlsx` | Base de datos: clientes, pedidos, flota, tiempos del proceso, zonas y matrices. |
| `resultados/` | Rutas ya calculadas de los 12 días (`soluciones.json`) y resultados del notebook (Excel). |
| `precalcular.py` | Vuelve a calcular todos los días y actualiza `resultados/soluciones.json`. |

## Cómo ejecutarlo

Requiere Python 3.10 o superior.

```bash
pip install -r requirements.txt
streamlit run app.py
```

En Windows: `py -m pip install -r requirements.txt` y `py -m streamlit run app.py`.
Se abre en el navegador (http://localhost:8501). Los 12 días ya están calculados; con **Recalcular rutas** se vuelve a ejecutar la VNS-ILS para el día elegido (de 10 segundos a 2 minutos).

**Notebook:** abrir `notebook/SUMON_VNS_ILS.ipynb` en VS Code o Jupyter y ejecutar todas las celdas (unos 7 minutos). Lee el Excel de `datos/` y guarda sus resultados en `resultados/`.

## Secciones de la aplicación

1. **Resumen del día:** indicadores, mapa, avisos y tarjeta de cada vehículo.
2. **Mapa de rutas:** mapa de calles reales (OpenStreetMap) con las rutas por vehículo; comparación con la programación por zonas; enlaces para navegar con Google Maps.
3. **Hojas de ruta:** horario de cada vehículo, tabla para el conductor, orden de carga y descarga en PDF o Excel.
4. **Todos los días:** recorrido de cada vehículo por día y las rutas de los 12 días.
5. **Datos del día:** carga y revisión del Excel, pedidos, flota y tiempos del proceso.
6. **Ahorro logrado:** plan propuesto frente a la programación por zonas y horas por tripulación.
7. **Cómo se calcula:** explicación sencilla del método y de las reglas que respeta.

El trazo por calles usa el servicio público de OSRM (OpenStreetMap); sin internet, las rutas se dibujan en línea recta.

## Publicar en internet (opcional)

En [Streamlit Community Cloud](https://streamlit.io/cloud): *New app* → elegir este repositorio → archivo principal `app.py`. Mientras se usen los datos de la empresa, mantener la aplicación privada.

## Resultados principales (02 al 14/11/2026, 325 entregas)

| | Programación actual (zonas) | VNS-ILS |
|---|---|---|
| Distancia | 2 055,9 km | 1 395,4 km (−32,1 %) |
| Salidas de vehículos | 48 | 37 |
| Entregas fuera de horario | 5 | 0 |
| Horas en ruta | 313,3 h | 265,0 h |

Prueba de rangos con signo de Wilcoxon (pareada, 12 días): p = 0,00024.
