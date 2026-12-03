"""Hoja de ruta imprimible (PDF) para el conductor."""
import io

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

VINO = colors.HexColor("#8C2F45")
OSCURO = colors.HexColor("#2B1520")
CREMA = colors.HexColor("#F7F1EB")
LINEA = colors.HexColor("#E4D8CD")
DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


def _num(x, d=0):
    return f"{x:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", " ")


def hoja_ruta_pdf(fecha, resumen, paradas, flota):
    """resumen: fila del vehículo; paradas: sus paradas en orden; flota: fila de la hoja Flota."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f"Hoja de ruta {resumen['Vehículo']} {fecha}")
    t = ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=16, leading=20, textColor=OSCURO, spaceAfter=4)
    s = ParagraphStyle("s", fontName="Helvetica", fontSize=9.5, textColor=colors.HexColor("#3D2A31"), leading=12)
    c = ParagraphStyle("c", fontName="Helvetica", fontSize=8.5, leading=10)
    f = pd.Timestamp(fecha)
    ayud = "conductor y 1 ayudante" if int(flota["Tripulación (ayudantes)"]) else "solo conductor"
    elems = [
        Paragraph(f"SUMON SRL · Hoja de ruta {resumen['Vehículo']} · {resumen['Tipo']} · Placa {flota['Placa']}", t),
        Paragraph(f"{DIAS[f.dayofweek]} {f:%d/%m/%Y} · {ayud} · {resumen['Clientes']} clientes · {_num(resumen['Kg'])} kg · "
                  f"{_num(resumen['Km'], 1)} km · ingreso 07:30 · sale {resumen['Salida']} · vuelve {resumen['Regreso']} · "
                  f"liquidación hasta {resumen['Fin jornada']}", s),
        Spacer(1, 6),
    ]
    filas = [["#", "Llega", "Cliente", "Dirección", "Recibe", "Pedido", "Cajas", "Kg", "Pago", "Nota", "Firma / sello"]]
    for _, p in paradas.iterrows():
        nota = "Refrigerio aquí" if p["Refrigerio"] else (f"Espera {p['Espera (min)']} min" if p["Espera (min)"] >= 10 else "")
        filas.append([str(p["Orden"]), p["Llega"], Paragraph(f"<b>{p['Cliente']}</b><br/>{p['Tipo']}", c),
                      Paragraph(f"{p['Dirección']}<br/>{p['Distrito']}", c), p["Recibe"], Paragraph(p["Pedido"].replace(" + ", "<br/>"), c),
                      _num(p["Cajas"]), _num(p["Kg"]), Paragraph(p["Pago"], c), Paragraph(nota, c), ""])
    tabla = Table(filas, repeatRows=1, colWidths=[8 * mm, 13 * mm, 34 * mm, 52 * mm, 24 * mm, 20 * mm, 12 * mm, 13 * mm, 24 * mm, 25 * mm, 38 * mm])
    tabla.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8.5), ("FONT", (0, 1), (-1, -1), "Helvetica", 8.5),
        ("BACKGROUND", (0, 0), (-1, 0), VINO), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, CREMA]), ("GRID", (0, 0), (-1, -1), .4, LINEA),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (6, 1), (7, -1), "RIGHT"),
        ("TOPPADDING", (0, 1), (-1, -1), 5), ("BOTTOMPADDING", (0, 1), (-1, -1), 9),
    ]))
    elems.append(tabla)
    elems += [Spacer(1, 8), Paragraph("Orden de carga (de primero a último en subir): " +
                                      " → ".join(f"{p['Orden']}. {p['Cliente']}" for _, p in paradas.sort_values("Orden", ascending=False).iterrows()), s),
              Spacer(1, 14), Paragraph("Firma del conductor: ______________________     Firma de almacén: ______________________", s)]
    doc.build(elems)
    return buf.getvalue()
