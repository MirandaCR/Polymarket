# 📖 Historia del proyecto: los bugs que nos enseñaron todo

Este documento cuenta el viaje real del proyecto — no la versión de marketing, sino lo que de verdad pasó. Es la parte más valiosa, porque cada error nos enseñó algo.

---

## El sueño inicial

Empezó como "MIROFISH": un bot que combinaba indicadores técnicos, un grafo de relaciones, y **dos modelos de lenguaje (DeepSeek V3 y R1)** que "razonaban" sobre cada apuesta. Sonaba impresionante. Casi nada de eso sobrevivió — y esa es una buena historia.

---

## Lección 1: la IA conversacional era ruido

Los dos LLM re-procesaban los mismos números que el modelo ya veía, con 3-7 segundos de latencia y resultados no deterministas. **Los quitamos.** El grafo también resultó ser un resumen de autocorrelación con nombre elegante. Fuera.

La decisión quedó **100% cuantitativa**: features → modelo → ventaja vs mercado → tamaño Kelly. Todo medible, todo auditable.

---

## Lección 2: "gana en práctica, pierde en real"

El sistema mostraba +$700 en práctica pero perdía en dinero real. El culpable: un **precio de referencia congelado**. El endpoint de precios de Polymarket servía el mismo valor durante minutos, corrompiendo el cálculo de ganó/perdió. En práctica esto creaba victorias falsas que se acumulaban; en real, el dinero verdadero no mentía.

**El fix:** leer el oráculo (Chainlink) directamente, y validar contra Binance.

---

## Lección 3: el freno de seguridad no frenaba

El "circuit breaker" avisaba que la pérdida superaba el límite... pero nunca detenía el trading, por dos bugs simultáneos. Se arregló. Un sistema de seguridad que no funciona es peor que no tenerlo, porque da falsa confianza.

---

## Lección 4: el dinero real y la carrera de modos

Al cambiar a dinero real a mitad de una evaluación, una apuesta se dimensionó con el saldo de práctica ($128) pero se ejecutó con la wallet real ($25) — **62% de la cuenta en una sola apuesta.** Añadimos un "candado de época" que invalida cualquier decisión si el modo cambia a mitad de camino, más un tope absoluto en dólares.

---

## Lección 5 (la grande): el "68%" era una ilusión

Construimos un motor "lead-lag" que detectaba cuando Bitcoin ya se había movido pero Polymarket aún no repreciaba. Mostraba un **68% de aciertos y +$921**. Parecía el santo grial.

Pero la wallet real **bajó $9**. La verificación independiente contra Binance reveló la verdad: **51% real — una moneda al aire.** El motor apostaba a picos que se revertían, y nuestra medición capturaba el pico en vez del cierre real. **Confirmación circular.**

Lo detuvimos con $9 perdidos en vez de $200, gracias a la disciplina de verificar antes de creer.

---

## Lección 6 (la que lo cambió todo): 12% de las respuestas estaban mal

Investigando el bug del lead-lag, descubrimos que el "precio a vencer" que usábamos para resolver estaba ligeramente rancio. Consecuencia: **el 12% de las 20,920 filas de entrenamiento tenían la respuesta invertida.**

El modelo llevaba **meses aprendiendo de respuestas equivocadas 1 de cada 8 veces.** Por eso nunca pasaba del 56% y "casi no operaba" — con datos sucios, la calibración aplastaba toda señal.

Re-etiquetamos los 20,920 ejemplos contra la realidad de Binance y re-entrenamos. El modelo saltó a **63% en validación** y empezó a generar señales de verdad.

---

## La conclusión honesta

Aquí viene lo incómodo: ese 63% de validación dio **51% en vivo**. La diferencia es **optimismo dentro de la muestra** — el modelo se ajusta bien al pasado pero no predice el futuro, porque **el mercado de BTC 5min es genuinamente eficiente.**

No es un fracaso. Es la respuesta correcta:

> **Los mercados de predicción líquidos de corto plazo son casi imposibles de vencer.** Cientos de bots sofisticados compiten por la misma migaja de ventaja, y la borran.

---

## Lo que de verdad construimos

No una máquina de dinero. Algo mejor: un sistema que **mide la verdad y no se engaña**. En un mundo lleno de bots que declaran ganancias fantasma, construimos uno que dice "esto es una moneda al aire" cuando lo es — y protege tu dinero por ello.

Las tres cosas que hacen a este proyecto especial:

1. **Medición triple-fuente** que caza sus propios errores.
2. **Calibración honesta** para que las probabilidades no mientan.
3. **Múltiples capas de seguridad** que impiden arriesgar dinero sin evidencia.

Si algún día apuntas este sistema a un mercado **menos eficiente** (horizontes largos, mercados de nicho, arbitraje entre venues), toda esta infraestructura honesta se reutiliza — y ahí sí podría haber ventaja real. Pero eso es otra historia.

---

*Moraleja: el mejor sistema de trading no es el que promete ganancias. Es el que sabe cuándo no tiene ventaja — y te lo dice a la cara.*
