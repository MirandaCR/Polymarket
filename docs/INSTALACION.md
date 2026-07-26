# 🚀 Guía de instalación (paso a paso, for dummies)

Esta guía te lleva de cero a tener el sistema corriendo en tu computadora, aunque no seas programador. Léela con calma.

---

## ✅ Lo que necesitas antes de empezar

1. **Python 3.12** — el lenguaje del backend. [Descárgalo aquí](https://www.python.org/downloads/). Al instalarlo en Windows, marca la casilla **"Add Python to PATH"**.
2. **Node.js 20+** — para el dashboard. [Descárgalo aquí](https://nodejs.org/).
3. **Git** — para descargar el código. [Descárgalo aquí](https://git-scm.com/).

Para verificar que quedaron instalados, abre una terminal y escribe:

```bash
python --version    # debe decir 3.12.x
node --version      # debe decir v20.x o mayor
git --version
```

---

## 📥 Paso 1 — Descargar el código

```bash
git clone https://github.com/MirandaCR/BitcoinBinary_Polymarket.git
cd BitcoinBinary_Polymarket
```

---

## 🐍 Paso 2 — Instalar el backend (Python)

```bash
pip install -r requirements.txt
```

Esto instala todas las librerías que el bot necesita. Puede tardar unos minutos.

> **Tip:** si quieres mantener las librerías aisladas (recomendado), crea un "entorno virtual" primero:
> ```bash
> python -m venv .venv
> # Windows:  .venv\Scripts\activate
> # Mac/Linux: source .venv/bin/activate
> pip install -r requirements.txt
> ```

---

## 🖥️ Paso 3 — Instalar el dashboard (frontend)

```bash
cd frontend
npm install
cd ..
```

---

## ⚙️ Paso 4 — Configurar

Copia la plantilla de configuración:

```bash
# Windows
copy .env.example .env
# Mac/Linux
cp .env.example .env
```

Abre el archivo `.env` con cualquier editor de texto.

- **Para modo PRÁCTICA** (recomendado para empezar): **no necesitas cambiar nada.** El bot funciona con datos públicos gratuitos y dinero virtual.
- **Para dinero real**: tendrás que rellenar tus claves de wallet y de Polymarket. **Nunca compartas ni subas este archivo.**

---

## 🧠 Paso 5 — Entrenar el modelo (opcional)

El bot puede funcionar con reglas simples, pero para usar el modelo de IA entrenado, ejecuta:

```bash
python pretrain.py
```

Esto descarga ~6 meses de historia de Bitcoin y entrena el modelo. Tarda unos 5 minutos. Si te lo saltas, el bot usa un modelo de respaldo hasta que junte suficientes datos propios.

---

## ▶️ Paso 6 — ¡Arrancar!

```bash
python start.py
```

Este comando arranca el backend y el dashboard juntos, y los vigila (si algo se cae, lo revive solo).

Cuando veas el mensaje de "listo", abre tu navegador en:

### 👉 http://localhost:3000

Ahí verás el dashboard en vivo. **Arranca en modo práctica** — no arriesga dinero real.

Para detenerlo todo, vuelve a la terminal y presiona `Ctrl + C`.

---

## ❓ Problemas comunes

| Problema | Solución |
|---|---|
| `python no se reconoce` | Reinstala Python marcando "Add to PATH", o usa `py` en vez de `python` en Windows. |
| El puerto 8888 o 3000 está ocupado | Otro programa lo usa. Ciérralo, o el sistema te avisará con un mensaje claro. |
| El dashboard no carga | Espera ~30 segundos tras arrancar; el frontend tarda en compilar la primera vez. |
| Errores de conexión a Binance | Puede ser tu red o un bloqueo geográfico; el sistema reintenta solo con hosts alternativos. |

---

## 🔐 Recordatorio de seguridad

- El bot **siempre arranca en modo práctica**. Pasar a dinero real es manual y con confirmación.
- Tu archivo `.env` con claves privadas **nunca** se sube a GitHub (está bloqueado).
- Empieza siempre practicando. Mira la fila **"Medición confiable"** del dashboard: si no muestra ventaja sostenida, no arriesgues dinero real.
