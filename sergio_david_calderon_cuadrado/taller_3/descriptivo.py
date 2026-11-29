#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on Sat Nov 28 20:31:37 2026

@author: dave7177
"""


# %% Cargar df
import pandas as pd
df = pd.read_csv("sih_rd_personalizado_2024_2025.csv")
# df = df.sample(n=100, random_state=1921)

# %% Explorar
df.describe()

# %% info
df.info()

# %% Limpieza
# df = df.dropna()
df.head()

# %%
# ============================================================
# PASO 3. DESCRIBIR LAS VARIABLES
# ============================================================

# Construir una tabla resumen para cada variable.
descripcion_variables = pd.DataFrame({
    "tipo_de_dato": df.dtypes.astype(str),
    "observaciones_disponibles": df.notna().sum(),
    "valores_faltantes": df.isna().sum(),
    "porcentaje_faltante": df.isna().mean().mul(100).round(2),
    "valores_unicos": df.nunique(dropna=True)
})

# Identificar variables numéricas y categóricas.
variables_numericas = df.select_dtypes(
    include=["number"]
).columns.tolist()

variables_categoricas = df.select_dtypes(
    include=["object", "category"]
).columns.tolist()

print("\nVARIABLES NUMÉRICAS")
print(variables_numericas)

print("\nVARIABLES CATEGÓRICAS")
print(variables_categoricas)

# Mostrar un resumen estadístico de las variables numéricas.
if variables_numericas:
    print("\nRESUMEN DE VARIABLES NUMÉRICAS")
    df[variables_numericas].describe().T

# Mostrar algunos valores de las variables categóricas.
print("\nEJEMPLOS DE CATEGORÍAS")

for columna in variables_categoricas:
    ejemplos = df[columna].dropna().astype(str).unique()[:10]

    print(f"\n{columna}:")
    print(ejemplos)

# %%
df.to_csv("base_muestra.csv", sep=",", index=False, encoding="utf-8")

# %%
df["UF_ARCHIVO"].dropna().astype(str).unique()
df["ANO_CMPT"].dropna().astype(str).unique()
df["MES_CMPT"].dropna().astype(str).unique()

# %% verificacion de conteo
conteo = (
    df.groupby(["UF_ARCHIVO", "ANO_CMPT", "MES_CMPT"])
      .size()
      .reset_index(name="TOTAL_REGISTROS")
      .sort_values(["UF_ARCHIVO", "ANO_CMPT", "MES_CMPT"])
)
# conteo.to_csv("conteo.csv", sep=",", index=False, encoding="utf-8")

# %%

# %%

# %%

# %%

# %%

# %%

# %%

# %%

# %%

# %%