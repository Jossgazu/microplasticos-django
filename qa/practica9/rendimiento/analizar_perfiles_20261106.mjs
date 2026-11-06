// Relee resumenes originales de k6 y reporta cifras sin estimar CPU/RAM.
// node qa/practica9/rendimiento/analizar_perfiles_20261106.mjs
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const dir = path.dirname(fileURLToPath(import.meta.url));
const profiles = ['load', 'stress', 'spike'];
const output = {};
for (const profile of profiles) {
  const file = path.join(dir, `${profile}_20261106_summary.json`);
  if (!fs.existsSync(file)) continue;
  const raw = JSON.parse(fs.readFileSync(file, 'utf8'));
  const m = raw.metrics;
  const dur = m.http_req_duration;
  output[profile] = {
    solicitudes: m.http_reqs.count,
    tasa_rps: +(m.http_reqs.rate).toFixed(3),
    errores: +(m.http_req_failed.value * m.http_reqs.count).toFixed(2),
    porcentaje_fallos: +(m.http_req_failed.value * 100).toFixed(3),
    checks_correctos: m.checks.passes,
    checks_fallidos: m.checks.fails,
    duracion_media_ms: +dur.avg.toFixed(2),
    mediana_ms: +dur.med.toFixed(2),
    p90_ms: +dur['p(90)'].toFixed(2),
    p95_ms: +dur['p(95)'].toFixed(2),
    max_ms: +dur.max.toFixed(2),
    concurrencia_maxima_configurada: profile === 'load' ? 5 : 25,
    observacion: 'GET /healthz/; excluye YOLO; no se monitoreo CPU/RAM del VPS',
  };
  if (profile === 'spike') {
    const points = [];
    const rawPoints = fs.readFileSync(path.join(dir, 'spike_20261106_points.json'), 'utf8');
    for (const line of rawPoints.split(/\r?\n/)) {
      if (!line.trim()) continue;
      const item = JSON.parse(line);
      if (item.type === 'Point' && item.metric === 'http_req_duration') {
        points.push({
          when: new Date(item.data.time).getTime(),
          ms: item.data.value,
          status: +(item.data.tags.status || 0),
        });
      }
    }
    points.sort((a,b) => a.when - b.when);
    const start = points[0]?.when || 0;
    const bins = { anterior_al_pico: [], durante_el_pico: [], recuperacion: [] };
    for (const p of points) {
      const sec = (p.when - start) / 1000;
      const bin = sec < 5 ? 'anterior_al_pico' : sec < 17 ? 'durante_el_pico' : 'recuperacion';
      bins[bin].push(p);
    }
    output[profile].fases_aproximadas = Object.fromEntries(
      Object.entries(bins).map(([k, v]) => [k, {
        respuestas: v.length,
        status_200: v.filter(p => p.status === 200).length,
        p95_ms: v.length
          ? +(() => {
            const sorted = v.map(x => x.ms).sort((a,b) => a-b);
            const rank = (sorted.length-1)*0.95;
            const floor = Math.floor(rank), ceil = Math.ceil(rank);
            return sorted[floor] + (sorted[ceil]-sorted[floor])*(rank-floor);
          })().toFixed(2)
          : null,
      }])
    );
    output[profile].nota_fases = 'Grupos aproximados por segundos desde la primera respuesta, no mediciones exactas del instante de escalado.';
  }
}
console.log(JSON.stringify(output, null, 2));
fs.writeFileSync(path.join(dir, 'comparacion_perfiles_20261106.json'), JSON.stringify(output, null, 2) + '\n');
