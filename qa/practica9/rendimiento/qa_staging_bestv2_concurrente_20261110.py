"""Prueba end-to-end de 3 solicitudes simultáneas en Django QA local, sin tocar VPS."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import json,hashlib,time,statistics,requests
from datetime import date
import os
ROOT=Path(__file__).resolve().parents[3]
BASE='http://127.0.0.1:19000/api/v1'
DIR=Path(__file__).resolve().parent
IMAGES=[ROOT/'code/predicciones/prueba/LC C4.jpg',Path(r'C:\Users\josse\Downloads\CA-AG-P8.1-20261104T134046Z-1-001\PNG\LC C4.png'),Path(r'C:\Users\josse\Downloads\CA-AG-P8.1-20261104T134046Z-1-001\PNG\LB C6.png')]
def result(r,expected):
    assert r.status_code==expected, f'Esperado {expected}, obtuvo {r.status_code} {r.text[:100]}'
    return r.json()['results']
s=requests.Session()
csrf_data=result(s.get(BASE+'/auth/csrf/',timeout=10),200)
csrf=csrf_data['csrfToken']
suffix=uuid4().hex[:8]
account=result(s.post(BASE+'/auth/registro/',json={'nombre_completo':'Investigador QA staging local','email':f'qa-staging-{suffix}@example.test','password':'QAStaging!2026segura'},headers={'X-CSRFToken':csrf,'Origin':'http://127.0.0.1:19000'},timeout=20),201)
headers={'Authorization':'Bearer '+account['access']}
sm=result(s.post(BASE+'/muestras/',json={'codigo':'QA-ST-'+suffix,'punto_monitoreo':'Staging aislado','fecha_colecta':date.today().isoformat()},headers=headers,timeout=20),201)
start_all=time.perf_counter()
def send(pair):
    i,img=pair
    tic=time.perf_counter()
    with img.open('rb') as f:
        r=requests.post(BASE+'/analisis/',headers=headers,data={'muestra_id':str(sm['id_muestra']),'canal_led':'BLANCO'},files={'imagen':(img.name,f,'image/png' if img.suffix=='.png' else 'image/jpeg')},timeout=120)
    elapsed=round(time.perf_counter()-tic,3)
    if r.status_code!=201:return {'index':i,'image':img.name,'http':r.status_code,'latency_s':elapsed,'error_type':'HTTP'}
    j=r.json()['results'];return {'index':i,'image':img.name,'http':r.status_code,'latency_s':elapsed,'id':j['id_analisis'],'estado':j['estado'],'total':j['total_particulas'],'modelo_version':j['modelo_version']}
with ThreadPoolExecutor(max_workers=3) as pool: results=sorted(list(pool.map(send,enumerate(IMAGES,1))),key=lambda x:x['index'])
total_elapsed=round(time.perf_counter()-start_all,3)
reports=[]
for item in results:
    if item.get('id'):
        r=s.get(BASE+f'/analisis/{item["id"]}/reporte/',headers=headers,timeout=15)
        reports.append({'id':item['id'],'http':r.status_code})
export=requests.get(BASE+'/resultados/exportar/',headers=headers,params={'analisis_ids':','.join(str(x['id']) for x in results if x.get('id'))},timeout=20)
content=export.content.decode('utf-8-sig')
rows=content.strip().splitlines()
summarize={'fecha':'2026-11-10','environment':('Django QA con PostgreSQL aislado, CPU; inferencia serializada por lock' if os.environ.get('PFC_QA_PG_PORT') else 'Django QA SQLite local, CPU; inferencia serializada por lock'),'host':'127.0.0.1:19000','model':'code/bestv2/best.pt','model_sha256':hashlib.sha256((ROOT/'code/bestv2/best.pt').read_bytes()).hexdigest(),'protocol':'POST analisis concurrentes (ThreadPoolExecutor, 3 requests)','samples':3,'wall_time_s':total_elapsed,'mean_request_s':round(statistics.mean(x['latency_s'] for x in results),3),'results':results,'reports':reports,'csv_http':export.status_code,'csv_rows':len(rows)-1,'csv_columns':len(rows[0].split(';')) if rows else 0,'successful_requests':sum(x.get('http')==201 for x in results),'errors':sum(x.get('http')!=201 for x in results),'all_completed':all(x.get('estado')=='COMPLETADO' for x in results),'notes':'Tres solicitudes simultáneas al servidor; inferencia serializada por lock global del adaptador. No prueba throughput de VPS ni simultaneidad de cálculo GPU.'}
(DIR/'qa_staging_bestv2_concurrente_20261110.json').write_text(json.dumps(summarize,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(summarize,ensure_ascii=False,indent=2))
assert summarize['successful_requests']==3 and summarize['all_completed'] and export.status_code==200 and all(x['http']==200 for x in reports)

