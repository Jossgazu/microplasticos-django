import http from 'k6/http';
import { check, sleep } from 'k6';

// Pruebas de rendimiento limitadas en un servicio de PRODUCCION.
// Solo GET /healthz/; NO infiere YOLO, NO modifica muestras ni cuentas.
// El perfil de stress evalua respuesta ante carga incremental hasta 25 VU,
// NO busca el punto de saturacion ni intenta derribar el servidor.
const perfil = __ENV.PERFIL || 'load';
const perfiles = {
  load: {
    executor: 'constant-vus',
    vus: 5,
    duration: '30s',
  },
  stress: {
    executor: 'ramping-vus',
    startVUs: 1,
    stages: [
      { duration: '5s', target: 2 },
      { duration: '10s', target: 8 },
      { duration: '10s', target: 15 },
      { duration: '10s', target: 25 },
      { duration: '6s', target: 0 },
    ],
    gracefulRampDown: '2s',
  },
  spike: {
    executor: 'ramping-vus',
    startVUs: 2,
    stages: [
      { duration: '5s', target: 2 },
      { duration: '1s', target: 25 },
      { duration: '10s', target: 25 },
      { duration: '1s', target: 2 },
      { duration: '8s', target: 2 },
      { duration: '4s', target: 0 },
    ],
    gracefulRampDown: '2s',
  },
};

if (!perfiles[perfil]) throw new Error('PERFIL debe ser load, stress o spike');

export const options = {
  scenarios: { [perfil]: perfiles[perfil] },
  userAgent: 'PFC-UCSM-Practica09-ReadOnly-Controlled-20261106',
  thresholds: {
    http_req_failed: [{ threshold: 'rate<0.02', abortOnFail: true, delayAbortEval: '8s' }],
    checks: ['rate>0.98'],
    http_req_duration: ['p(95)<2000'],
  },
};

export default function () {
  const response = http.get('https://microplasticos.duckdns.org/healthz/', {
    tags: { perfil, endpoint: 'healthz' },
    timeout: '5s',
  });
  check(response, { 'healthz HTTP 200 + body ok': (r) => r.status === 200 && r.body.includes('"status": "ok"') });
  sleep(1);
}
