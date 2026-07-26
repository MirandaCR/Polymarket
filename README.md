<p align="center">
  <img src="docs/img/banner.svg" alt="BitBin Quant Trader" width="100%">
</p>

<h1 align="center">BitBin Quant Trader</h1>

<p align="center">
  <b>Un bot de trading cuantitativo que apuesta (o simula apostar) si el precio de Bitcoin sube o baja<br>
  en ventanas de 5 minutos en Polymarket — con un dashboard en vivo que explica todo en palabras simples.</b>
</p>

<p align="center">
  <code>Python</code> · <code>FastAPI</code> · <code>XGBoost</code> · <code>Next.js</code> · <code>medición honesta triple-fuente</code>
</p>

---

## ⚠️ Léete esto primero (sin humo)

Este es un **proyecto de investigación y aprendizaje**, no una máquina de hacer dinero. De hecho, la conclusión honesta después de semanas de trabajo y miles de apuestas medidas correctamente es esta:

> **El mercado de Bitcoin a 5 minutos en Polymarket es casi perfectamente eficiente.** Medido con rigor, el sistema acierta ~51% de las veces — estadísticamente, una moneda al aire. Ningún modelo, por sofisticado que sea, le gana consistentemente a un mercado justo.

**¿Entonces para qué existe este repo?** Porque el valor no está en el PnL, está en la **ingeniería honesta**: un sistema que sabe cuándo *no* tiene ventaja es mucho más valioso que uno que se engaña a sí mismo. Este proyecto demuestra cómo construir un bot de trading que:

- Mide sus resultados contra la realidad (Binance) en vez de creerse sus propios números.
- Se protege solo con múltiples capas de seguridad antes de arriesgar dinero real.
- Explica cada decisión en lenguaje llano, para que cualquiera entienda qué está pasando.

**No uses esto con dinero que no puedas perder.** Arranca siempre en modo práctica.

---

## 📚 Documentación

| Documento | Para qué |
|---|---|
| [Guía de instalación](docs/INSTALACION.md) | Ponerlo a correr en tu compu paso a paso |
| [Cómo funciona por dentro](docs/COMO_FUNCIONA.md) | La lógica de trading explicada for dummies |
| [Historia del proyecto](docs/HISTORIA.md) | Los bugs que encontramos y qué aprendimos |

---

## 🤔 ¿Qué es esto, en cristiano?

Imagina un juego que se repite cada 5 minutos: **"¿Bitcoin va a estar más arriba o más abajo dentro de 5 minutos?"**. Polymarket es un mercado real donde la gente apuesta a eso con dinero. Cada lado (SUBE / BAJA) tiene un precio entre 0 y 1 que refleja qué tan probable cree la gente que es cada resultado.

**BitBin** es un robot que:

1. **Mira** el precio de Bitcoin en vivo (desde Binance) y los precios de las apuestas (desde Polymarket).
2. **Calcula** con un modelo de inteligencia artificial (XGBoost) qué tan probable es que suba o baje.
3. **Compara** su cálculo contra lo que cobra el mercado. Si el robot cree que hay 63% de que suba, pero el mercado lo vende como si fuera 54%, ahí hay una "ventaja" y apuesta.
4. **Verifica** después, contra la realidad de Binance, si acertó — sin trucos ni autoengaños.

Todo esto lo hace **solo, cada 5 segundos**, y te lo cuenta en un dashboard bonito y en español.

<p align="center">
  <img src="docs/img/dashboard.svg" alt="Dashboard de BitBin Quant Trader" width="100%">
</p>

---

## 🏗️ Cómo funciona (una ronda completa)

<p align="center">
  <img src="docs/img/arquitectura.svg" alt="Arquitectura del sistema" width="100%">
</p>

En palabras simples:

1. **Datos en vivo** → El bot recibe el precio de Bitcoin (Binance), los precios de apuesta (Polymarket) y el oráculo oficial (Chainlink).
2. **Features** → Convierte todo eso en 22 "señales" a distintas escalas de tiempo (desde 15 segundos hasta indicadores de 5 minutos).
3. **Motores de decisión** → Un modelo de IA calcula la probabilidad. (Hay un segundo motor experimental, "lead-lag", en modo observación porque se demostró que no tiene ventaja real.)
4. **Decisión** → `ventaja = lo que cree el modelo − lo que cobra el mercado − comisiones`. Si la ventaja supera el umbral, apuesta un tamaño calculado con el **Criterio de Kelly** (a la mitad, por seguridad). Si no, **espera** — no apostar también es una decisión.
5. **Resolución** → Cuando termina la ronda, mide el resultado contra la realidad y aprende de él.

---

## ✨ Lo que hace bien (features)

- 🧠 **Modelo XGBoost auto-entrenable** — aprende de datos históricos (6 meses de Binance) y se re-entrena solo con cada tanda de rondas reales.
- 🎯 **Calibración honesta** — las probabilidades significan lo que dicen (un "63%" gana de verdad ~63% de las veces).
- 🔁 **Medición triple-fuente** — cada resultado se valida contra Binance; el sistema no puede engañarse a sí mismo.
- 🤖 **Piloto automático** — pasa solo a dinero real *únicamente* si hay evidencia verificada de ventaja, y vuelve solo a práctica si el rendimiento cae.
- 🛡️ **Múltiples capas de seguridad** — tope por apuesta, límite de saldo, freno automático (circuit breaker), filtro de mercado plano, instancia única.
- 📊 **Dashboard "for dummies"** — todo explicado en español simple, con tooltips en cada número.
- 🌊 **Gráfico estilo TradingView** — velas en vivo multi-timeframe (1m / 5m / 15m) + pulso por segundo.

---

## 🧰 Stack tecnológico

| Capa | Tecnología |
|---|---|
| **Backend** | Python 3.12, FastAPI, WebSockets |
| **Modelo** | XGBoost, scikit-learn (calibración isotónica) |
| **Datos** | Binance (WebSocket + REST), Polymarket CLOB, Chainlink (Web3) |
| **Ejecución** | py-clob-client-v2 (maker + taker) |
| **Frontend** | Next.js 16, React, Zustand, lightweight-charts, Tailwind |

---

## 🚀 Instalación rápida

> Guía detallada en [docs/INSTALACION.md](docs/INSTALACION.md). Versión corta:

```bash
# 1. Clonar
git clone https://github.com/MirandaCR/BitcoinBinary_Polymarket.git
cd BitcoinBinary_Polymarket

# 2. Backend (Python 3.12)
pip install -r requirements.txt

# 3. Frontend
cd frontend && npm install && cd ..

# 4. Configurar (copia la plantilla y rellena tus datos)
cp .env.example .env
#   -> edita .env. Para modo PRÁCTICA no necesitas claves de wallet.

# 5. Entrenar el modelo inicial (opcional, ~5 min)
python pretrain.py

# 6. Arrancar todo (backend + frontend)
python start.py
```

Luego abre **http://localhost:3000** en tu navegador.

> **Importante:** arranca siempre en **modo práctica** (por defecto). El dinero real solo se activa manualmente y con confirmación.

---

## ⚙️ Configuración

Todo se controla desde el archivo `.env` (copia `.env.example`). Para **modo práctica** no necesitas ninguna clave — funciona con datos públicos gratuitos.

Para **dinero real** necesitas una wallet de Polygon con USDC y las credenciales del CLOB de Polymarket. **Nunca subas tu `.env` a ningún lado** — ya está en el `.gitignore`.

---

## 📁 Estructura del proyecto

```
BitcoinBinary_Polymarket/
├── main.py                 # Punto de entrada del backend
├── start.py                # Supervisor: arranca backend + frontend juntos
├── pretrain.py             # Genera datos históricos y entrena el modelo
├── train_model.py          # Re-entrenamiento manual del modelo
├── requirements.txt
├── src/
│   ├── orchestrator.py     # El cerebro: coordina todo el ciclo de trading
│   ├── config.py           # Todos los parámetros y límites de seguridad
│   ├── engine/             # Features, modelo XGBoost, motor lead-lag
│   ├── feeds/              # Conexiones a Binance, Polymarket, Chainlink
│   ├── execution/          # Ejecución de órdenes (maker/taker)
│   ├── api/                # Servidor FastAPI + WebSocket
│   └── ...
├── frontend/               # Dashboard en Next.js
└── docs/                   # Documentación e imágenes
```

---

## 🔒 Seguridad y privacidad

- El `.env` (con tu clave privada y API keys) **nunca** se sube — está bloqueado en `.gitignore`.
- Los datos de tu trading (`data/`, `logs/`, `models/`) tampoco se suben (son privados y regenerables).
- El bot **arranca en modo práctica** por defecto tras cada reinicio, por seguridad.
- Múltiples límites duros protegen tu dinero real: tope por apuesta, % máximo del saldo, y un freno automático si las pérdidas superan un umbral.

---

## 🧭 Limitaciones honestas

- **Este mercado específico (BTC 5min) es eficiente.** El sistema, medido correctamente, no le saca ventaja consistente. Esto no es un bug: es la realidad de los mercados de predicción líquidos de corto plazo.
- El modelo valida ~63% en datos históricos pero da ~51% en vivo — la diferencia es optimismo dentro de la muestra, no ventaja real.
- **Dónde sí podría haber ventaja** (no implementado aún): mercados menos líquidos, horizontes más largos, o arbitraje entre distintos venues. El sistema es portable a esos casos.

---

## 📜 Licencia

MIT. Úsalo, apréndelo, modifícalo. Pero recuerda: **es educativo, no consejo financiero.** Nadie te garantiza que ganes dinero — de hecho, este mismo proyecto demuestra lo difícil que es.

---

<p align="center">
  <sub>Construido con rigor y honestidad. El mejor sistema de trading es el que sabe cuándo no tiene ventaja.</sub>
</p>
