# Pruebas del modulo de texto (Taller 4). Usan textos pequenos escritos aqui:
# nunca la base de la entrega ni los sitios web.
raiz <- if (file.exists("../../texto.R")) "../.." else "."
source(file.path(raiz, "texto.R"), encoding = "UTF-8")

test_that("la normalizacion quita HTML, tildes y mayusculas y deja las unidades juntas", {
  x <- "<p>CREMA &Aacute;spera L'Oréal <b>1,5 L</b></p>"
  expect_equal(normalizar_texto(x), "crema aspera loreal 1500ml")
  # dos escrituras del mismo anuncio quedan iguales
  expect_equal(normalizar_texto("Shampoo Pantene PRO-V 400ML"),
               normalizar_texto("shampoo  pantene pro v x 400 ml"))
  # los emojis desaparecen
  expect_equal(normalizar_texto("Crema \U0001F600 hidratante"), "crema hidratante")
  # la lista de stopwords no quita las palabras que cambian el producto
  expect_equal(t_stopwords("crema sin fragancia para el bebe"), "crema sin fragancia para bebe")
  # un NA no rompe nada
  expect_equal(normalizar_texto(NA_character_), "")
})

test_that("el contenido de un paquete multiple se multiplica y se normaliza a ml, g o unidad", {
  p <- parsear_contenido("Pack x 3 de 200 g")
  expect_equal(p$cantidad_unidad, 200); expect_equal(p$unidades, 3)
  expect_equal(p$cantidad_total, 600);  expect_equal(p$medida, "g")
  p <- parsear_contenido(c("3 x 200 ml", "2 unidades de 400 g", "Crema 1,5 L", "Locion 1.000 ml",
                           "Caja x 30 tabletas", "Lubriderm FPS 15 x 400 ml", "Crema 200ml x3"))
  expect_equal(p$cantidad_total, c(600, 800, 1500, 1000, 30, 400, 600))
  expect_equal(p$medida, c("ml", "g", "ml", "ml", "unidad", "ml", "ml"))
  expect_equal(p$unidades, c(3, 2, 1, 1, 1, 1, 3))
  # sin cantidad en el texto no se inventa: queda NA
  p <- parsear_contenido(c("Crema hidratante piel seca", NA))
  expect_true(all(is.na(p$cantidad_total)) && all(is.na(p$medida)))
})

test_that("las escrituras de una misma marca se unifican y marcas distintas no se mezclan", {
  g <- construir_gazetteer_marcas(c("L'Oréal", "LOREAL", "loreal paris", "Nivea", "NIVEA",
                                    "Lubriderm", "Eucerin", "Eucerin", NA, ""))
  u <- unificar_marcas(c("LOREAL", "L'Oréal Paris", "Nivea", "Lubriderm"), g)
  expect_equal(u[1], u[2])
  expect_equal(length(unique(u)), 3)          # loreal, nivea, lubriderm
  expect_true(is.na(unificar_marcas("Otra marca", g)))
  # la marca se encuentra dentro del texto del anuncio
  txt <- normalizar_texto(c("Crema NIVEA soft 200 ml", "Locion corporal sin marca conocida"))
  m <- extraer_marca(txt, g)
  expect_equal(m$marca[1], "nivea"); expect_true(is.na(m$marca[2]))
})

test_that("la variante deja lo que distingue al producto", {
  txt <- normalizar_texto("Lubriderm crema corporal humectacion diaria piel seca x 400 ml")
  expect_equal(extraer_variante(txt, "lubriderm"), "humectacion diaria piel seca")
  # el texto sin variante da NA y no se completa con otra cosa
  expect_true(is.na(extraer_variante(normalizar_texto("Nivea crema corporal 200 ml"), "nivea")))
})

test_that("el texto del documento no repite la presentacion ni la marca si el nombre ya las dice", {
  d <- armar_texto_documento(c("Crema Nivea 200 ml", "Crema suave"), c("200 ml", "200 ml"), c("Nivea", "Nivea"))
  expect_equal(d[1], "Crema Nivea 200 ml")
  expect_equal(d[2], "Crema suave 200 ml Nivea")
})

test_that("evaluar_atributos cuenta aciertos y reporta los errores", {
  pred <- data.frame(id_anuncio = 1:3, marca = c("nivea", "eucerin", NA),
                     cantidad_total = c(200, 400, NA), medida = c("ml", "ml", NA),
                     unidades = c(1, 1, NA), variante = c("soft", "urea", NA),
                     nombre_original = c("a", "b", "c"), stringsAsFactors = FALSE)
  ref <- data.frame(id_anuncio = 1:3, ref_marca = c("Nivea", "Cetaphil", NA),
                    ref_cantidad_unidad = c(200, 400, NA), ref_medida = c("ml", "ml", NA),
                    ref_unidades = c(1, 1, NA), ref_variante = c("soft", "urea", NA),
                    stringsAsFactors = FALSE)
  ev <- evaluar_atributos(pred, ref)
  expect_equal(ev$resumen$correctos[ev$resumen$atributo == "marca"], 2)
  expect_equal(ev$resumen$correctos[ev$resumen$atributo == "contenido_total_y_medida"], 3)
  expect_equal(nrow(ev$errores), 1)
  expect_equal(ev$errores$id_anuncio, 2)
})
