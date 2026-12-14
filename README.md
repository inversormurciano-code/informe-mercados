# Informe diario de mercados

Cada mañana laborable, a las 06:15 hora española, genera un informe de **oro, Brent y bitcoin** y lo manda por Telegram y por correo.

Qué lleva dentro, por activo:

- **Sesgo del día** de −100 a +100, con la misma fórmula que el indicador de TradingView, para que el informe y el gráfico no se contradigan.
- **Niveles cercanos** ordenados por distancia, con esa distancia medida en ATR. Un nivel a 0,3 ATR está a tiro hoy; uno a 2 ATR es decoración.
- **Volatilidad**: ATR diario y cuánto recorrió ayer en proporción.
- **Sesión asiática**: rango de la madrugada y si se llevó el máximo o el mínimo del día anterior.
- **Volumen de ayer** en desviaciones típicas, no en porcentaje.
- **Dos escenarios** con disparador, objetivo e invalidación.
- **Frecuencias históricas** contadas sobre los últimos dos años, siempre con su número de casos.

Y arriba del todo: contexto global (dólar, bono a 10 años, futuros del S&P, VIX), la agenda del día filtrada a lo que mueve estos tres activos, y unos pocos titulares.

---

## Puesta en marcha

### 1 · Crear el repositorio

En GitHub, botón **New repository**. Ponle el nombre que quieras y márcalo como **Private**. No hace falta nada más.

### 2 · Subir los archivos

En el repositorio recién creado, **Add file → Upload files** y arrastra estos cuatro:

```
informe.py
requirements.txt
README.md
.gitignore
```

El quinto va en una carpeta, así que es más cómodo crearlo a mano: **Add file → Create new file**, y en el nombre escribe exactamente:

```
.github/workflows/informe.yml
```

Al escribir las barras, GitHub crea las carpetas solo. Pega dentro el contenido del archivo `informe.yml` y dale a **Commit**.

### 3 · Crear el bot de Telegram

1. En Telegram busca **@BotFather** y mándale `/newbot`.
2. Te pide un nombre y un usuario que acabe en `bot`. Al terminar te da un **token** largo: guárdalo.
3. Busca tu bot por su nombre de usuario, ábrelo y dale a **Start**. Este paso es obligatorio: un bot no puede escribirte si tú no le has hablado antes.
4. Para saber tu **chat id**, abre en el navegador:
   `https://api.telegram.org/bot<TU_TOKEN>/getUpdates`
   Busca `"chat":{"id":123456789`. Ese número es tu chat id.

### 4 · Contraseña de aplicación de Gmail

Si quieres el informe también por correo:

1. En tu cuenta de Google tiene que estar activada la verificación en dos pasos.
2. Entra en **Contraseñas de aplicaciones** y crea una.
3. Te da dieciséis letras. Esa es la clave, no la de tu correo.

Si prefieres solo Telegram, sáltate este paso: el script detecta que no hay configuración de correo y sigue sin él.

### 5 · Guardar las claves en GitHub

En el repositorio: **Settings → Secrets and variables → Actions → New repository secret**. Una por una:

| Nombre | Qué es |
|---|---|
| `TELEGRAM_TOKEN` | El token de BotFather |
| `TELEGRAM_CHAT_ID` | Tu chat id |
| `SMTP_USUARIO` | Tu correo de Gmail |
| `SMTP_CLAVE` | La contraseña de aplicación de dieciséis letras |
| `CORREO_DESTINO` | A dónde lo mandas, normalmente tu mismo correo |

Son secretos de verdad: una vez guardados, ni tú puedes volver a leerlos, y no aparecen en los registros.

### 6 · Probarlo

Pestaña **Actions**, elige **Informe diario de mercados**, botón **Run workflow**. En lanzamiento manual se salta la comprobación de la hora, así que lo recibes en un minuto.

Si algo falla, el registro de esa ejecución te dice qué. Los avisos que empiezan por `[aviso]` no son errores fatales: el informe se manda igualmente sin esa parte.

---

## Ajustes

Todo lo editable está al principio de `informe.py`:

- **`ACTIVOS`** — qué se sigue. `precio` es de dónde salen los niveles y `volumen` de dónde sale el volumen, que no siempre es el mismo sitio: el oro al contado no trae volumen y el futuro sí.
- **`ASIA_INICIO` y `ASIA_FIN`** — el tramo que cuenta como sesión asiática, en hora local. Por defecto de 0 a 8.
- **`NIVELES_MOSTRAR`** — cuántos niveles por lado. Cinco arriba y cinco abajo.
- **`CAL_CLAVES`** — las palabras que hacen que un evento del calendario se considere relevante.
- **`RSS`** — las fuentes de titulares.

La hora de envío se cambia en `.github/workflows/informe.yml`. Hay dos crones a propósito, uno para el horario de invierno y otro para el de verano, y el script descarta el que no toca comparando con `HORA_LOCAL`.

---

## Dos avisos honestos

**Los precios no son los de tu bróker.** Vienen de Yahoo Finance. El oro al contado de Yahoo se parece bastante al de OANDA, pero el Brent de futuros tiene su propia diferencia con el CFD. Para operar, los niveles buenos son los del indicador de TradingView sobre tu símbolo; los de aquí sirven para hacerse el mapa, no para poner la orden al tick.

**`yfinance` no es una API oficial.** Funciona bien y es gratis, pero se rompe de vez en cuando cuando Yahoo cambia algo. Si un día el informe llega con "sin datos" en un activo, suele arreglarse actualizando la librería: cambia la línea de `requirements.txt` a `yfinance` a secas para que coja siempre la última.
