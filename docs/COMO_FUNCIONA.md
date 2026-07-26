# 🧠 Cómo funciona por dentro (for dummies)

Aquí explicamos la lógica de trading sin tecnicismos. Si entiendes esto, entiendes el 90% del proyecto.

---

## El juego que estamos jugando

Cada 5 minutos, Polymarket abre una "ronda": **¿Bitcoin cerrará por encima o por debajo del precio que tenía al empezar la ronda?**

- Ese precio de inicio se llama **"precio a vencer"**.
- Puedes apostar **SUBE** (cerrará por encima) o **BAJA** (cerrará por debajo).
- Cada lado tiene un precio entre 0 y 1. Si SUBE cuesta 0.60, significa que el mercado cree que hay ~60% de probabilidad de que suba. Si aciertas, cada $0.60 apostado te devuelve $1.00.

---

## Los 4 pasos de cada decisión

### 1️⃣ Mirar el mercado
El bot recibe en vivo:
- El **precio de Bitcoin** desde Binance (velas de 1 y 5 minutos, ticks por segundo, flujo de compra/venta).
- Los **precios de apuesta** y el **libro de órdenes** desde Polymarket.
- El **oráculo oficial** (Chainlink), que es contra lo que Polymarket paga de verdad.

### 2️⃣ Calcular una probabilidad
Toda esa información se convierte en **22 "señales"** (features): RSI, MACD, volatilidad, momentum, cuánto se movió BTC en el slot, cuántos segundos quedan, el desbalance del libro de órdenes, etc.

Un modelo de inteligencia artificial (**XGBoost**) toma esas 22 señales y produce un número: *"creo que hay 63% de probabilidad de que suba"*.

Ese número pasa por una **calibración** que lo hace honesto: nos aseguramos de que cuando el modelo dice "63%", de verdad acierte ~63% de las veces (los modelos crudos tienden a ser demasiado confiados).

### 3️⃣ Comparar contra el mercado
Aquí está el corazón del negocio:

```
ventaja = lo que cree el modelo − lo que cobra el mercado − comisiones
```

**Ejemplo:** el modelo ve 63% de que suba, pero el mercado vende "SUBE" a 0.54 (como si fuera 54%). Hay una **ventaja de ~9%**. Vale la pena apostar.

Si no hay diferencia suficiente (o el mercado ya cobra lo justo), el bot **espera**. No apostar también es una decisión inteligente.

### 4️⃣ Apostar con cabeza (o esperar)
Si hay ventaja, el bot calcula **cuánto** apostar con el **Criterio de Kelly** (a la mitad, por seguridad): apuesta más cuando la ventaja es grande, menos cuando es chica, siempre como un % de tu saldo.

Luego coloca la orden en Polymarket — primero como "maker" (sin comisión), y si nadie la toma, cruza el spread como "taker" solo si la ventaja aún paga la comisión.

---

## 🔁 Lo más importante: la medición honesta

La mayoría de los bots de trading se engañan a sí mismos: declaran victorias que no ocurrieron. Este proyecto tuvo ese bug **tres veces**, y por eso construimos una defensa:

**Cada resultado se verifica contra la vela real de Binance del slot exacto.** Si nuestro registro no coincide con la realidad, gana la realidad. El sistema no puede mentirse.

Esto suena obvio pero es raro y crucial. Gracias a esto descubrimos que un "68% de aciertos" era en realidad ~51% — una moneda al aire disfrazada. Sin esta verificación, habríamos perdido dinero real creyendo que ganábamos.

---

## 🛡️ Las capas de seguridad

Antes de arriesgar un solo dólar real, el sistema aplica:

| Protección | Qué hace |
|---|---|
| **Modo práctica por defecto** | Arranca sin arriesgar dinero real, siempre. |
| **Tope por apuesta** | Nunca más de $X en una sola apuesta (configurable). |
| **% máximo del saldo** | Nunca más del 10% del saldo en una apuesta. |
| **Freno automático** | Si las pérdidas superan un umbral, deja de operar. |
| **Filtro de mercado plano** | No apuesta si BTC casi no se mueve (el costo supera la ventaja). |
| **Regla de tiempo** | No apuesta en el último minuto (sería casi al azar). |
| **Piloto automático** | Pasa a dinero real solo con evidencia verificada, y vuelve a práctica si cae. |
| **Instancia única** | Imposible que corran dos copias y dupliquen órdenes. |

---

## 🤖 El piloto automático

Si lo activas, el sistema decide solo cuándo usar dinero real:

- **Sube a real** cuando las últimas 150 apuestas verificadas sostienen ≥57% de aciertos y PnL positivo.
- **Vuelve a práctica** si las apuestas recientes caen por debajo del 50%, o si salta el freno de seguridad.
- Espera 6 horas antes de reintentar, para no andar cambiando de un lado a otro.

Todo cambio se narra en el panel de **Actividad en vivo** con su razón.

---

## 🧭 La conclusión honesta

Después de todo esto, la respuesta que dieron los datos es: **el mercado de BTC 5min es eficiente.** El sistema mide ~51% de aciertos — no hay ventaja que sacar consistentemente.

Eso no es un fracaso del código. Es la respuesta correcta, obtenida con rigor. Un sistema que **sabe** que no tiene ventaja (y no arriesga tu dinero por ello) vale más que uno que se engaña. Ese es el verdadero logro de este proyecto.
