import http from "k6/http";
import { check, sleep } from "k6";

/**
 * PROHIBIDO contra producción: el POST real crea análisis y procesa YOLO.
 * Ejecutar solo con staging aislado, JWT de prueba, muestra existente y
 * una micrografía autorizada. No imprime tokens ni datos personales.
 *
 * k6 run -e API_BASE=https://staging.example.org -e ACCESS_TOKEN=... \
 *   -e MUESTRA_ID=123 -e IMAGE_FILE=fixtures/micrografia_prueba.png \
 *   carga_yolo_solo_staging.k6.js
 */
const base = (__ENV.API_BASE || "").replace(/\/+$/, "");
const token = __ENV.ACCESS_TOKEN;
const muestra = __ENV.MUESTRA_ID;
const imagenRuta = __ENV.IMAGE_FILE;
if (!base.startsWith("https://") || !token || !/^[1-9]\d*$/.test(muestra || "") || !imagenRuta) {
  throw new Error("STAGING: exige API_BASE https, ACCESS_TOKEN, MUESTRA_ID e IMAGE_FILE de pruebas.");
}
if (/microplasticos\.duckdns\.org|microplasticosveee\.netlify\.app/i.test(base)) {
  throw new Error("Bloqueado: no se permite inferencia concurrente en producción.");
}
const imagen = open(imagenRuta, "b");
const extension = imagenRuta.toLowerCase().endsWith(".jpg") || imagenRuta.toLowerCase().endsWith(".jpeg") ? "jpg" : "png";
const contentType = extension === "jpg" ? "image/jpeg" : "image/png";

export const options = {
  scenarios: {
    inferencia: {
      executor: "ramping-vus",
      startVUs: 1,
      stages: [
        { duration: "30s", target: 1 },
        { duration: "30s", target: 2 },
        { duration: "30s", target: 4 },
        { duration: "30s", target: 6 },
        { duration: "30s", target: 0 },
      ],
      gracefulRampDown: "60s",
    },
  },
  thresholds: {
    http_req_failed: [{ threshold: "rate<0.05", abortOnFail: true, delayAbortEval: "20s" }],
    checks: ["rate>0.95"],
  },
};

export default function () {
  const headers = { Authorization: `Bearer ${token}` };
  const response = http.post(
    `${base}/api/v1/analisis/`,
    { muestra_id: muestra, canal_led: "BLANCO", imagen: http.file(imagen, `staging-${__VU}-${__ITER}.${extension}`, contentType) },
    { headers, timeout: "30s", tags: { accion: "crear_analisis_yolo" } },
  );
  const aceptada = check(response, {
    "Análisis aceptado": (r) => r.status === 201 || r.status === 202,
  });
  if (!aceptada) { sleep(3); return; }
  let body;
  try { body = response.json(); } catch { body = null; }
  const id = body?.results?.id_analisis;
  if (!id) { sleep(3); return; }

  // Tiempo extremo-a-extremo incluye cola y procesamiento. No inventa
  // duraciones: el script de k6 emite la métrica de iteración.
  for (let i = 0; i < 40; i += 1) {
    sleep(3);
    const detail = http.get(`${base}/api/v1/analisis/${id}/`, {
      headers, timeout: "10s", tags: { accion: "consultar_estado_yolo" },
    });
    if (detail.status !== 200) continue;
    let actual;
    try { actual = detail.json()?.results?.estado; } catch { actual = null; }
    if (actual === "COMPLETADO" || actual === "ERROR") {
      check(detail, { "YOLO completó sin ERROR": () => actual === "COMPLETADO" });
      return;
    }
  }
  check(response, { "YOLO completó dentro de 120s": () => false });
}
