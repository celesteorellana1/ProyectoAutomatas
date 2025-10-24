#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
grammar_generator_web.py
----------------------------------------------------
Generador web de cadenas a partir de gramáticas almacenadas en una base de datos SQLite.
Incluye una interfaz agradable construida solo con la biblioteca estándar.

Ejecución:
    python3 grammar_generator_web.py
    Luego abre http://localhost:8010 en tu navegador.
"""

from __future__ import annotations

import json
import random
import re
import sqlite3
import string
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

DB_PATH = Path("grammar_data.db")
DEFAULT_PORT = 8010
MAX_GENERATE_COUNT = 50

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS category (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS category_item (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id INTEGER NOT NULL,
    value TEXT NOT NULL,
    FOREIGN KEY(category_id) REFERENCES category(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS grammar (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    description TEXT DEFAULT '',
    template TEXT NOT NULL
);
"""


GRAMMAR_SEED = [
    {
        "name": "Contraseña segura",
        "description": "Genera contraseñas tipo Aaeez12!!@ combinando letras y símbolos.",
        "template": "{{upper:1}}{{lower:4}}{{digits:2}}{{symbol}}{{symbol}}{{choice:!|#|$}}",
    },
    {
        "name": "Correo corporativo",
        "description": "Direcciones estilo nombre.apellido@empresa con dominios corporativos.",
        "template": "{{lowercat:first_name}}.{{lowercat:last_name}}@{{company_domain}}",
    },
    {
        "name": "Dirección urbana",
        "description": "Direcciones sencillas con calle, número, zona y ubicación en Guatemala.",
        "template": "{{street_name}} {{randint:1:500}}, Zona {{randint:1:18}}, {{city}}, {{department}}",
    },
    {
        "name": "Usuario gamer",
        "description": "Usuarios gamer combinando sustantivos, números y sufijos clásicos.",
        "template": "{{lowercat:noun}}{{randint:10:99}}{{choice:XD|PRO|MK}}",
    },
    {
        "name": "Código de pedido",
        "description": "Códigos de orden tipo ORD-1234-AB.",
        "template": "ORD-{{digits:4}}-{{upper:2}}",
    },
    {
        "name": "Identificador IoT",
        "description": "Identificadores para dispositivos IoT con prefijos regionales.",
        "template": "{{upper:3}}-{{digits:3}}-{{choice:GT|HN|SV}}",
    },
]

CATEGORY_SEED: Dict[str, Iterable[str]] = {
    "symbol": list("!@#$%&*"),
    "first_name": ["Andrea", "Carlos", "María", "Pablo", "Sofía", "Luis", "Diana", "José", "Marta", "Javier"],
    "last_name": ["Gómez", "Rodríguez", "Fernández", "Hernández", "Ruiz", "Morales", "Pérez", "Castillo", "Torres", "López"],
    "company_domain": ["techlatam.com", "solucionesgt.com", "datavision.net", "inmobiliarialuna.com", "logisticagt.org"],
    "street_name": ["Primavera", "El Progreso", "Monte Verde", "Las Palmas", "Libertad", "Santa Clara", "Los Pinos", "Del Bosque", "Central", "La Esperanza"],
    "city": ["Guatemala", "Mixco", "Quetzaltenango", "Cobán", "Escuintla", "Antigua Guatemala", "Huehuetenango", "Mazatenango"],
    "department": ["Guatemala", "Sacatepéquez", "Escuintla", "Quetzaltenango", "Alta Verapaz", "Huehuetenango", "Suchitepéquez"],
    "noun": ["Jaguar", "Cóndor", "Rayo", "Ninja", "Titán", "Fantasma", "Trueno", "Fénix", "Dragón", "León"],
}

TOKEN_RE = re.compile(r"\{\{([^}]+)\}\}")

_db_lock = threading.Lock()


def ensure_database() -> None:
    with _db_lock:
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.executescript(SCHEMA_SQL)
            existing = conn.execute("SELECT COUNT(*) FROM grammar").fetchone()[0]
            if not existing:
                for name, items in CATEGORY_SEED.items():
                    cat_id = upsert_category(conn, name)
                    conn.executemany(
                        "INSERT INTO category_item(category_id, value) VALUES (?, ?)",
                        [(cat_id, item) for item in items],
                    )

                conn.executemany(
                    "INSERT INTO grammar(name, description, template) VALUES (?, ?, ?)",
                    [(g["name"], g["description"], g["template"]) for g in GRAMMAR_SEED],
                )
            conn.commit()
        finally:
            conn.close()

    # Reparar posibles datos sembrados con columnas invertidas
    with _db_lock:
        conn = sqlite3.connect(DB_PATH)
        try:
            rows = conn.execute("SELECT id, description, template FROM grammar").fetchall()
            for row_id, description, template in rows:
                if ("{{" in description and "{{" not in template) or (
                    not template.strip() and description.strip()
                ):
                    conn.execute(
                        "UPDATE grammar SET description = ?, template = ? WHERE id = ?",
                        (template, description, row_id),
                    )
            conn.commit()
        finally:
            conn.close()


def upsert_category(conn: sqlite3.Connection, name: str) -> int:
    cur = conn.execute("INSERT OR IGNORE INTO category(name) VALUES (?)", (name,))
    if cur.lastrowid:
        return cur.lastrowid
    row = conn.execute("SELECT id FROM category WHERE name = ?", (name,)).fetchone()
    if not row:
        raise RuntimeError("No se pudo recuperar ID de la categoría.")
    return row[0]


def fetch_random_item(conn: sqlite3.Connection, category: str) -> str:
    row = conn.execute(
        """
        SELECT ci.value
        FROM category_item ci
        JOIN category c ON c.id = ci.category_id
        WHERE c.name = ?
        ORDER BY RANDOM()
        LIMIT 1
        """,
        (category,),
    ).fetchone()
    if not row:
        raise KeyError(f"No hay elementos para la categoría '{category}'.")
    return row[0]


def expand_template(conn: sqlite3.Connection, template: str) -> str:
    def repl(match: re.Match) -> str:
        token = match.group(1).strip()
        if token.startswith("randint:"):
            try:
                _, a, b = token.split(":", 2)
                return str(random.randint(int(a), int(b)))
            except Exception as exc:
                raise ValueError(f"Token inválido: {token}. Uso: {{randint:min:max}}") from exc

        if token.startswith("digits:"):
            try:
                _, n = token.split(":", 1)
                n_i = int(n)
            except Exception as exc:
                raise ValueError(f"Token inválido: {token}. Uso: {{digits:n}}") from exc
            return "".join(random.choice(string.digits) for _ in range(n_i))

        if token.startswith("upper:"):
            try:
                _, n = token.split(":", 1)
                n_i = int(n)
            except Exception as exc:
                raise ValueError(f"Token inválido: {token}. Uso: {{upper:n}}") from exc
            return "".join(random.choice(string.ascii_uppercase) for _ in range(n_i))

        if token.startswith("lower:"):
            try:
                _, n = token.split(":", 1)
                n_i = int(n)
            except Exception as exc:
                raise ValueError(f"Token inválido: {token}. Uso: {{lower:n}}") from exc
            return "".join(random.choice(string.ascii_lowercase) for _ in range(n_i))

        if token.startswith("choice:"):
            try:
                _, rest = token.split(":", 1)
                options = [opt for opt in rest.split("|") if opt]
            except Exception as exc:
                raise ValueError(f"Token inválido: {token}. Uso: {{choice:a|b|c}}") from exc
            if not options:
                raise ValueError(f"Token choice sin opciones: {token}")
            return random.choice(options)

        if token.startswith("lowercat:"):
            _, category = token.split(":", 1)
            return fetch_random_item(conn, category).lower()

        if token.startswith("uppercat:"):
            _, category = token.split(":", 1)
            return fetch_random_item(conn, category).upper()

        return fetch_random_item(conn, token)

    return TOKEN_RE.sub(repl, template)


def get_grammars() -> List[Dict[str, str]]:
    with _db_lock:
        conn = sqlite3.connect(DB_PATH)
        try:
            rows = conn.execute(
                "SELECT id, name, description, template FROM grammar ORDER BY name"
            ).fetchall()
            return [
                {
                    "id": row[0],
                    "name": row[1],
                    "description": row[2],
                    "template": row[3],
                }
                for row in rows
            ]
        finally:
            conn.close()


def generate_from_grammar(grammar_id: int, count: int) -> Tuple[List[str], str, str]:
    count = max(1, min(MAX_GENERATE_COUNT, count))
    with _db_lock:
        conn = sqlite3.connect(DB_PATH)
        try:
            row = conn.execute(
                "SELECT name, description, template FROM grammar WHERE id = ?",
                (grammar_id,),
            ).fetchone()
            if not row:
                raise ValueError("Gramática no encontrada.")
            name, description, template = row
            results = [expand_template(conn, template) for _ in range(count)]
            return results, template, description
        finally:
            conn.close()


class GrammarGeneratorHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path in ("/", "/index.html"):
            grammars = get_grammars()
            html_body = build_html_page(grammars)
            body = html_body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404, "Recurso no encontrado")

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/generate":
            self.send_error(404, "Recurso no encontrado")
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 16_384:
                raise ValueError("Solicitud inválida.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            grammar_id = int(payload.get("grammar_id"))
            count = int(payload.get("count", 10))
            items, template, description = generate_from_grammar(grammar_id, count)
            response = {
                "items": items,
                "template": template,
                "description": description,
            }
            self._send_json(response, status=200)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=400)

    def _send_json(self, data: Dict[str, object], status: int = 200) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def build_html_page(grammars: List[Dict[str, str]]) -> str:
    grammars_json = json.dumps(grammars, ensure_ascii=False)
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <title>Generador de Gramáticas</title>
  <style>
    :root {{
      color-scheme: only light;
    }}
    * {{
      box-sizing: border-box;
    }}
    body {{
      margin: 0;
      font-family: "Quicksand", "Segoe UI", system-ui, sans-serif;
      background: linear-gradient(160deg, #fdf2f8, #f8fafc 55%, #fce7f3);
      color: #4a314d;
      min-height: 100vh;
    }}
    header {{
      padding: 3rem 0 2.5rem;
      text-align: center;
      background: rgba(255, 255, 255, 0.68);
      backdrop-filter: blur(10px);
      border-bottom: 1px solid rgba(244, 114, 182, 0.25);
      box-shadow: 0 18px 38px rgba(244, 114, 182, 0.12);
    }}
    header h1 {{
      margin: 0;
      font-size: 2.5rem;
      letter-spacing: 0.05em;
      font-family: "Playfair Display", "Georgia", serif;
      color: #d946ef;
    }}
    header p {{
      margin: 1rem auto 0;
      max-width: 640px;
      color: #6b317e;
      font-size: 1.05rem;
      line-height: 1.6;
    }}
    main {{
      max-width: 1080px;
      margin: 2.8rem auto 3.5rem;
      padding: 0 1.5rem 3rem;
    }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
      gap: 1.8rem;
    }}
    .panel {{
      background: rgba(255, 255, 255, 0.92);
      border-radius: 22px;
      padding: 2rem;
      box-shadow: 0 20px 40px rgba(208, 102, 150, 0.12);
      border: 1px solid rgba(244, 114, 182, 0.18);
    }}
    .panel h2 {{
      margin-top: 0;
      font-size: 1.45rem;
      letter-spacing: 0.04em;
      color: #a855f7;
    }}
    label {{
      display: block;
      margin-bottom: 0.4rem;
      font-weight: 600;
      color: #7e1752;
    }}
    select, input[type="number"] {{
      width: 100%;
      padding: 0.75rem 0.9rem;
      border-radius: 14px;
      border: 1px solid rgba(236, 72, 153, 0.25);
      background: rgba(253, 242, 248, 0.85);
      color: #4a314d;
      font-size: 1rem;
      margin-bottom: 1.1rem;
      transition: border 0.2s ease, box-shadow 0.2s ease;
    }}
    select:focus, input[type="number"]:focus {{
      outline: none;
      border-color: #ec4899;
      box-shadow: 0 0 0 4px rgba(236, 72, 153, 0.18);
    }}
    .description {{
      background: rgba(254, 242, 242, 0.85);
      border-radius: 18px;
      padding: 1rem 1.2rem;
      margin-bottom: 1.2rem;
      line-height: 1.55;
      color: #8b3663;
    }}
    .template-box {{
      font-family: "Fira Code", "Consolas", monospace;
      background: rgba(255, 255, 255, 0.9);
      border-radius: 14px;
      padding: 0.9rem 1.1rem;
      margin-bottom: 1.2rem;
      color: #c026d3;
      border: 1px solid rgba(199, 210, 254, 0.6);
      word-break: break-word;
    }}
    button {{
      width: 100%;
      padding: 1rem 1.4rem;
      border-radius: 16px;
      border: none;
      background: linear-gradient(135deg, #f9a8d4, #c4b5fd);
      color: #4a314d;
      font-size: 1.05rem;
      font-weight: 700;
      letter-spacing: 0.02em;
      cursor: pointer;
      transition: transform 0.18s ease, box-shadow 0.18s ease;
    }}
    button:hover {{
      transform: translateY(-2px);
      box-shadow: 0 16px 30px rgba(244, 114, 182, 0.22);
    }}
    button:active {{
      transform: translateY(0);
      box-shadow: 0 6px 12px rgba(244, 114, 182, 0.2);
    }}
    .status {{
      margin-top: 1rem;
      color: #ec4899;
      min-height: 1.4rem;
      font-weight: 600;
    }}
    .result-card {{
      background: rgba(255, 255, 255, 0.94);
      border-radius: 22px;
      padding: 1.6rem;
      border: 1px solid rgba(196, 181, 253, 0.3);
      box-shadow: inset 0 0 0 1px rgba(244, 114, 182, 0.08);
    }}
    .result-card ul {{
      margin: 0;
      padding-left: 1.2rem;
    }}
    .result-card li {{
      margin: 0.4rem 0;
      font-family: "Fira Code", "Consolas", monospace;
      font-size: 1.04rem;
      color: #7c3aed;
    }}
    footer {{
      text-align: center;
      color: #a45679;
      margin: 3.2rem 0 2.4rem;
      font-size: 0.96rem;
    }}
    .hidden {{
      display: none;
    }}
  </style>
</head>
<body>
  <header>
    <h1>Generador de Gramáticas</h1>
    <p>Selecciona una gramática predefinida y genera contraseñas, correos, direcciones u otros identificadores en segundos.</p>
  </header>
  <main>
    <div class="grid">
      <section class="panel">
        <h2>Configuración</h2>
        <label for="grammarSelect">Gramática</label>
        <select id="grammarSelect"></select>

        <div class="description" id="grammarDescription">Selecciona una gramática para ver su descripción.</div>
        <div class="template-box" id="grammarTemplate">Template: —</div>

        <label for="grammarCount">Cantidad a generar</label>
        <input type="number" id="grammarCount" value="10" min="1" max="{MAX_GENERATE_COUNT}">

        <button id="generateBtn">Generar cadenas</button>
        <div class="status" id="statusMessage"></div>
      </section>

      <section class="panel result-card hidden" id="resultsPanel">
        <h2>Resultados</h2>
        <ul id="resultsList"></ul>
      </section>
    </div>
  </main>
  <footer>
    Base de datos inicial con 6 gramáticas y múltiples categorías.
  </footer>

  <script>
    const grammars = {grammars_json};
    const grammarSelect = document.getElementById("grammarSelect");
    const grammarDescription = document.getElementById("grammarDescription");
    const grammarTemplate = document.getElementById("grammarTemplate");
    const grammarCount = document.getElementById("grammarCount");
    const generateBtn = document.getElementById("generateBtn");
    const statusMessage = document.getElementById("statusMessage");
    const resultsPanel = document.getElementById("resultsPanel");
    const resultsList = document.getElementById("resultsList");

    const grammarMap = new Map();

    function populateGrammars() {{
      grammarSelect.innerHTML = "";
      grammars.forEach(gram => {{
        const option = document.createElement("option");
        option.value = gram.id;
        option.textContent = gram.name;
        grammarSelect.appendChild(option);
        grammarMap.set(String(gram.id), gram);
      }});
      if (grammars.length) {{
        grammarSelect.value = String(grammars[0].id);
        updateGrammarDetails(grammarSelect.value);
      }}
    }}

    function updateGrammarDetails(id) {{
      const info = grammarMap.get(String(id));
      if (!info) {{
        grammarDescription.textContent = "Selecciona una gramática para ver su descripción.";
        grammarTemplate.textContent = "Template: —";
        return;
      }}
      grammarDescription.textContent = info.description || "Sin descripción.";
      grammarTemplate.textContent = "Template: " + info.template;
    }}

    async function generate() {{
      const grammarId = grammarSelect.value;
      const count = Number(grammarCount.value) || 1;
      statusMessage.textContent = "";
      resultsPanel.classList.add("hidden");
      resultsList.innerHTML = "";

      if (!grammarId) {{
        statusMessage.textContent = "Selecciona una gramática válida.";
        return;
      }}
      if (count < 1 || count > {MAX_GENERATE_COUNT}) {{
        statusMessage.textContent = `La cantidad debe estar entre 1 y {MAX_GENERATE_COUNT}.`;
        return;
      }}

      generateBtn.disabled = true;
      generateBtn.textContent = "Generando...";

      try {{
        const resp = await fetch("/generate", {{
          method: "POST",
          headers: {{
            "Content-Type": "application/json",
          }},
          body: JSON.stringify({{ grammar_id: Number(grammarId), count }}),
        }});
        if (!resp.ok) {{
          throw new Error("No se pudo generar. Código " + resp.status);
        }}
        const data = await resp.json();
        if (data.error) {{
          statusMessage.textContent = data.error;
          return;
        }}
        resultsList.innerHTML = "";
        data.items.forEach((item, idx) => {{
          const li = document.createElement("li");
          li.textContent = `${{idx + 1}}. ${{item}}`;
          resultsList.appendChild(li);
        }});
        resultsPanel.classList.remove("hidden");
      }} catch (err) {{
        statusMessage.textContent = err.message;
      }} finally {{
        generateBtn.disabled = false;
        generateBtn.textContent = "Generar cadenas";
      }}
    }}

    grammarSelect.addEventListener("change", (event) => {{
      updateGrammarDetails(event.target.value);
    }});
    generateBtn.addEventListener("click", generate);

    populateGrammars();
  </script>
</body>
</html>
"""


def main(port: int = DEFAULT_PORT) -> None:
    ensure_database()
    server = ThreadingHTTPServer(("127.0.0.1", port), GrammarGeneratorHandler)
    print(f"Servidor iniciado en http://localhost:{port}")
    print("Presiona Ctrl+C para detenerlo.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor detenido por el usuario.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
