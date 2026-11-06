import http from "k6/http";
import { check, sleep } from "k6";

// NO destructivo: producción, GET /healthz/ exclusivamente.
// Máximo 60 usuarios virtuales, <= 80 segundos, sleep 1.5 s / iteración.
// Abort automático si la tasa de errores supera 2 % o p95 supera 3000 ms.
// No mide inferencias YOLO ni la capacidad total del VPS.
const perfil = __ENV.PERFIL || "stress60";
const perfiles = {
  stress60: {
    executor: "ramping-vus",
    startVUs: 2,
    stages: [
      { duration: "10s", target: 10 },
      { duration: "15s", target: 25 },
      { duration: "15s", target: 40 },
      { duration: "15s", target: 60 },
      { duration: "10s", target: 0 },
    ],
    gracefulRampDown: "2s",
  },
  spike60: {
    executor: "ramping-vus",
    startVUs: 2,
    stages: [
      { duration: "8s", target: 2 },
      { duration: "2s", target: 60 },
      { duration: "12s", target: 60 },
      { duration: "2s", target: 2 },
      { duration: "10s", target: 2 },
      { duration: "5s", target: 0 },
    ],
    gracefulRampDown: "2s",
  },
};
if (!(perfil in perfiles)) throw new Error("PERFIL debe ser stress60 o spike60");
export const options = {
  scenarios: { [perfil]: perfiles[perfil] },
  userAgent: "PFC-UCSM-20261106-Health-60VU-ConLimites",
  thresholds: {
    http_req_failed: [{ threshold: "rate<0.02", abortOnFail: true, delayAbortEval: "10s" }],
    http_req_duration: [{ threshold: "p(95)<3000", abortOnFail: true, delayAbortEval: "10s" }],
    checks: ["rate>0.98"],
  },
};
export default function () {
  const response = http.get("https://microplasticos.duckdns.org/healthz/", {
    timeout: "5s",
    tags: { perfil, endpoint: "healthz" },
  });
  check(response, {
    "HTTP 200 y base de datos disponible": (r) => r.status === 200 && r.body.includes('"status": "ok"'),
  });
  sleep(1.5);
}
