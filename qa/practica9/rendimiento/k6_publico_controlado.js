import http from 'k6/http';
import { check, sleep } from 'k6';

// Auditoria de produccion no destructiva, 2026-11-06.
// Solo GET publicos; no realiza inferencias YOLO ni escribe registros.
export const options = {
  vus: 2,
  duration: '15s',
  userAgent: 'PFC-UCSM-Practica9-GET-Controlado/2026-11-06',
  thresholds: {
    checks: ['rate==1'],
    http_req_failed: ['rate==0'],
  },
};

export default function () {
  const destinos = [
    ['frontend', 'https://microplasticosveee.netlify.app/'],
    ['backend_health', 'https://microplasticos.duckdns.org/healthz/'],
  ];
  for (const [endpoint, url] of destinos) {
    const r = http.get(url, { tags: { endpoint }, timeout: '10s' });
    check(r, { [`${endpoint}: HTTP 200`]: (response) => response.status === 200 });
  }
  sleep(1.5);
}
