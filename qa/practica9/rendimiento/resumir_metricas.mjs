// Resume la salida --out json de k6 sin sustituir las cifras originales.
// Uso: node qa/practica9/rendimiento/resumir_metricas.mjs
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const carpeta = path.dirname(fileURLToPath(import.meta.url));
const archivo = path.join(carpeta, 'metricas_20261106.json');
const muestras = {};
for (const linea of fs.readFileSync(archivo, 'utf8').split(/\r?\n/)) {
  if (!linea.trim()) continue;
  const registro = JSON.parse(linea);
  if (registro.type !== 'Point' || registro.metric !== 'http_req_duration') continue;
  const destino = registro.data.tags.endpoint;
  if (!muestras[destino]) muestras[destino] = [];
  muestras[destino].push({ ms: registro.data.value, status: Number(registro.data.tags.status) });
}

const cuantilar = (valores, p) => {
  const posicion = (valores.length - 1) * p;
  const bajo = Math.floor(posicion), alto = Math.ceil(posicion);
  return valores[bajo] + (valores[alto] - valores[bajo]) * (posicion - bajo);
};
const resultados = {};
for (const [destino, items] of Object.entries(muestras)) {
  const latencias = items.map((r) => r.ms).sort((a, b) => a - b);
  resultados[destino] = {
    solicitudes: items.length,
    http_200: items.filter((r) => r.status === 200).length,
    fallidas: items.filter((r) => r.status !== 200).length,
    latencia_media_ms: Number((latencias.reduce((a, b) => a + b, 0) / latencias.length).toFixed(2)),
    latencia_p95_ms: Number(cuantilar(latencias, 0.95).toFixed(2)),
    latencia_maxima_ms: Number(latencias.at(-1).toFixed(2)),
  };
}
const destino = path.join(carpeta, 'por_endpoint_20261106.json');
fs.writeFileSync(destino, JSON.stringify(resultados, null, 2) + '\n');
console.log(JSON.stringify(resultados, null, 2));
