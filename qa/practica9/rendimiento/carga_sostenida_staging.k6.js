import http from "k6/http";
import { check, sleep } from "k6";

/**
 * Carga ligera sostenida de API en STAGING. No se ejecuta contra producción.
 * Para inferencia concurrente usar carga_yolo_solo_staging.k6.js con muestras QA.
 *
 * k6 run -e API_BASE=https://staging.example.com \
 *   --summary-export=resumen_sostenido.json carga_sostenida_staging.k6.js
 *
 * SLO_P95_MS se acuerda con el asesor; 2000 es una propuesta, no una medida.
 */
const base = (__ENV.API_BASE || "").replace(/\/+$/, "");
if (!/^https?:\/\//i.test(base) ||
    /microplasticos\.duckdns\.org|microplasticosveee\.netlify\.app/i.test(base)) {
  throw new Error("Sólo staging: no apuntar al dominio productivo.");
}
const slo = Number(__ENV.SLO_P95_MS || 2000);
if (!Number.isFinite(slo) || slo < 100 || slo > 10000) {
  throw new Error("SLO_P95_MS debe ser un valor entre 100 y 10000 ms.");
}

export const options = {
  scenarios: {
    sostenida: { executor: "constant-vus", vus: 2, duration: "3m", gracefulStop: "10s" },
  },
  thresholds: {
    checks: ["rate>0.99"],
    http_req_failed: ["rate<0.01"],
    http_req_duration: [`p(95)<${slo}`],
  },
};

export default function () {
  const response = http.get(`${base}/healthz/`, {
    timeout: "8s", tags: { recurso: "healthz_staging" },
  });
  check(response, {
    "health HTTP 200": (r) => r.status === 200,
    "health JSON": (r) => (r.headers["Content-Type"] || "").includes("application/json"),
  });
  sleep(1);
}
