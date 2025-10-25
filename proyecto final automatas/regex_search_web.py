#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
regex_search_web.py
----------------------------------------------------
Aplicación web ligera (sin dependencias externas) para buscar coincidencias
de expresiones regulares en texto proveniente de:
    • un archivo cargado desde el navegador (se procesa de lado del cliente),
    • una URL (descargada por el servidor),
    • o texto ingresado manualmente.

Dos modos de visualización:
    • Lista de coincidencias con número de línea y posiciones.
    • Texto marcado con <mark> y líneas numeradas.

Ejecución:
    python3 regex_search_web.py
    Luego abrir http://localhost:8000 en el navegador.
"""

from __future__ import annotations

import html
import json
import re
import socket
import ssl
import traceback
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Tuple

DEFAULT_PORT = 8000
DEFAULT_HOST = "0.0.0.0"  # 0.0.0.0 permite acceso desde red local, 127.0.0.1 solo localhost
MAX_TEXT_SIZE = 3 * 1024 * 1024


def normalize_url_for_download(url: str) -> str:
    """Convierte enlaces de Google Drive a URLs de descarga directa."""
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return url

    host = parsed.netloc.lower()
    if host in {"drive.google.com", "docs.google.com"}:
        query_params = urllib.parse.parse_qs(parsed.query)
        path_parts = [part for part in parsed.path.split("/") if part]
        file_id = ""

        if len(path_parts) >= 3 and path_parts[0] == "file" and path_parts[1] == "d":
            file_id = path_parts[2]
        else:
            file_id = (query_params.get("id") or [""])[0]

        if file_id:
            base = "https://drive.google.com/uc"
            query_items = {"export": "download", "id": file_id}
            resourcekey = (query_params.get("resourcekey") or [""])[0]
            if resourcekey:
                query_items["resourcekey"] = resourcekey
            normalized = f"{base}?{urllib.parse.urlencode(query_items)}"
            return normalized
    return url


def parse_js_style_pattern(raw: str) -> Tuple[str, int]:
    """Parsea patrones estilo JavaScript (/regex/flags) y retorna el patrón y flags de Python."""
    pattern = raw
    flags = 0
    stripped = raw.strip()
    if len(stripped) >= 2 and stripped.startswith("/") and stripped.count("/") >= 2:
        last_slash = stripped.rfind("/")
        if last_slash > 0:
            body = stripped[1:last_slash]
            flag_str = stripped[last_slash + 1 :]
            pattern = body
            for flag in flag_str:
                if flag == "i":
                    flags |= re.IGNORECASE
                elif flag == "m":
                    flags |= re.MULTILINE
                elif flag == "s":
                    flags |= re.DOTALL
                elif flag == "x":
                    flags |= re.VERBOSE
    return pattern, flags


def find_matches_list_mode(text: str, pattern: re.Pattern) -> List[str]:
    """Busca todas las coincidencias y retorna una lista con formato 'Línea:posición: texto'."""
    hits: List[str] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for match in pattern.finditer(line):
            hits.append(f"L{lineno}:{match.start()}-{match.end()}: {match.group(0)}")
    return hits


def highlight_line(line: str, pattern: re.Pattern) -> Tuple[str, int]:
    """Marca las coincidencias en una línea con etiquetas <mark> HTML y retorna el HTML y el conteo."""
    segments: List[str] = []
    last = 0
    count = 0
    for match in pattern.finditer(line):
        count += 1
        start, end = match.span()
        segments.append(html.escape(line[last:start]))
        segments.append(f"<mark>{html.escape(match.group(0))}</mark>")
        last = end
    segments.append(html.escape(line[last:]))
    return "".join(segments), count


def mark_mode_output(text: str, pattern: re.Pattern) -> Tuple[str, int]:
    """Genera el texto completo con líneas numeradas y coincidencias marcadas en HTML."""
    lines: List[str] = []
    total = 0
    for lineno, line in enumerate(text.splitlines(), start=1):
        highlighted, count = highlight_line(line, pattern)
        total += count
        lines.append(f"<span class='lineno'>{lineno:>6}</span> | {highlighted}")
    return "\n".join(lines), total


def build_html_page() -> str:
    """Genera la página HTML completa con interfaz, estilos CSS y lógica JavaScript."""
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <title>Buscador Regex Web</title>
  <style>
    :root {{
      color-scheme: only light;
    }}
    * {{
      box-sizing: border-box;
    }}
    body {{
      font-family: "Quicksand", "Segoe UI", system-ui, sans-serif;
      margin: 0;
      padding: 0;
      background: linear-gradient(180deg, #fdf2f8, #f8fafc 60%, #e0f2fe);
      color: #553c55;
      min-height: 100vh;
    }}
    header {{
      background: rgba(255, 255, 255, 0.7);
      color: #a21caf;
      padding: 2.5rem 1.5rem 2rem;
      text-align: center;
      border-bottom: 1px solid rgba(244, 114, 182, 0.2);
      backdrop-filter: blur(10px);
      box-shadow: 0 16px 30px rgba(217, 70, 239, 0.14);
    }}
    header h1 {{
      margin: 0;
      font-size: 2.35rem;
      font-family: "Playfair Display", "Georgia", serif;
      letter-spacing: 0.05em;
    }}
    header p {{
      margin: 0.8rem auto 0;
      max-width: 720px;
      color: #7a3a7d;
      line-height: 1.6;
    }}
    main {{
      max-width: 980px;
      margin: 2.2rem auto 3rem;
      background: rgba(255, 255, 255, 0.92);
      padding: 2rem 2.2rem;
      box-shadow: 0 20px 40px rgba(192, 132, 252, 0.18);
      border-radius: 24px;
      border: 1px solid rgba(244, 114, 182, 0.18);
    }}
    label {{
      font-weight: 600;
      color: #7e1953;
    }}
    fieldset {{
      border: 1px solid rgba(236, 72, 153, 0.25);
      border-radius: 18px;
      margin-bottom: 1.65rem;
      padding: 1.1rem 1.4rem 1.4rem;
      background: rgba(253, 242, 248, 0.5);
    }}
    legend {{
      font-weight: 700;
      padding: 0 0.75rem;
      color: #d946ef;
      font-size: 1rem;
    }}
    textarea, input[type="text"] {{
      width: 100%;
      padding: 0.85rem 1rem;
      margin-top: 0.6rem;
      border: 1px solid rgba(236, 72, 153, 0.3);
      border-radius: 14px;
      font-family: "Fira Code", "Consolas", monospace;
      background: rgba(255, 255, 255, 0.9);
      color: #4f2e5f;
      transition: border 0.2s ease, box-shadow 0.2s ease;
    }}
    textarea:focus, input[type="text"]:focus {{
      outline: none;
      border-color: #ec4899;
      box-shadow: 0 0 0 4px rgba(236, 72, 153, 0.18);
    }}
    input[type="file"] {{
      margin-top: 0.6rem;
      color: #553c55;
    }}
    .actions {{
      display: flex;
      gap: 1rem;
      align-items: center;
      flex-wrap: wrap;
    }}
    button {{
      background: linear-gradient(135deg, #f9a8d4, #93c5fd);
      border: none;
      color: #4a314d;
      padding: 0.9rem 1.8rem;
      border-radius: 16px;
      font-size: 1rem;
      font-weight: 700;
      letter-spacing: 0.02em;
      cursor: pointer;
      transition: transform 0.18s ease, box-shadow 0.18s ease;
    }}
    button:hover {{
      transform: translateY(-2px);
      box-shadow: 0 12px 24px rgba(244, 114, 182, 0.25);
    }}
    button:active {{
      transform: translateY(0);
      box-shadow: 0 6px 18px rgba(236, 72, 153, 0.25);
    }}
    .result-block {{
      background: rgba(248, 250, 252, 0.9);
      color: #4a314d;
      padding: 1.2rem;
      border-radius: 16px;
      white-space: pre-wrap;
      overflow-x: auto;
      border: 1px solid rgba(196, 181, 253, 0.35);
      box-shadow: inset 0 0 0 1px rgba(236, 72, 153, 0.08);
    }}
    .result-block.marked mark {{
      background: #fde68a;
      color: #7e1953;
      font-weight: 700;
      border-radius: 6px;
      padding: 0 0.1rem;
    }}
    .lineno {{
      color: #c084fc;
      font-family: "Fira Code", "Consolas", monospace;
    }}
    .alert {{
      padding: 0.9rem 1.1rem;
      border-radius: 12px;
      margin-bottom: 1rem;
      border: 1px solid transparent;
      box-shadow: 0 8px 18px rgba(244, 114, 182, 0.1);
    }}
    .alert.error {{
      background: #ffe4e6;
      color: #be123c;
      border-color: rgba(225, 29, 72, 0.35);
    }}
    .badge {{
      background: rgba(217, 70, 239, 0.18);
      color: #7e1953;
      padding: 0.3rem 0.85rem;
      border-radius: 999px;
      font-size: 0.85rem;
      margin-left: 0.75rem;
      border: 1px solid rgba(217, 70, 239, 0.35);
    }}
    .hidden {{
      display: none;
    }}
    footer {{
      text-align: center;
      color: #7a3a7d;
      margin: 2.5rem 0;
      font-size: 0.95rem;
    }}
    .source-options label {{
      font-weight: 500;
      margin-right: 1rem;
      color: #6d1b58;
    }}
  </style>
</head>
<body>
  <header>
    <h1>Buscador de Expresiones Regulares</h1>
    <p>Selecciona la fuente del texto, ingresa una expresión regular y revisa las coincidencias.</p>
  </header>
  <main>
    <form id="searchForm">
      <fieldset>
        <legend>Fuente del texto</legend>
        <div class="source-options">
          <label>
            <input type="radio" name="source" value="file"> Archivo
          </label>
          <label>
            <input type="radio" name="source" value="url"> URL
          </label>
          <label>
            <input type="radio" name="source" value="inline" checked> Texto directo
          </label>
        </div>
        <div class="source-block hidden" data-source="file">
          <label for="text_file">Archivo de texto:</label>
          <input type="file" id="text_file" name="text_file" accept=".txt,.log,.csv,.md">
        </div>
        <div class="source-block hidden" data-source="url">
          <label for="text_url">URL:</label>
          <input type="text" id="text_url" name="text_url" placeholder="https://...">
        </div>
        <div class="source-block" data-source="inline">
          <label for="inline_text">Texto:</label>
          <textarea id="inline_text" name="inline_text" rows="8" placeholder="Escribe o pega el texto aquí..."></textarea>
        </div>
      </fieldset>

      <fieldset>
        <legend>Expresión Regular</legend>
        <label for="pattern">Patrón:</label>
        <input type="text" id="pattern" name="pattern" required placeholder="Ejemplos: [A-Z] o /\\b[A-Z][a-z]+/i o \\d{{4}}">
        <p style="font-size:0.9rem;color:#7a3a7d;">
          Formatos soportados: sintaxis Python ([A-Z], \\w+, etc.) o estilo JavaScript (/patrón/flags).<br>
          Flags disponibles: i (ignorar mayúsculas), m (multilínea), s (. incluye \\n), x (verbose).
        </p>
      </fieldset>

      <fieldset>
        <legend>Formato de salida</legend>
        <label>
          <input type="radio" name="mode" value="list" checked> Lista de coincidencias
        </label>
        <label>
          <input type="radio" name="mode" value="mark"> Texto marcado
        </label>
      </fieldset>

      <div class="actions">
        <button type="button" id="searchBtn">Buscar coincidencias</button>
        <span style="color:#7a3a7d;">El archivo/URL máximo permitido es de 3 MB.</span>
      </div>
    </form>

    <div id="alerts"></div>
    <div id="results"></div>
  </main>
  <footer>
    Automatas y lenguajes formales &mdash; 2024
  </footer>

  <script>
    const form = document.getElementById("searchForm");
    const alerts = document.getElementById("alerts");
    const results = document.getElementById("results");
    const fileInput = document.getElementById("text_file");
    const sourceBlocks = document.querySelectorAll(".source-block");

    async function readFileAsText(file) {{
      return new Promise((resolve, reject) => {{
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(reader.error);
        reader.readAsText(file);
      }});
    }}

    async function gatherPayload() {{
      const formData = new FormData(form);
      const source = formData.get("source") || "inline";
      const mode = formData.get("mode") || "list";
      const pattern = (formData.get("pattern") || "").trim();
      let text = "";
      let url = "";

      if (!pattern) {{
        throw new Error("Debes ingresar una expresión regular.");
      }}

      if (source === "file") {{
        const files = fileInput.files;
        if (!files || files.length === 0) {{
          throw new Error("Selecciona un archivo de texto para analizar.");
        }}
        const file = files[0];
        if (file.size > {MAX_TEXT_SIZE}) {{
          throw new Error("El archivo supera el tamaño máximo permitido (3 MB).");
        }}
        text = await readFileAsText(file);
      }} else if (source === "url") {{
        url = (formData.get("text_url") || "").trim();
        if (!url) {{
          throw new Error("Ingresa la URL a descargar.");
        }}
      }} else {{
        text = formData.get("inline_text") || "";
        if (new Blob([text]).size > {MAX_TEXT_SIZE}) {{
          throw new Error("El texto ingresado supera el tamaño máximo permitido (3 MB).");
        }}
      }}

      return {{
        source,
        mode,
        pattern,
        text,
        url,
      }};
    }}

    function renderAlerts(messages, type) {{
      if (!messages.length) {{
        return "";
      }}
      const classes = type === "error" ? "alert error" : "alert warning";
      return messages.map(msg => `<div class="${{classes}}">${{msg}}</div>`).join("");
    }}

    function renderResults(data) {{
      alerts.innerHTML = "";
      results.innerHTML = "";

      if (data.error) {{
        alerts.innerHTML = renderAlerts([data.error], "error");
        return;
      }}

      const badge = `<span class="badge">Coincidencias: ${{data.match_count}}</span>`;
      const title = data.mode === "list" ? "Resultados (lista)" : "Resultados (texto marcado)";
      const extraClass = data.mode === "mark" ? "result-block marked" : "result-block";
      results.innerHTML = `
        <h2>${{title}} ${{badge}}</h2>
        <pre class="${{extraClass}}">${{data.result_html}}</pre>
      `;
    }}

    async function onSubmit() {{
      try {{
        const payload = await gatherPayload();
        alerts.innerHTML = "";
        results.innerHTML = "<p>Procesando...</p>";

        const resp = await fetch("/search", {{
          method: "POST",
          headers: {{
            "Content-Type": "application/json",
          }},
          body: JSON.stringify(payload),
        }});

        const data = await resp.json();
        
        if (!resp.ok) {{
          alerts.innerHTML = renderAlerts([data.error || "Error al comunicarse con el servidor."], "error");
          results.innerHTML = "";
          return;
        }}
        
        renderResults(data);
      }} catch (err) {{
        alerts.innerHTML = renderAlerts([err.message], "error");
        results.innerHTML = "";
      }}
    }}

    function updateSourceVisibility() {{
      const selected = form.querySelector('input[name="source"]:checked')?.value || "inline";
      sourceBlocks.forEach(block => {{
        if (block.dataset.source === selected) {{
          block.classList.remove("hidden");
        }} else {{
          block.classList.add("hidden");
        }}
      }});
    }}

    document.getElementById("searchBtn").addEventListener("click", onSubmit);
    form.querySelectorAll('input[name="source"]').forEach(input => {{
      input.addEventListener("change", () => {{
        updateSourceVisibility();
        alerts.innerHTML = "";
        results.innerHTML = "";
      }});
    }});
    updateSourceVisibility();
  </script>
</body>
</html>
"""


class RegexSearchHandler(BaseHTTPRequestHandler):
    """Manejador HTTP que sirve la página principal y procesa búsquedas de regex."""
    
    def do_GET(self) -> None:  # noqa: N802
        """Sirve la página HTML principal en la ruta raíz."""
        if self.path in ("/", "/index.html"):
            body = build_html_page().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404, "No encontrado")

    def do_POST(self) -> None:  # noqa: N802
        """Recibe peticiones POST en /search con el payload JSON para procesar búsquedas."""
        if self.path != "/search":
            self.send_error(404, "No encontrado")
            return

        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            self._send_json({"error": "Solicitud inválida: sin contenido."}, status=400)
            return
        if length > MAX_TEXT_SIZE * 4:
            self._send_json({"error": "Solicitud demasiado grande."}, status=413)
            return

        try:
            raw = self.rfile.read(length)
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json({"error": "No se pudo interpretar la solicitud."}, status=400)
            return

        try:
            response = self._handle_search(payload)
            status = 200 if "error" not in response else 400
            self._send_json(response, status=status)
        except Exception as exc:
            traceback.print_exc()
            self._send_json({"error": f"Error interno del servidor: {type(exc).__name__}: {exc}"}, status=500)

    def _handle_search(self, payload: Dict[str, str]) -> Dict[str, object]:
        """Procesa la búsqueda: obtiene el texto (archivo/URL/inline), aplica el regex y retorna resultados."""
        source = (payload.get("source") or "inline").lower()
        mode = (payload.get("mode") or "list").lower()

        raw_pattern = (payload.get("pattern") or "").strip()
        if not raw_pattern:
            return {"error": "Debes ingresar una expresión regular."}

        try:
            pattern_text, extra_flags = parse_js_style_pattern(raw_pattern)
            compiled = re.compile(pattern_text, extra_flags)
        except re.error as exc:
            return {"error": f"Error en la expresión regular: {exc}"}

        text = ""

        if source == "file":
            text = payload.get("text") or ""
            if len(text.encode("utf-8")) > MAX_TEXT_SIZE:
                return {"error": "El texto del archivo supera el tamaño máximo permitido (3 MB)."}
        elif source == "url":
            url = (payload.get("url") or "").strip()
            if not url:
                return {"error": "Debes ingresar la URL a descargar."}
            
            try:
                parsed = urllib.parse.urlparse(url)
                if parsed.scheme not in ("http", "https"):
                    return {"error": "Solo se permiten URLs con esquema http o https."}
            except Exception:
                return {"error": "La URL proporcionada no es válida."}
            
            normalized_url = normalize_url_for_download(url)
            
            ssl_context = ssl.create_default_context()
            
            try:
                request = urllib.request.Request(
                    normalized_url,
                    headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
                    }
                )
                
                with urllib.request.urlopen(request, timeout=15, context=ssl_context) as resp:
                    raw = resp.read(MAX_TEXT_SIZE + 1)
                    if len(raw) > MAX_TEXT_SIZE:
                        return {"error": "El contenido descargado supera el tamaño máximo permitido (3 MB)."}
                    
                    try:
                        text = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        try:
                            text = raw.decode("latin-1")
                        except Exception:
                            return {"error": "No se pudo decodificar el contenido descargado."}
                            
            except ssl.SSLError as exc:
                if "CERTIFICATE_VERIFY_FAILED" in str(exc):
                    try:
                        ssl_context_unverified = ssl._create_unverified_context()
                        with urllib.request.urlopen(request, timeout=15, context=ssl_context_unverified) as resp:
                            raw = resp.read(MAX_TEXT_SIZE + 1)
                            if len(raw) > MAX_TEXT_SIZE:
                                return {"error": "El contenido descargado supera el tamaño máximo permitido (3 MB)."}
                            
                            try:
                                text = raw.decode("utf-8")
                            except UnicodeDecodeError:
                                try:
                                    text = raw.decode("latin-1")
                                except Exception:
                                    return {"error": "No se pudo decodificar el contenido descargado."}
                    except Exception:
                        return {"error": f"Error SSL: {exc}. Reinstala los certificados ejecutando: /Applications/Python\\ 3.*/Install\\ Certificates.command"}
                else:
                    return {"error": f"Error SSL: {exc}"}
            except urllib.error.HTTPError as exc:
                return {"error": f"Error HTTP {exc.code}: {exc.reason}"}
            except urllib.error.URLError as exc:
                return {"error": f"Error al conectar con la URL: {exc.reason}"}
            except TimeoutError:
                return {"error": "La descarga excedió el tiempo límite (15 segundos)."}
            except Exception as exc:
                return {"error": f"Error inesperado al descargar: {type(exc).__name__}: {exc}"}
        else:
            text = payload.get("text") or ""
            if len(text.encode("utf-8")) > MAX_TEXT_SIZE:
                return {"error": "El texto ingresado supera el tamaño máximo permitido (3 MB)."}

        try:
            if mode == "mark":
                result_html, match_count = mark_mode_output(text, compiled)
            else:
                hits = find_matches_list_mode(text, compiled)
                result_html = html.escape("\n".join(hits))
                match_count = len(hits)
        except Exception as exc:
            return {"error": f"Error al procesar coincidencias: {type(exc).__name__}: {exc}"}

        return {
            "mode": mode,
            "result_html": result_html,
            "match_count": match_count,
        }

    def _send_json(self, data: Dict[str, object], status: int = 200) -> None:
        """Envía una respuesta HTTP en formato JSON con el código de estado especificado."""
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def get_local_ip() -> str:
    """Obtiene la dirección IP local de la máquina."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        local_ip = s.getsockname()[0]
        s.close()
        return local_ip
    except Exception:
        return "No detectada"


def main(port: int = DEFAULT_PORT, host: str = DEFAULT_HOST) -> None:
    """Inicia el servidor HTTP y espera conexiones hasta Ctrl+C."""
    server = ThreadingHTTPServer((host, port), RegexSearchHandler)
    
    print("=" * 60)
    print("  SERVIDOR DE BÚSQUEDA DE EXPRESIONES REGULARES")
    print("=" * 60)
    print(f"\n✓ Servidor iniciado correctamente\n")
    
    if host == "0.0.0.0":
        local_ip = get_local_ip()
        print("Acceso LOCAL:")
        print(f"  • http://localhost:{port}")
        print(f"  • http://127.0.0.1:{port}")
        print()
        print("Acceso desde RED LOCAL:")
        print(f"  • http://{local_ip}:{port}")
        print()
        print("⚠️  NOTA: Asegúrate de que tu firewall permita conexiones")
        print(f"    entrantes en el puerto {port}")
    else:
        print(f"Acceso LOCAL (solo esta computadora):")
        print(f"  • http://{host}:{port}")
    
    print("\n" + "=" * 60)
    print("Presiona Ctrl+C para detener el servidor")
    print("=" * 60 + "\n")
    
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n\n" + "=" * 60)
        print("  Servidor detenido por el usuario")
        print("=" * 60)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
    