#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Descarga reproducible del SIH-RD (AIH Reducida) del DATASUS con PySUS
=====================================================================

Qué hace
--------
1. Descarga los archivos SIH-RD de las 27 UF para cada mes de los años pedidos
   (por defecto 2024 y 2025) usando PySUS (>= 2.12).
2. Guarda las descargas en caché: si el script se interrumpe, al volver a
   correrlo no descarga ni procesa de nuevo lo que ya tiene.
3. Reintenta con espera exponencial cuando falla la red. Si un mes todavía no
   está publicado o falla definitivamente, lo anota en un registro y sigue.
4. Filtra las internaciones cuyo diagnóstico principal (DIAG_PRINC) pertenece
   al grupo CID-10 configurado.
5. Consolida todo en un solo archivo Parquet (y opcionalmente CSV) listo para
   el análisis y para modelar el costo final (VAL_TOT).
6. Cuenta, en la misma pasada, cuántas internaciones tendría cada grupo CID
   candidato, para elegir la enfermedad con evidencia (>= 10.000 casos).

Instalación
-----------
    python -m venv .venv
    source .venv/bin/activate          # Windows: .venv\\Scripts\\activate
    pip install "pysus>=2.12" pandas pyarrow

Uso
---
    # Corrida completa con el grupo por defecto (ver GRUPOS_CID abajo)
    python descargar_sih_rd.py

    # Elegir el grupo candidato por nombre
    python descargar_sih_rd.py --grupo infarto

    # Grupo CID libre: rangos de 3 caracteres y/o prefijos de 4 caracteres
    python descargar_sih_rd.py --cid "K35-K37"
    python descargar_sih_rd.py --cid "I21-I22,I252"

    # Prueba rápida con pocos estados y meses
    python descargar_sih_rd.py --ufs AC RR --meses 1 2

    # Solo contar los grupos candidatos (no consolida un grupo)
    python descargar_sih_rd.py --solo-contar

Salidas (dentro de --salida, por defecto ./datos_sih)
-----------------------------------------------------
    cache_pysus/                    descargas crudas de PySUS (caché)
    intermedio/<grupo>/RD<UF><AA><MM>.parquet   filtrado por archivo (caché)
    conteos/RD<UF><AA><MM>.json     conteo de cada grupo candidato por archivo
    sih_rd_<grupo>_2024_2025.parquet           base consolidada
    conteo_grupos_candidatos.csv    total de internaciones por grupo candidato
    registro_descargas.csv          estado de cada archivo (ok, no publicado, error)

Notas metodológicas
-------------------
* Los archivos del SIH se publican por MES DE PROCESAMIENTO (competencia,
  columnas ANO_CMPT/MES_CMPT), no por mes de internación. Por defecto la
  población son las AIH con competencia 2024-01 a 2025-12. Con
  --filtrar-por internacion o --filtrar-por salida se aplica además un filtro
  por el año de DT_INTER o DT_SAIDA.
* IDENT = 1 es la AIH principal y IDENT = 5 es una AIH de continuación (larga
  permanencia). Una misma internación larga puede tener varias AIH. Por
  defecto se conservan todas y se deja la columna IDENT para decidir en la
  limpieza; con --solo-ident1 se conservan solo las AIH principales.
* Se conservan TODAS las columnas del SIH-RD. El costo a predecir es VAL_TOT
  (= VAL_SH + VAL_SP + otros componentes).
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------

UFS = [
    "AC", "AL", "AM", "AP", "BA", "CE", "DF", "ES", "GO", "MA", "MG", "MS",
    "MT", "PA", "PB", "PE", "PI", "PR", "RJ", "RN", "RO", "RR", "RS", "SC",
    "SE", "SP", "TO",
]
ANOS = [2024, 2025]
MESES = list(range(1, 13))

# Grupos CID-10 candidatos (diagnóstico principal). Formato de cada elemento:
#   "I21-I22"  -> rango de categorías de 3 caracteres (inclusive)
#   "I252"     -> prefijo exacto (subcategoría de 4 caracteres)
GRUPOS_CID: dict[str, dict] = {
    "infarto": {
        "descripcion": "Infarto agudo de miocardio",
        "codigos": ["I21-I22"],
    },
    "apendicitis": {
        "descripcion": "Apendicitis aguda y otras enfermedades del apéndice",
        "codigos": ["K35-K37"],
    },
    "fractura_femur": {
        "descripcion": "Fractura del fémur",
        "codigos": ["S72"],
    },
    # Grupos adicionales que también superan holgadamente las 10.000
    # internaciones; se cuentan para comparar.
    "avc": {
        "descripcion": "Accidente cerebrovascular (hemorrágico, isquémico, no especificado)",
        "codigos": ["I60-I64"],
    },
    "insuficiencia_cardiaca": {
        "descripcion": "Insuficiencia cardíaca",
        "codigos": ["I50"],
    },
    "neumonia": {
        "descripcion": "Neumonía",
        "codigos": ["J12-J18"],
    },
    "diabetes": {
        "descripcion": "Diabetes mellitus",
        "codigos": ["E10-E14"],
    },
}
GRUPO_POR_DEFECTO = "infarto"

# Columnas que se convierten a número o fecha en la base consolidada.
# El resto queda como texto (códigos: municipio, CNES, procedimiento, etc.).
COLUMNAS_NUMERICAS = [
    "VAL_SH", "VAL_SP", "VAL_TOT", "VAL_UTI", "US_TOT", "VAL_SADT", "VAL_RN",
    "VAL_ACOMP", "VAL_ORTP", "VAL_SANGUE", "VAL_SADTSR", "VAL_TRANSP",
    "VAL_OBSANG", "VAL_PED1AC", "VAL_SH_FED", "VAL_SP_FED", "VAL_SH_GES",
    "VAL_SP_GES", "VAL_UCI", "DIAS_PERM", "QT_DIARIAS", "UTI_MES_TO",
    "UTI_INT_TO", "DIAR_ACOM", "IDADE", "MORTE", "ANO_CMPT", "MES_CMPT",
    "NUM_FILHOS",
]
COLUMNAS_FECHA = ["DT_INTER", "DT_SAIDA", "NASC"]

MAX_INTENTOS = 5
ESPERA_BASE_SEG = 10

log = logging.getLogger("sih_rd")


# ---------------------------------------------------------------------------
# Grupos CID
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class GrupoCID:
    nombre: str
    codigos: tuple[str, ...]

    def mascara(self, diag: pd.Series) -> pd.Series:
        """Devuelve True para los DIAG_PRINC que pertenecen al grupo."""
        d = diag.astype("string").str.strip().str.upper().str.replace(".", "", regex=False)
        cat = d.str[:3]
        m = pd.Series(False, index=diag.index)
        for cod in self.codigos:
            cod = cod.strip().upper().replace(".", "")
            if "-" in cod:
                ini, fin = (c.strip()[:3] for c in cod.split("-", 1))
                m |= (cat >= ini) & (cat <= fin)
            else:
                m |= d.str.startswith(cod)
        return m.fillna(False).astype(bool)


def grupo_desde_texto(nombre: str, texto: str) -> GrupoCID:
    codigos = tuple(c for c in texto.replace(" ", "").split(",") if c)
    if not codigos:
        raise ValueError("El grupo CID está vacío.")
    return GrupoCID(nombre, codigos)


# ---------------------------------------------------------------------------
# Descarga con PySUS
# ---------------------------------------------------------------------------

def nombre_archivo(uf: str, ano: int, mes: int) -> str:
    return f"RD{uf}{ano % 100:02d}{mes:02d}"


def descargar_mes(uf: str, ano: int, mes: int, fuentes: list[str]) -> list[Path]:
    """Descarga (o toma de la caché) el SIH-RD de una UF y un mes.

    Devuelve la lista de archivos locales. Lista vacía = archivo no publicado.
    Prueba cada fuente en orden ("catalog" = espejo S3 de PySUS,
    "origin" = FTP del DATASUS) y reintenta con espera exponencial.
    """
    import pysus

    ultimo_error: Exception | None = None
    for fuente in fuentes:
        for intento in range(1, MAX_INTENTOS + 1):
            try:
                rutas = pysus.ftp.sih(
                    state=uf, year=ano, month=mes, group="RD",
                    source=fuente, show_progress=False,
                )
                rutas = [Path(r) for r in (rutas or [])]
                if rutas:
                    return rutas
                log.debug("%s: sin archivos en la fuente '%s'", nombre_archivo(uf, ano, mes), fuente)
                break  # no publicado en esta fuente: probar la siguiente
            except Exception as e:  # red, servidor, archivo corrupto...
                ultimo_error = e
                espera = ESPERA_BASE_SEG * 2 ** (intento - 1) + random.uniform(0, 3)
                log.warning(
                    "%s (fuente %s) intento %d/%d falló: %s. Reintento en %.0f s",
                    nombre_archivo(uf, ano, mes), fuente, intento, MAX_INTENTOS,
                    str(e).splitlines()[0][:200], espera,
                )
                if intento < MAX_INTENTOS:
                    time.sleep(espera)
    if ultimo_error is not None:
        raise ultimo_error
    return []


def leer_archivo(ruta: Path) -> pd.DataFrame:
    """Lee un archivo descargado por PySUS (Parquet, DBC o DBF)."""
    suf = ruta.suffix.lower()
    if ruta.is_dir() or suf == ".parquet":
        df = pd.read_parquet(ruta)
    elif suf in (".dbc", ".dbf"):
        from dbfread import DBF

        dbf = ruta
        if suf == ".dbc":
            from pyreaddbc import dbc2dbf

            dbf = ruta.with_suffix(".dbf")
            if not dbf.exists():
                dbc2dbf(str(ruta), str(dbf))
        df = pd.DataFrame(iter(DBF(str(dbf), encoding="iso-8859-1", char_decode_errors="replace")))
    elif suf == ".csv":
        df = pd.read_csv(ruta, dtype=str, sep=None, engine="python")
    else:
        raise ValueError(f"Formato no soportado: {ruta}")
    df.columns = [str(c).upper().strip() for c in df.columns]
    return df


# ---------------------------------------------------------------------------
# Procesamiento por archivo (con caché)
# ---------------------------------------------------------------------------

def procesar_mes(uf, ano, mes, grupo: GrupoCID, candidatos: dict[str, GrupoCID],
                 dirs: dict[str, Path], fuentes: list[str], solo_contar: bool) -> dict:
    nombre = nombre_archivo(uf, ano, mes)
    destino = dirs["intermedio"] / f"{nombre}.parquet"
    conteo_json = dirs["conteos"] / f"{nombre}.json"

    ya_filtrado = solo_contar or destino.exists()
    if ya_filtrado and conteo_json.exists():
        c = json.loads(conteo_json.read_text())
        return {"archivo": nombre, "estado": "ok (caché)", **c}

    rutas = descargar_mes(uf, ano, mes, fuentes)
    if not rutas:
        return {"archivo": nombre, "estado": "no publicado", "total_registros": 0}

    df = pd.concat([leer_archivo(r) for r in rutas], ignore_index=True)
    if "DIAG_PRINC" not in df.columns:
        raise KeyError(f"{nombre}: no tiene la columna DIAG_PRINC")

    conteos = {"total_registros": int(len(df))}
    for nom, g in candidatos.items():
        conteos[f"n_{nom}"] = int(g.mascara(df["DIAG_PRINC"]).sum())
    conteo_json.write_text(json.dumps(conteos))

    if not solo_contar:
        sel = df.loc[grupo.mascara(df["DIAG_PRINC"])].copy()
        # Todo como texto para que los archivos de distintas UF/meses se
        # concatenen sin conflictos de tipos; se tipifica al consolidar.
        sel = sel.astype("string")
        sel["UF_ARCHIVO"] = uf
        sel["ANO_ARCHIVO"] = str(ano)
        sel["MES_ARCHIVO"] = f"{mes:02d}"
        tmp = destino.with_suffix(".tmp")
        sel.to_parquet(tmp, index=False)
        tmp.replace(destino)  # escritura atómica: nunca queda un archivo a medias
        conteos[f"n_{grupo.nombre}_guardados"] = int(len(sel))

    return {"archivo": nombre, "estado": "ok", **conteos}


# ---------------------------------------------------------------------------
# Consolidación
# ---------------------------------------------------------------------------

def consolidar(dirs: dict[str, Path], grupo: GrupoCID, anos: list[int],
               filtrar_por: str, solo_ident1: bool, csv: bool) -> Path | None:
    archivos = sorted(dirs["intermedio"].glob("RD*.parquet"))
    if not archivos:
        log.error("No hay archivos intermedios para consolidar.")
        return None
    df = pd.concat((pd.read_parquet(a) for a in archivos), ignore_index=True)
    n0 = len(df)

    for c in COLUMNAS_NUMERICAS:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c].str.strip(), errors="coerce")
    for c in COLUMNAS_FECHA:
        if c in df.columns:
            df[c] = pd.to_datetime(df[c].str.strip(), format="%Y%m%d", errors="coerce")

    if filtrar_por == "internacion" and "DT_INTER" in df.columns:
        df = df[df["DT_INTER"].dt.year.isin(anos)]
    elif filtrar_por == "salida" and "DT_SAIDA" in df.columns:
        df = df[df["DT_SAIDA"].dt.year.isin(anos)]
    if solo_ident1 and "IDENT" in df.columns:
        df = df[df["IDENT"].str.strip() == "1"]

    # Duplicados exactos (p. ej. una AIH reprocesada que aparece dos veces)
    clave = [c for c in ("N_AIH", "ANO_CMPT", "MES_CMPT", "VAL_TOT") if c in df.columns]
    antes = len(df)
    if clave:
        df = df.drop_duplicates(subset=clave)
    log.info("Consolidación: %d registros leídos, %d tras filtros, %d duplicados eliminados",
             n0, antes, antes - len(df))

    sufijo = f"{min(anos)}_{max(anos)}"
    salida = dirs["base"] / f"sih_rd_{grupo.nombre}_{sufijo}.parquet"
    df.to_parquet(salida, index=False)
    if csv:
        df.to_csv(salida.with_suffix(".csv"), index=False)
    log.info("Base consolidada: %s (%d internaciones, %d columnas)", salida, len(df), df.shape[1])
    if "VAL_TOT" in df.columns and len(df):
        d = df["VAL_TOT"].describe()
        log.info("VAL_TOT (R$): media %.2f | mediana %.2f | mín %.2f | máx %.2f",
                 d["mean"], d["50%"], d["min"], d["max"])
    return salida


# ---------------------------------------------------------------------------
# Programa principal
# ---------------------------------------------------------------------------

def main() -> int:
    p = argparse.ArgumentParser(description="Descarga y filtra SIH-RD (DATASUS) con PySUS.")
    p.add_argument("--grupo", default=GRUPO_POR_DEFECTO, choices=sorted(GRUPOS_CID),
                   help="Grupo CID candidato predefinido (por defecto: %(default)s)")
    p.add_argument("--cid", default=None,
                   help='Grupo CID libre, p. ej. "K35-K37" o "I21-I22,I252". Tiene prioridad sobre --grupo')
    p.add_argument("--nombre", default=None, help="Nombre corto del grupo libre (con --cid)")
    p.add_argument("--anos", type=int, nargs="+", default=ANOS)
    p.add_argument("--meses", type=int, nargs="+", default=MESES)
    p.add_argument("--ufs", nargs="+", default=UFS)
    p.add_argument("--salida", type=Path, default=Path("datos_sih"))
    p.add_argument("--fuentes", nargs="+", default=["catalog", "origin"],
                   choices=["catalog", "origin"],
                   help="Orden de fuentes de PySUS: catalog (espejo S3) y/o origin (FTP DATASUS)")
    p.add_argument("--filtrar-por", choices=["competencia", "internacion", "salida"],
                   default="competencia")
    p.add_argument("--solo-ident1", action="store_true", help="Conservar solo AIH principales (IDENT=1)")
    p.add_argument("--solo-contar", action="store_true",
                   help="Solo contar los grupos candidatos, sin consolidar")
    p.add_argument("--borrar-crudos", action="store_true",
                   help="Borrar la caché cruda de PySUS al terminar (ahorra disco, pierde la caché)")
    p.add_argument("--csv", action="store_true", help="Además del Parquet, guardar la base en CSV")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args()

    if a.cid:
        grupo = grupo_desde_texto(a.nombre or "personalizado", a.cid)
    else:
        grupo = GrupoCID(a.grupo, tuple(GRUPOS_CID[a.grupo]["codigos"]))
    candidatos = {k: GrupoCID(k, tuple(v["codigos"])) for k, v in GRUPOS_CID.items()}
    candidatos.setdefault(grupo.nombre, grupo)

    base = a.salida.resolve()
    dirs = {
        "base": base,
        "cache": base / "cache_pysus",
        "intermedio": base / "intermedio" / grupo.nombre,
        "conteos": base / "conteos",
    }
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)

    logging.basicConfig(
        level=logging.DEBUG if a.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(sys.stdout),
                  logging.FileHandler(base / "descarga.log", encoding="utf-8")],
    )

    import pysus
    pysus.set_cache(dirs["cache"])
    log.info("PySUS %s | caché: %s", getattr(pysus, "__version__", "?"), dirs["cache"])
    log.info("Grupo '%s': %s | UF: %d | años: %s | meses: %s",
             grupo.nombre, ",".join(grupo.codigos), len(a.ufs), a.anos, a.meses)

    ahora = datetime.now()
    tareas = [(uf, ano, mes) for ano in a.anos for mes in a.meses for uf in a.ufs
              if (ano, mes) <= (ahora.year, ahora.month)]
    registro = []
    for i, (uf, ano, mes) in enumerate(tareas, 1):
        nombre = nombre_archivo(uf, ano, mes)
        try:
            r = procesar_mes(uf, ano, mes, grupo, candidatos, dirs, a.fuentes, a.solo_contar)
        except Exception as e:
            log.error("%s: falló definitivamente: %s", nombre, e)
            r = {"archivo": nombre, "estado": "error", "detalle": str(e)[:300]}
        r.update(uf=uf, ano=ano, mes=mes)
        registro.append(r)
        log.info("[%d/%d] %s -> %s (%s registros, %s del grupo)", i, len(tareas), nombre,
                 r["estado"], r.get("total_registros", "-"), r.get(f"n_{grupo.nombre}", "-"))

    reg = pd.DataFrame(registro)
    reg.to_csv(base / "registro_descargas.csv", index=False)

    # Resumen de conteos por grupo candidato
    cols_n = [c for c in reg.columns if c.startswith("n_") and not c.endswith("_guardados")]
    if cols_n:
        tot = reg[cols_n].sum().astype(int)
        resumen = pd.DataFrame({
            "grupo": [c[2:] for c in cols_n],
            "codigos_cid": [",".join(candidatos[c[2:]].codigos) for c in cols_n],
            "internaciones": tot.values,
        }).sort_values("internaciones", ascending=False)
        resumen["cumple_10000"] = resumen["internaciones"] >= 10_000
        resumen.to_csv(base / "conteo_grupos_candidatos.csv", index=False)
        log.info("Conteo por grupo candidato (AIH, archivos procesados):\n%s",
                 resumen.to_string(index=False))

    problemas = reg[reg["estado"].isin(["error", "no publicado"])]
    if len(problemas):
        log.warning("%d archivos sin datos (no publicados o con error). Vuelva a correr el "
                    "script para reintentarlos; ver registro_descargas.csv:\n%s", len(problemas),
                    problemas[["archivo", "estado"]].to_string(index=False))

    if not a.solo_contar:
        consolidar(dirs, grupo, a.anos, a.filtrar_por, a.solo_ident1, a.csv)

    if a.borrar_crudos:
        import shutil
        shutil.rmtree(dirs["cache"], ignore_errors=True)
        log.info("Caché cruda borrada.")

    return 1 if (reg["estado"] == "error").any() else 0


if __name__ == "__main__":
    sys.exit(main())
